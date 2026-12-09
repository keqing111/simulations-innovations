"""Read-only packet-path diagnosis; never launches or changes a simulation."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from revision_20261123.tail_comparison import rows,load_events,rate_trace
from resource_order.benchmark import network_for


def overlap(start,end,left,right):
    return max(0,min(end,right)-max(start,left))


def injection_summary(samples,start,end,size):
    """Gaps between recorded injection-progress events, not switch idle time."""
    if not samples or samples[-1][1]!=size:raise ValueError('incomplete injection')
    previous=start;progress=0;gaps=[]
    for time,amount in samples:
        if not previous<=time<=end or not progress<amount<=size:
            raise ValueError('invalid injection progress')
        gaps.append((time-previous,previous,time))
        previous,progress=time,amount
    gap,left,right=max(gaps)
    return dict(last_injection_ns=previous,after_injection_ns=end-previous,
                max_progress_gap_ns=gap,max_gap_start_ns=left,max_gap_end_ns=right)


def port_map(net):
    ports={u:0 for u in net.adjacency};result={}
    for u,v in sorted(net.links):
        if u>=v:continue
        for node,peer in ((u,v),(v,u)):
            ports[node]+=1;result[node,peer]=(node,ports[node])
    return result


def analyze(folder,key):
    events,begin,delivery=load_events(folder)
    target=events[key];start=target['data_release'];end=target['data_ready']
    raw=json.loads((folder/'plan.json').read_text());flows={f['id']:f for f in raw['messages']}
    wires=[int(w) for w,i in raw['wire_to_message'].items()
           if (flows[i]['src'],flows[i]['dst'])==key]
    if len(wires)!=1:raise ValueError('requires unsplit unique pair')
    wire=wires[0]
    net=network_for('tree','128','heterogeneous');ports=port_map(net)
    # Confirm physical link configuration rather than assuming the directory name.
    topology=(folder/'topology.txt').read_text().splitlines()
    actual={}
    for line in topology[2:]:
        src,dst,bw,delay,error=line.split()
        edge=(int(src),int(dst))
        actual[edge]=(float(bw.removesuffix('Gbps')),float(delay.removesuffix('us')))
        if error!='0':raise ValueError('unexpected link error model')
    expected={e:link for e,link in net.links.items() if e[0]<e[1]}
    if actual.keys()!=expected.keys():raise ValueError('topology edge set differs')
    for edge,(bw,delay) in actual.items():
        link=expected[edge]
        if not math.isclose(bw,link.gbps,rel_tol=1e-10) or delay!=link.delay_us:
            raise ValueError('topology link parameters differ')
    path=net.path(*key)
    chosen={ports[e]:dict(src=e[0],dst=e[1],gbps=net.links[e].gbps,
        busy_ns=0,target_busy_ns=0,payload_bytes=0,first_target_ns=None,last_target_ns=None,
        competitors=set()) for e in path if e[0]>=net.gpu_count}
    for row in rows(folder/'native_wan.csv'):
        port=(int(row['node_id']),int(row['port_id']))
        if port not in chosen:continue
        t=int(row['start_ns'])-begin;duration=int(row['duration_ns'])
        state=chosen[port];busy=overlap(t,t+duration,start,end)
        state['busy_ns']+=busy
        if int(row['kind'])==0:
            if int(row['flow_id'])==wire:
                state['target_busy_ns']+=busy
                state['payload_bytes']+=int(row['payload_bytes'])
                state['first_target_ns']=t if state['first_target_ns'] is None else min(t,state['first_target_ns'])
                state['last_target_ns']=max(state['last_target_ns'] or t,t+duration)
            elif busy:state['competitors'].add(int(row['flow_id']))
    for state in chosen.values():
        if state['payload_bytes']!=target['bytes']:raise ValueError('path payload differs from demand')
        if state['busy_ns']>end-start:raise ValueError('overlapping link service intervals')
        state['busy_fraction']=state['busy_ns']/(end-start)
        state['competitors']=len(state['competitors'])
    samples=[(int(r['time_ns'])-begin,int(r['injected_bytes']))
             for r in rows(folder/'native_injection.csv') if int(r['flow_id'])==wire]
    cnp=[dict(time_ns=int(r['time'])-begin,count=int(r['cnp_number'])) for r in rows(folder/'cnp.txt')
         if (int(r['src']),int(r['dst']))==key and int(r['size'])==target['bytes']+8]
    rates=rate_trace(folder,key,target['bytes'],begin)
    return dict(path=str(folder),src=key[0],dst=key[1],bytes=target['bytes'],delivery_ns=delivery,
        start_ns=start,end_ns=end,service_ns=end-start,
        injection=injection_summary(samples,start,end,target['bytes']),
        ports=list(chosen.values()),cnp=cnp,rates=rates,
        pfc_lines=sum(1 for _ in rows(folder/'pfc.txt')))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='append',required=True,help='LABEL=PATH')
    parser.add_argument('--pair',nargs=2,type=int,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    results={};sources={}
    for spec in args.run:
        label,value=spec.split('=',1);folder=Path(value).resolve()
        if label in results:raise ValueError('duplicate label')
        results[label]=analyze(folder,tuple(args.pair))
        for name in ('plan.json','result.json','topology.txt','commands.csv.events.csv',
                     'native_wan.csv','native_injection.csv','rate.txt','cnp.txt','pfc.txt'):
            source=folder/name
            if not source.exists():source=Path(str(source)+'.gz')
            digest=hashlib.sha256()
            with source.open('rb') as stream:
                for chunk in iter(lambda:stream.read(2**20),b''):digest.update(chunk)
            sources[str(source)]=digest.hexdigest()
    (args.output/'diagnosis.json').write_text(json.dumps(dict(results=results,sources=sources,
        purpose='retained-trace diagnosis; no new simulation or causal counterfactual'),indent=2)+'\n')
    for name,r in results.items():
        print(name,dict(service_us=round(r['service_ns']/1000,2),
            injection_gap_us=round(r['injection']['max_progress_gap_ns']/1000,2),
            after_injection_us=round(r['injection']['after_injection_ns']/1000,2),
            cnp_last_observed=max((v['count'] for v in r['cnp']),default=0)))


if __name__=='__main__':main()
