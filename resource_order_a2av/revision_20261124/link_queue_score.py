"""Diagnostic FIFO link queues, not a packet simulator or a time bound.

Each whole message is one nonpreemptive job on each directed link. It reaches
the next link after serialization plus propagation (store-and-forward). This
deliberately coarse alternative includes persistent queue backlogs, unlike
instantaneous fair sharing, but omits packet pipelining, DCQCN and PFC. Its
ranking must be checked against retained ns-3 results before use in a planner.
The exported plan, physical network and frozen scheduler are never modified.
"""
from collections import deque
import heapq
import itertools

from resource_order.model import Plan


def evaluate(plan, network, *, slots=1, keep_events=True):
    if type(slots) is not int or slots < 1:
        raise ValueError('slots must be a positive integer')
    plan = Plan.from_order(plan.messages, plan.order)
    by_id = {f.id:f for f in plan.messages}
    n = network.gpu_count
    paths = {i:network.path(f.src, f.dst) for i,f in by_id.items()}
    reverse = {i:network.delay_us(f.dst, f.src) for i,f in by_id.items()}
    send = [deque() for _ in range(n)]
    receive = [deque() for _ in range(n)]
    for i in plan.order:
        f = by_id[i]
        send[f.src].append(i);receive[f.dst].append(i)
    busy_s, busy_r = [0]*n, [0]*n
    credits, trace, queue_end = set(), {}, {}
    events, serial = [], itertools.count()
    now = delivery = drain = 0.
    acked = 0

    def record(i, kind):
        if keep_events:trace[i,kind] = now

    def enqueue(t, kind, i, hop=0):
        heapq.heappush(events, (t, next(serial), kind, i, hop))

    def pump_receive(dst):
        while receive[dst] and busy_r[dst] < slots:
            i = receive[dst].popleft()
            busy_r[dst] += 1
            record(i, 'credit_send')
            enqueue(now + reverse[i], 'credit_arrive', i)

    def pump_send(src):
        while send[src] and busy_s[src] < slots:
            i = send[src][0]
            if i not in credits:break
            send[src].popleft();credits.remove(i);busy_s[src] += 1
            record(i, 'data_release')
            enqueue(now, 'link_arrive', i)

    for dst in range(n):pump_receive(dst)
    while events:
        now, _, kind, i, hop = heapq.heappop(events)
        f = by_id[i]
        if kind == 'credit_arrive':
            record(i, kind);credits.add(i);pump_send(f.src)
        elif kind == 'link_arrive':
            edge = paths[i][hop]
            link = network.links[edge]
            end = max(now, queue_end.get(edge, 0.)) + f.bytes*.008/link.gbps
            queue_end[edge] = end
            last = hop + 1 == len(paths[i])
            enqueue(end + link.delay_us, 'data_ready' if last else 'link_arrive', i, hop+1)
        elif kind == 'data_ready':
            record(i, kind);delivery = now;busy_r[f.dst] -= 1
            pump_receive(f.dst)
            enqueue(now + reverse[i], 'ack_done', i)
        else:
            record(i, kind);drain = now;busy_s[f.src] -= 1;acked += 1
            pump_send(f.src)
    if acked != len(by_id) or any(busy_s) or any(busy_r):
        raise ValueError('incomplete plan or endpoint deadlock')
    return dict(delivery_us=delivery, ack_drain_us=drain, events=trace, slots=slots,
                model='whole-message FIFO store-and-forward surrogate; NOT ns-3 or a time bound')
