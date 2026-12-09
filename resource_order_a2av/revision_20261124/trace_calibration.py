"""Measured per-message timings for a simulation-assisted development trial.

These are order-dependent observations, not fixed physical path parameters.
Fitting the source trace is a consistency check, not predictive validation.
"""
import heapq

KINDS=('credit_send','credit_arrive','data_release','data_ready','ack_done')


def extract(plan, rows, wire_to_message):
    flows={f.id:f for f in plan.messages}
    mapping={int(k):int(v) for k,v in wire_to_message.items()}
    if len(mapping)!=len(flows) or set(mapping.values())!=set(flows):
        raise ValueError('wire mapping differs from demand')
    events, begins, ends={},[],[]
    previous=-1
    for row in rows:
        t=int(row['time_ns']);kind=row['event'];wire=int(row['flow_id'])
        if t<previous:
            raise ValueError('decreasing event time')
        previous=t
        if kind=='begin':begins.append(t)
        if kind=='finished':ends.append(t)
        if kind not in KINDS:continue
        if wire not in mapping or (wire,kind) in events:
            raise ValueError('unknown or duplicate event')
        events[wire,kind]=t
    if len(begins)!=1 or len(ends)!=1 or len(events)!=len(flows)*5:
        raise ValueError('incomplete trace')
    costs={}; observed={}
    for wire,ident in mapping.items():
        timestamps=[events[wire,k] for k in KINDS]
        if timestamps!=sorted(timestamps) or not begins[0]<=timestamps[0]<=timestamps[-1]<=ends[0]:
            raise ValueError('invalid event order')
        grant,credit,start,done,ack=timestamps
        flow=flows[ident]
        costs[flow.src,flow.dst]=((done-start)/1000,(credit-grant)/1000,0.,(ack-done)/1000)
        observed[flow.src,flow.dst]=tuple((t-begins[0])/1000 for t in timestamps)
    return costs,dict(observed=observed,observed_delivery_us=max(v[3] for v in observed.values()))


def reconstruct(cover, costs, *, slots):
    """Full heap reference recurrence, independent of native prefix reuse."""
    n=len(cover[0]);tx=[[0.]*slots for _ in range(n)];rx=[[0.]*slots for _ in range(n)]
    sent=[0.]*n;credited=[0.]*n;events={}
    for row in cover:
        for src,dst in enumerate(row):
            if (src,dst) not in costs:continue
            forward,credit,serial,ack=costs[src,dst]
            grant=max(credited[dst],heapq.heappop(rx[dst]))
            arrival=grant+credit
            start=max(sent[src],heapq.heappop(tx[src]),arrival)
            done=start+forward+serial
            heapq.heappush(rx[dst],done);heapq.heappush(tx[src],done+ack)
            credited[dst]=grant;sent[src]=start
            events[src,dst]=(grant,arrival,start,done,done+ack)
    return events
