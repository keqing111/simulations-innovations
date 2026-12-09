"""Diagnostic fixed-FIFO, pooled-slot fluid model (not ns-3 performance).

Receive slots last from credit issue to data arrival; send slots last from
payload release to ACK. A completed message frees any slot, not a fixed lane.
Credits may be preposted, but senders never bypass an unready FIFO head.
Payload shares all directed path resources. Controls incur propagation only;
packet queues, PFC, DCQCN and packet loss are deliberately not represented.
The frozen one-slot predictor and submitted planner are left unchanged.
"""
import heapq
from collections import deque

from .readiness import fair_rates


def isolated_profile(plan, network, *, slots=1):
    """O(F log C + total path length) isolated FIFO profile and exposure.

    The plan's global order topologically orders both endpoint queues. Each
    receive heap contains data-completion times, each send heap ACK times.
    Explicit last-issue/start frontiers preserve FIFO even if a later completed
    reservation frees a pooled slot before an earlier one. This recurrence is
    equivalent to evaluate(shared=False), not a shared-network time model.

    exposure[e] = sum_f (bytes_f / capacity_e) * release_f for paths using e.
    This is the integral of unscheduled-to-start service demand on resource e,
    in us^2. It is a diagnostic, not a bound or proof of makespan improvement.
    """
    return prepare_isolated_profile(plan.messages, network, slots=slots)(plan.order)


def prepare_isolated_profile(messages, network, *, slots=1, keep_events=True, native_library=None):
    """Cache immutable path costs for repeated queue-order evaluation."""
    if type(slots) is not int or slots < 1:
        raise ValueError('slots must be a positive integer')
    messages = tuple(messages)
    by_id = {f.id: f for f in messages}
    if len(by_id) != len(messages):
        raise ValueError('duplicate message ID')
    n = network.gpu_count
    ids = set(by_id)
    info = {}
    for i, f in by_id.items():
        path = network.path(f.src, f.dst)
        forward = network.delay_us(f.src, f.dst)
        reverse = network.delay_us(f.dst, f.src)
        serial = f.bytes * .008 / min(network.links[e].gbps for e in path)
        info[i] = (f.src, f.dst, forward, reverse, serial,
                   tuple((e, f.bytes * .008 / network.links[e].gbps) for e in path))

    if native_library is not None:
        if keep_events:
            raise ValueError('native profile returns scalar metrics only; use Python for event traces')
        import ctypes as ct
        library = ct.CDLL(str(native_library))
        if library.ro_profile_abi() != 1:
            raise ValueError('unsupported native profile ABI')
        indexes = {i: k for k, i in enumerate(by_id)}
        edge_index = {e: k for k, e in enumerate(network.links)}
        ends, times, offsets, edges, work = [], [], [0], [], []
        for i in by_id:
            src, dst, forward, reverse, serial, pathwork = info[i]
            ends.extend((src, dst))
            times.extend((forward, reverse, serial))
            for e, value in pathwork:
                edges.append(edge_index[e]); work.append(value)
            offsets.append(len(edges))
        ends = (ct.c_int * len(ends))(*ends)
        times = (ct.c_double * len(times))(*times)
        offsets = (ct.c_int * len(offsets))(*offsets)
        edges = (ct.c_int * len(edges))(*edges)
        work = (ct.c_double * len(work))(*work)
        fn = library.ro_isolated_profile
        ip, dp = ct.POINTER(ct.c_int), ct.POINTER(ct.c_double)
        fn.argtypes = [ct.c_int] * 5 + [ip, dp, ip, ip, dp, ip, dp]
        fn.restype = ct.c_int

        def native_profile(order):
            order = tuple(order)
            if len(order) != len(ids) or set(order) != ids:
                raise ValueError('order must contain every message exactly once')
            permutation = (ct.c_int * len(order))(*(indexes[i] for i in order))
            out = (ct.c_double * 2)()
            status = fn(n, len(ids), slots, len(edge_index), len(edges),
                        ends, times, offsets, edges, work, permutation, out)
            if status:
                raise ValueError('native profile rejected input: ' + str(status))
            return dict(predicted_ns=out[0] * 1000, exposure_us2=out[1], events={}, slots=slots,
                        model='isolated pooled-slot recurrence; NOT ns-3 performance')
        return native_profile

    def profile(order):
        order = tuple(order)
        if len(order) != len(ids) or set(order) != ids:
            raise ValueError('order must contain every message exactly once')
        # More slots than incident messages cannot change the recurrence.
        count = min(slots, max(1, len(ids)))
        send = [[0.] * count for _ in range(n)]
        recv = [[0.] * count for _ in range(n)]
        last_send, last_credit = [0.] * n, [0.] * n
        maximum = 0.
        exposure, events = {}, {}
        for i in order:
            src, dst, forward, reverse, serial, work = info[i]
            credit = max(last_credit[dst], heapq.heappop(recv[dst]))
            start = max(last_send[src], heapq.heappop(send[src]), credit + reverse)
            done = start + serial + forward
            ack = done + reverse
            heapq.heappush(recv[dst], done)
            heapq.heappush(send[src], ack)
            last_credit[dst], last_send[src] = credit, start
            maximum = max(maximum, done)
            if keep_events:
                for kind, t in (('credit_send', credit), ('credit_arrive', credit + reverse),
                                ('data_release', start), ('data_ready', done), ('ack_done', ack)):
                    events[i, kind] = t * 1000
            for e, value in work:
                exposure[e] = exposure.get(e, 0.) + value * start
        return dict(predicted_ns=maximum * 1000, events=events,
                    exposure_us2=max(exposure.values(), default=0.), resource_exposure_us2=exposure,
                    slots=slots, model='isolated pooled-slot recurrence; NOT ns-3 performance')
    return profile


def evaluate(plan, network, *, slots=1, shared=True, keep_events=True, rate_policy=None):
    if type(slots) is not int or slots < 1:
        raise ValueError('slots must be a positive integer')
    by_id = {f.id: f for f in plan.messages}
    if len(by_id) != len(plan.messages) or len(plan.order) != len(by_id) or set(plan.order) != set(by_id):
        raise ValueError('order must contain every message exactly once')
    n = network.gpu_count
    sendq = [deque() for _ in range(n)]
    recvq = [deque() for _ in range(n)]
    paths = {i: network.path(f.src, f.dst) for i, f in by_id.items()}
    forward = {i: network.delay_us(f.src, f.dst) for i, f in by_id.items()}
    reverse = {i: network.delay_us(f.dst, f.src) for i, f in by_id.items()}
    capacities = {e: link.gbps / .008 for e, link in network.links.items()}
    solo_rates = {i: min(capacities[e] for e in path) for i, path in paths.items()}
    for i in plan.order:
        f = by_id[i]
        sendq[f.src].append(i)
        recvq[f.dst].append(i)
    busy_send, busy_recv = [0] * n, [0] * n
    credits, active = set(), set()
    remaining = {i: float(f.bytes) for i, f in by_id.items()}
    events, trace = [], {}
    now = last_data = last_ack = 0.
    peak_send = peak_recv = acked = started = 0

    def record(i, kind):
        if keep_events:
            trace[i, kind] = now * 1000

    def pump_sender(src):
        nonlocal started, peak_send
        while sendq[src] and busy_send[src] < slots:
            i = sendq[src][0]
            if i not in credits:
                break
            sendq[src].popleft()
            busy_send[src] += 1
            peak_send = max(peak_send, busy_send[src])
            active.add(i)
            started += 1
            record(i, 'data_release')

    def pump_receiver(dst):
        nonlocal peak_recv
        while recvq[dst] and busy_recv[dst] < slots:
            i = recvq[dst].popleft()
            busy_recv[dst] += 1
            peak_recv = max(peak_recv, busy_recv[dst])
            record(i, 'credit_send')
            heapq.heappush(events, (now + reverse[i], 'credit_arrive', i))

    for dst in range(n):
        pump_receiver(dst)
    while events or active:
        while events and events[0][0] <= now + 1e-9:
            _, kind, i = heapq.heappop(events)
            record(i, kind)
            f = by_id[i]
            if kind == 'credit_arrive':
                credits.add(i)
                pump_sender(f.src)
            elif kind == 'data_ready':
                busy_recv[f.dst] -= 1
                last_data = now
                pump_receiver(f.dst)
            elif kind == 'ack_done':
                busy_send[f.src] -= 1
                last_ack = now
                acked += 1
                pump_sender(f.src)
        if not active:
            if events:
                now = events[0][0]
            continue
        # Sorting makes simultaneous completion / floating-point accumulation
        # independent of Python set iteration order.
        ids = sorted(active)
        rates = (fair_rates({i: paths[i] for i in ids}, capacities) if shared
                 else {i: solo_rates[i] for i in ids})
        next_rate_event = float('inf')
        if rate_policy is not None:
            rates, next_rate_event = rate_policy.update(now, rates)
        dt = min(remaining[i] / rates[i] for i in ids)
        if events:
            dt = min(dt, max(0., events[0][0] - now))
        dt = min(dt, next_rate_event-now)
        if dt < 0:raise ArithmeticError('rate policy returned a past event')
        for i in ids:
            remaining[i] = max(0., remaining[i] - rates[i] * dt)
        now += dt
        for i in ids:
            if remaining[i] <= max(1e-7, by_id[i].bytes * 1e-12):
                active.remove(i)
                remaining[i] = 0.
                heapq.heappush(events, (now + forward[i], 'data_ready', i))
                heapq.heappush(events, (now + forward[i] + reverse[i], 'ack_done', i))
    if acked != len(by_id) or started != len(by_id):
        raise ValueError('queue dependency deadlock or incomplete plan')
    return dict(predicted_ns=last_data * 1000, ack_drain_ns=last_ack * 1000,
                events=trace, slots=slots, peak_send_slots=peak_send,
                peak_receive_slots=peak_recv, shared=shared,
                model=('pooled-slot fixed-FIFO fluid diagnostic; NOT ns-3 performance'
                       if rate_policy is None else rate_policy.description))
