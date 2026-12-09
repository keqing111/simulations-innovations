"""Long-message list scheduling with explicit multi-slot planning releases.

Only exports FIFO order. Fluid times are planning approximations, never enforced
in the packet runtime. The selection ablation changes ties, not sharing physics.
"""
from collections import defaultdict
import heapq

from resource_order.model import Plan
from resource_order.readiness import fair_rates


def construct(messages, network, *, remote_slots=4, local_slots=2, shared=True):
    messages = tuple(messages)
    Plan.from_order(messages, [f.id for f in messages])
    for value in (remote_slots, local_slots):
        if type(value) is not int or value < 1:
            raise ValueError('positive integer slots required')
    by_id = {f.id: f for f in messages}
    paths = {f.id: network.path(f.src, f.dst) for f in messages}
    capacities = {e: link.gbps/.008 for e, link in network.links.items()}
    delay = {f.id: network.delay_us(f.src, f.dst) for f in messages}
    reverse = {f.id: network.delay_us(f.dst, f.src) for f in messages}
    pool = {f.id: ('local' if f.src//network.gpus_per_server ==
                  f.dst//network.gpus_per_server else 'remote') for f in messages}
    slots = dict(local=local_slots, remote=remote_slots)
    remaining = {f.id: float(f.bytes) for f in messages}
    pending = set(by_id)
    active, credit = set(), set()
    send, receive = defaultdict(int), defaultdict(int)
    events, order, records = [], [], {}
    now = last_data = 0.
    peak_send = peak_receive = 0
    while pending or events or active:
        while events and events[0][0] <= now + 1e-9:
            _, kind, i = heapq.heappop(events)
            f = by_id[i]
            if kind == 'start':
                credit.remove(i)
                active.add(i)
                records[i]['start_us'] = now
            elif kind == 'data':
                receive[f.dst, pool[i]] -= 1
                records[i]['data_us'] = now
                last_data = max(last_data, now)
            else:
                send[f.src, pool[i]] -= 1
                records[i]['ack_us'] = now
        # Adding work changes only these cached path workloads until time moves.
        loads = defaultdict(float)
        for i in sorted(active | credit):
            for e in paths[i]:
                loads[e] += remaining[i]/capacities[e]
        while True:
            eligible = [i for i in pending if
                        send[by_id[i].src, pool[i]] < slots[pool[i]] and
                        receive[by_id[i].dst, pool[i]] < slots[pool[i]]]
            if not eligible:
                break
            largest = max(by_id[i].bytes for i in eligible)
            choices = [i for i in eligible if by_id[i].bytes == largest]
            peak = max(loads.values(), default=0.)
            def key(i):
                f = by_id[i]
                work = [(e, f.bytes/capacities[e]) for e in paths[i]]
                if shared:
                    resource_key = (round(max(peak, max(loads[e]+w for e, w in work)), 9),
                                    round(sum(2*loads[e]*w+w*w for e, w in work), 9))
                else:
                    resource_key = ()
                return resource_key + (f.src, f.dst, i)
            chosen = min(choices, key=key)
            f = by_id[chosen]
            pending.remove(chosen)
            order.append(chosen)
            credit.add(chosen)
            send[f.src, pool[chosen]] += 1
            receive[f.dst, pool[chosen]] += 1
            peak_send = max(peak_send, send[f.src, pool[chosen]])
            peak_receive = max(peak_receive, receive[f.dst, pool[chosen]])
            records[chosen] = dict(reserve_us=now)
            heapq.heappush(events, (now+reverse[chosen], 'start', chosen))
            for e in paths[chosen]:
                loads[e] += f.bytes/capacities[e]
        if events and events[0][0] <= now+1e-9:
            continue
        if not active:
            if not events:
                if pending:
                    raise ArithmeticError('pending flow without future release')
                break
            now = events[0][0]
            continue
        rates = fair_rates({i: paths[i] for i in sorted(active)}, capacities)
        dt = min(remaining[i]/rates[i] for i in active)
        if events:
            dt = min(dt, max(0., events[0][0]-now))
        for i in active:
            remaining[i] = max(0., remaining[i]-rates[i]*dt)
        now += dt
        finished = [i for i in sorted(active)
                    if remaining[i] <= max(1e-7, by_id[i].bytes*1e-12)]
        for i in finished:
            remaining[i] = 0.
            active.remove(i)
            records[i]['serialize_us'] = now
            heapq.heappush(events, (now+delay[i], 'data', i))
            heapq.heappush(events, (now+delay[i]+reverse[i], 'ack', i))
    return Plan.from_order(messages, order), dict(
        events=records, predicted_delivery_us=last_data, shared_selection=shared,
        peak_send=peak_send, peak_receive=peak_receive,
        remote_slots=remote_slots, local_slots=local_slots,
        model='fluid release list construction; NOT packet-level performance',
        execution='whole-message FIFO; no enforced time or barrier')
