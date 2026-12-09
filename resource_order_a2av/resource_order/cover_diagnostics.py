"""Observed dependency witnesses and physical uplink service, not counterfactual attribution.

The last message's selected predecessor chain telescopes exactly to delivery.
Service heat maps show actual payload packet egress occupancy, not eligibility
or idle-with-demand. Fixed cases are selected by inputs, never by speedup.
"""
import argparse
import csv
import gzip
import json
from pathlib import Path

from .diagnostics import analyze,merge_intervals
from .cover_report import port_intervals


def trace_open(path):
    """Read retained CSV or its lossless gzip form without materializing it."""
    path=Path(path)
    return path.open() if path.exists() else gzip.open(str(path)+'.gz','rt')


def interval_overlap_length(left,right):
    left=merge_intervals(left);right=merge_intervals(right);i=j=total=0
    while i<len(left) and j<len(right):
        a,b=left[i];c,d=right[j];total+=max(0,min(b,d)-max(a,c))
        if b<=d:i+=1
        else:j+=1
    return total


def interval_difference(left,right):
    """Disjoint portions of left not covered by right, both in integer ns."""
    left=merge_intervals(left);right=merge_intervals(right);result=[];j=0
    for start,end in left:
        while j<len(right) and right[j][1]<=start:j+=1
        cursor=start;k=j
        while k<len(right) and right[k][0]<end:
            a,b=right[k]
            if cursor<a:result.append((cursor,min(a,end)))
            cursor=max(cursor,b)
            if cursor>=end:break
            k+=1
        if cursor<end:result.append((cursor,end))
    return result


def resource_gap_queue_state(root,edge):
    """Partition internal nonpayload gaps using actual wire service/queue events.

    Queue callbacks log total egress queue bytes after enqueue/dequeue events.
    Positive queued bytes are NOT proof that a packet is eligible (PFC and
    priorities still apply). Empty queue plus idle transmitter is arrival-limited
    at this port, not necessarily avoidable by scheduling. Before the first
    observed queue state we report unknown, never assume an empty queue.
    """
    root=Path(root);edge=tuple(edge);indices={};target=None
    for line in (root/'topology.txt').read_text().splitlines()[2:]:
        u,v,*_=line.split();u=int(u);v=int(v)
        for a,b in ((u,v),(v,u)):
            indices[a]=indices.get(a,0)+1
            if (a,b)==edge:target=(a,indices[a])
    if target is None:raise ValueError('resource not found')
    with (root/'commands.csv.events.csv').open() as f:
        begin=next(int(r['time_ns']) for r in csv.DictReader(f) if r['event']=='begin')
    payload=[];wire=[]
    with trace_open(root/'native_wan.csv') as f:
        for r in csv.DictReader(f):
            if (int(r['node_id']),int(r['port_id']))!=target:continue
            start=int(r['start_ns'])-begin;duration=int(r['duration_ns'])
            if duration<0:raise ValueError('negative transmission duration')
            wire.append((start,start+duration))
            if int(r['kind'])==0 and int(r['payload_bytes'])>0:payload.append((start,start+duration))
    payload=merge_intervals(payload);wire=merge_intervals(wire)
    gaps=[(left[1],right[0]) for left,right in zip(payload,payload[1:]) if right[0]>left[1]]
    idle=interval_difference(gaps,wire)
    states=[]
    with trace_open(root/'native_wan_queue.csv') as f:
        for r in csv.DictReader(f):
            if (int(r['node_id']),int(r['port_id']))!=target:continue
            t=int(r['time_ns'])-begin;q=int(r['queue_bytes'])
            if q<0 or (states and t<states[-1][0]):raise ValueError('invalid queue events')
            if states and t==states[-1][0]:states[-1]=(t,q)
            else:states.append((t,q))
    positive=[];zero=[];finish=payload[-1][1] if payload else 0
    for index,(t,q) in enumerate(states):
        stop=min(finish,states[index+1][0] if index+1<len(states) else finish)
        if stop>t:(positive if q else zero).append((t,stop))
    total=sum(b-a for a,b in gaps);idle_ns=sum(b-a for a,b in idle)
    queued=interval_overlap_length(idle,positive);empty=interval_overlap_length(idle,zero)
    unknown=idle_ns-queued-empty
    if unknown<0:raise ValueError('queue categories overlap')
    return dict(edge=edge,internal_nonpayload_ns=total,nonpayload_wire_service_ns=total-idle_ns,
                payload_first_start_ns=payload[0][0] if payload else None,
                payload_last_end_ns=payload[-1][1] if payload else None,
                payload_service_ns=sum(b-a for a,b in payload),
                tx_idle_queue_positive_ns=queued,tx_idle_queue_empty_ns=empty,
                tx_idle_queue_unknown_ns=unknown,queue_observations=len(states),
                note='Observed port state; queued does not imply eligible, empty does not imply avoidable.')


def resource_gap_readiness(root,edge,messages):
    """Partition INTERNAL nonpayload gaps by released-but-not-past-link demand.

    An in-flight message need not have a packet ready at this port. The first
    category includes propagation, other queues and congestion control; the
    second says no released message still needs this resource. Neither is an
    estimate of avoidable idle time or counterfactual scheduling improvement.
    """
    root=Path(root);edge=tuple(edge);indices={};target=None
    for line in (root/'topology.txt').read_text().splitlines()[2:]:
        u,v,*_=line.split();u=int(u);v=int(v)
        for a,b in ((u,v),(v,u)):
            indices[a]=indices.get(a,0)+1
            if (a,b)==edge:target=(a,indices[a])
    if target is None:raise ValueError('resource not found')
    plan=json.loads((root/'plan.json').read_text());mapping={int(k):v for k,v in plan['wire_to_message'].items()}
    by_id={m['id']:m for m in messages}
    with (root/'commands.csv.events.csv').open() as f:
        begin=next(int(r['time_ns']) for r in csv.DictReader(f) if r['event']=='begin')
    next_hop={(int(a),int(d)):int(v) for a,d,v in
              (line.split(',') for line in (root/'routes.csv').read_text().splitlines())}
    required=set()
    for m in messages:
        node=m['src'];seen=set()
        while node!=m['dst']:
            if node in seen:raise ValueError('route loop')
            seen.add(node);neighbor=next_hop[node,m['dst']]
            if (node,neighbor)==edge:required.add(m['id'])
            node=neighbor
    busy=[];last={}
    with trace_open(root/'native_wan.csv') as f:
        for r in csv.DictReader(f):
            if (int(r['node_id']),int(r['port_id']))!=target or int(r['kind'])!=0 or int(r['payload_bytes'])<=0:continue
            ident=mapping[int(r['flow_id'])];start=int(r['start_ns'])-begin;end=start+int(r['duration_ns'])
            if ident not in required or start<by_id[ident]['start_ns']:raise ValueError('unexpected packet/flow timing')
            busy.append((start,end));last[ident]=max(last.get(ident,0),end)
    if set(last)!=required:raise ValueError('resource payload coverage incomplete')
    merged=merge_intervals(busy)
    gaps=[(left[1],right[0]) for left,right in zip(merged,merged[1:]) if right[0]>left[1]]
    active=[(by_id[i]['start_ns'],end) for i,end in last.items()]
    total=sum(b-a for a,b in gaps);inflight=interval_overlap_length(gaps,active)
    return dict(edge=edge,messages=len(required),internal_nonpayload_ns=total,
                released_pending_gap_ns=inflight,no_released_pending_gap_ns=total-inflight,
                note='Actual event partition, not avoidable idle time or causal attribution.')


def capacity_certificate(messages, cover, network):
    """Exact rational certificate for the capacity proxy, NOT actual makespan.

    sum_k max_e w[k,e] >= max_e sum_k w[k,e]. Equality means the same
    maximally loaded resource dominates every nonempty group (ties allowed).
    Decimal input link rates are treated as exact, and all messages are checked
    to occur once. No runtime trace or performance result enters the test.
    """
    from collections import defaultdict
    from fractions import Fraction
    from .cover import cover_plan
    messages = tuple(messages); cover = tuple(tuple(row) for row in cover)
    if any(len(row) != network.gpu_count or set(row) != set(range(network.gpu_count)) for row in cover):
        raise ValueError('groups must be complete matchings')
    cover_plan(messages, cover, range(network.gpu_count))  # byte/pair coverage
    by_pair = {(f.src, f.dst): f for f in messages}
    total = defaultdict(Fraction); groups = []
    for row in cover:
        load = defaultdict(Fraction)
        for src, dst in enumerate(row):
            f = by_pair.get((src, dst))
            if f is None:
                continue
            for edge in network.path(src, dst):
                value = Fraction(f.bytes, 125) / Fraction(str(network.links[edge].gbps))
                load[edge] += value
                total[edge] += value
        groups.append(load)
    phi = sum((max(g.values(), default=Fraction()) for g in groups), Fraction())
    lower = max(total.values(), default=Fraction())
    critical = min((e for e, v in total.items() if v == lower), default=None)
    slack = [max(g.values(), default=Fraction()) - g.get(critical, Fraction()) for g in groups]
    return dict(capacity_lower_us=float(lower), phi_us=float(phi),
                exact_lower=str(lower), exact_phi=str(phi), exact_gap=str(phi-lower),
                critical_resource=critical, group_slack_us=[float(v) for v in slack],
                capacity_proxy_globally_minimal=(phi == lower),
                note='Exact for capacity proxy only; no asynchronous optimality claim.')


def observed_chain(messages):
    by_id={m['id']:m for m in messages}
    if not messages:return dict(delivery_ns=0,transfer_ns=0,ack_gate_ns=0,credit_gate_ns=0,chain=[])
    ident=max(messages,key=lambda m:m['data_ns'])['id'];delivery=by_id[ident]['data_ns']
    chain=[];seen=set()
    while ident is not None:
        if ident in seen:raise ValueError('observed predecessor cycle')
        seen.add(ident);m=by_id[ident]
        sender=m['sender_ready_ns']>=m['credit_arrive_ns']
        previous=m['send_predecessor'] if sender else m['receive_predecessor']
        origin=by_id[previous]['data_ns'] if previous is not None else 0
        gate=m['start_ns']-origin;transfer=m['data_ns']-m['start_ns']
        if gate<0 or transfer<0:raise ValueError('invalid event order')
        if m['extra_release_wait_ns']!=0:raise ValueError('unexpected release delay')
        chain.append(dict(id=ident,previous=previous,gate='ack' if sender else 'credit',
                          gate_ns=gate,transfer_ns=transfer))
        ident=previous
    result=dict(delivery_ns=delivery,transfer_ns=sum(m['transfer_ns'] for m in chain),
        ack_gate_ns=sum(m['gate_ns'] for m in chain if m['gate']=='ack'),
        credit_gate_ns=sum(m['gate_ns'] for m in chain if m['gate']=='credit'),chain=chain)
    if result['transfer_ns']+result['ack_gate_ns']+result['credit_gate_ns']!=delivery:
        raise ValueError('dependency witness does not telescope to collective completion')
    return result


def occupancy(intervals,finish,bins):
    """Fraction of each equal-width time bin occupied by payload egress."""
    if finish<=0 or bins<=0:raise ValueError('positive time and bin count required')
    width=finish/bins;values=[0.]*bins
    for start,end in merge_intervals(intervals):
        start=max(0,start);end=min(finish,end)
        if end<=start:continue
        for i in range(max(0,int(start/width)),min(bins,int(end/width)+1)):
            values[i]+=max(0,min(end,(i+1)*width)-max(start,i*width))/width
    if any(v>1+1e-9 for v in values):raise ValueError('overlapping occupancy exceeds capacity')
    return values


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--study',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seed',type=int,default=31)
    p.add_argument('--kib',type=int,default=4096)
    p.add_argument('--profile',choices=['heterogeneous','uniform'],default='heterogeneous')
    p.add_argument('--topologies',nargs='+',choices=['tree','leaf-spine'],default=['tree','leaf-spine'])
    p.add_argument('--methods',nargs=2,default=['spreadout-server','cover-joint'])
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False)
    with a.study.open() as f:rows=list(csv.DictReader(f))
    results=[];maps=[]
    for top in a.topologies:
        for method in a.methods:
            cases=[r for r in rows if r['gpus']=='128' and r['topology']==top and r['load']=='zipf'
                   and int(r['seed'])==a.seed and r['profile']==a.profile
                   and int(r['kib_per_rank'])==a.kib and r['method']==method]
            if len(cases)!=1:raise ValueError('expected exactly one frozen case: '+str((top,method)))
            root=Path(cases[0]['path']);summary,messages,resources=analyze(root)
            witness=observed_chain(messages)
            # 128 GPUs, 16 local switches, then four ToRs and the upper layer.
            selected=[(r['src'],r['dst']) for r in resources if 144<=r['src']<148 and r['dst']>=148]
            selected.sort();critical=resources[:4]
            critical_edges=[(r['src'],r['dst']) for r in critical]
            iv=port_intervals(root,set(selected+critical_edges))
            union=merge_intervals([interval for edge in selected for interval in iv[edge]])
            busy=sum(e-s for edge in selected for s,e in iv[edge]);any_busy=sum(e-s for s,e in union)
            record=dict(topology=top,profile=a.profile,seed=a.seed,kib_per_rank=a.kib,method=method,path=str(root),summary=summary,witness=witness,
                uplink_busy_ns=busy,uplink_any_busy_ns=any_busy,
                concurrent_uplinks_when_any_busy=busy/any_busy,
                uplinks=[r for r in resources if (r['src'],r['dst']) in selected],
                critical_resources=critical)
            results.append(record);maps.append((record,selected,iv))
    # Required bytes and selected resources must not change with the ordering.
    for left,right in zip(results[::2],results[1::2]):
        for category in ('uplinks','critical_resources'):
            work=lambda r:sorted((v['src'],v['dst'],v['required_bytes'],v['gbps']) for v in r[category])
            if work(left)!=work(right):raise ValueError('link demands or capacities differ')
    (a.output/'observed.json').write_text(json.dumps(results,indent=2)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    def node_label(node,top):
        if node<128:return f'GPU {node}'
        if node<144:return f'Server {node-128}'
        if node<148:return f'ToR {node-144}'
        if top=='tree':return 'Core' if node==150 else f'Agg {node-148}'
        return f'Spine {node-148}'
    for view in ('uplink','critical'):
        fig,axes=plt.subplots(len(a.topologies),2,figsize=(10,3*len(a.topologies)),layout='constrained',squeeze=False)
        for index,(record,selected,iv) in enumerate(maps):
            if view=='critical':selected=[(r['src'],r['dst']) for r in record['critical_resources']]
            ax=axes[index//2,index%2]
            limit=max(results[index//2*2+i]['summary']['delivery_ns'] for i in (0,1))
            values=[occupancy(iv[e],limit,120) for e in selected]
            im=ax.imshow(values,origin='upper',aspect='auto',vmin=0,vmax=1,cmap='viridis',
                extent=(0,limit/1e6,len(selected)-.5,-.5))
            labels=[f'{node_label(s,record["topology"])} -> {node_label(d,record["topology"])}' for s,d in selected]
            ax.set_yticks(range(len(selected)),labels,fontsize=8)
            finish=record['summary']['delivery_ns']/1e6;ax.axvline(finish,color='red',lw=1,ls='--')
            ax.set_title(f'{record["topology"]}, seed {a.seed}, {record["method"]}\nCompletion: {finish:.3f} ms',fontsize=9)
            ax.set_xlabel('Time from collective start (ms)')
        fig.colorbar(im,ax=axes,label='Payload egress occupancy within bin',shrink=.8)
        for ext in ('png','svg'):fig.savefig(a.output/f'{view}-service.{ext}',dpi=180)
        plt.close(fig)
    print(json.dumps([dict(topology=r['topology'],method=r['method'],
        delivery_ns=r['witness']['delivery_ns'],transfer_ns=r['witness']['transfer_ns'],
        ack_gate_ns=r['witness']['ack_gate_ns'],credit_gate_ns=r['witness']['credit_gate_ns'],
        chain_length=len(r['witness']['chain']),concurrency=r['concurrent_uplinks_when_any_busy']) for r in results]))


if __name__=='__main__':main()
