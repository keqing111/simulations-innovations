"""Exact tail-time accounting on retained phase pairs, with rate diagnostics."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path


def rows(path):
    stream=path.open() if path.exists() else gzip.open(str(path)+'.gz','rt')
    with stream:yield from csv.DictReader(stream,skipinitialspace=True)


def load_events(folder):
    data=json.loads((folder/'plan.json').read_text())
    messages={f['id']:f for f in data['messages']}
    wire={int(k):messages[v] for k,v in data['wire_to_message'].items()}
    events={};begin=None
    for row in rows(folder/'commands.csv.events.csv'):
        if row['event']=='begin':begin=int(row['time_ns'])
        if row['event'] not in ('data_release','data_ready'):continue
        i=int(row['flow_id']);f=wire[i];key=(f['src'],f['dst'])
        target=events.setdefault(key,dict(src=f['src'],dst=f['dst'],bytes=f['bytes']))
        if row['event'] in target:raise ValueError('duplicate pair event')
        target[row['event']]=int(row['time_ns'])
    if begin is None or len(events)!=len(wire):raise ValueError('incomplete payload trace')
    for f in events.values():
        for key in ('data_release','data_ready'):f[key]-=begin
        if not 0<=f['data_release']<=f['data_ready']:raise ValueError('invalid payload chronology')
    result=json.loads((folder/'result.json').read_text())
    if result['status']!='success' or max(f['data_ready'] for f in events.values())!=result['delivery_ns']:
        raise ValueError('trace does not reproduce result delivery time')
    return events,begin,result['delivery_ns']


def account(first,second,key):
    """Delta collective = delta start + delta duration - old tail slack."""
    a,b=first[key],second[key]
    if a['bytes']!=b['bytes']:raise ValueError('different messages')
    old_end=max(f['data_ready'] for f in first.values())
    new_end=max(f['data_ready'] for f in second.values())
    if b['data_ready']!=new_end:raise ValueError('witness is not a new tail')
    result=dict(delta_start_ns=b['data_release']-a['data_release'],
        delta_duration_ns=(b['data_ready']-b['data_release'])-(a['data_ready']-a['data_release']),
        old_tail_slack_ns=old_end-a['data_ready'],collective_delta_ns=new_end-old_end)
    if result['collective_delta_ns']!=result['delta_start_ns']+result['delta_duration_ns']-result['old_tail_slack_ns']:
        raise ArithmeticError('tail accounting identity failed')
    return result


def rate_trace(folder,key,size,begin):
    # External-schedule QPs carry payload+8 in entry.h::SendFlow. FCT output
    # strips that tag, rate.txt does not. Eight-byte control QPs are excluded.
    selected=[dict(time_ns=int(r['time'])-begin,rate_bps=int(r['curr_rate']))
              for r in rows(folder/'rate.txt') if (int(r['src']),int(r['dst']))==key and int(r['size'])==size+8]
    return dict(samples=selected,min_observed_bps=min((r['rate_bps'] for r in selected),default=None))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    source=args.snapshot/'source-summary.csv';raw=source.read_bytes()
    selected={(r['topology'],int(r['seed']),int(r['slots']),r['method']):Path(r['path'])
              for r in csv.DictReader(raw.decode().splitlines())
              if r['method'] in ('cover-joint','leximax') and r['status']=='success'}
    output=[];details=[]
    for fabric,seed,slots,method in sorted(selected):
        if method!='cover-joint' or (fabric,seed,slots,'leximax') not in selected:continue
        a_path=selected[fabric,seed,slots,method];b_path=selected[fabric,seed,slots,'leximax']
        first,begin_a,time_a=load_events(a_path);second,begin_b,time_b=load_events(b_path)
        if {k:f['bytes'] for k,f in first.items()}!={k:f['bytes'] for k,f in second.items()}:
            raise ValueError('unpaired input demands')
        # Deterministic tie-breaking, not a choice based on the explanation.
        tail=min(k for k,f in second.items() if f['data_ready']==time_b)
        rates_a=rate_trace(a_path,tail,first[tail]['bytes'],begin_a)
        rates_b=rate_trace(b_path,tail,second[tail]['bytes'],begin_b)
        row=dict(topology=fabric,seed=seed,slots=slots,src=tail[0],dst=tail[1],bytes=first[tail]['bytes'],
            phase1_ns=time_a,phase2_ns=time_b,
            phase1_start_ns=first[tail]['data_release'],phase2_start_ns=second[tail]['data_release'],
            phase1_fct_ns=first[tail]['data_ready']-first[tail]['data_release'],
            phase2_fct_ns=second[tail]['data_ready']-second[tail]['data_release'],
            phase1_min_rate_bps=rates_a['min_observed_bps'],phase2_min_rate_bps=rates_b['min_observed_bps'],
            **account(first,second,tail))
        output.append(row)
        details.append(dict(**row,phase1_path=str(a_path),phase2_path=str(b_path),
                            phase1_rates=rates_a,phase2_rates=rates_b))
    if not output:raise ValueError('no complete paired conditions')
    args.output.mkdir(parents=True,exist_ok=False)
    with (args.output/'tails.csv').open('x') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(output[0]));writer.writeheader();writer.writerows(output)
    (args.output/'details.json').write_text(json.dumps(details,indent=2)+'\n')
    (args.output/'manifest.json').write_text(json.dumps(dict(kind='retained trace accounting; not a new replay',
        source=str(source.resolve()),snapshot_sha256=hashlib.sha256(raw).hexdigest(),
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),paired_conditions=len(output),
        rate_size_convention='external-schedule QP payload + 8 bytes; FCT excludes the tag'),indent=2)+'\n')
    print(json.dumps(output,indent=2))


if __name__=='__main__':main()
