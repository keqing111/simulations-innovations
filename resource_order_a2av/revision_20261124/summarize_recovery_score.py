"""Descriptive ordering check within each retained-input group, not inference."""
import argparse
import itertools
import json
from pathlib import Path


def compare(records,tolerance_ns=1.):
    groups={};failures=[]
    for row in records:
        if row['status']!='success':failures.append(row);continue
        key=row['recovery_us'];group=groups.setdefault(key,{})
        if row['method'] in group:raise ValueError('duplicate method/period')
        group[row['method']]=row
    comparisons=[]
    for period,group in groups.items():
        for a,b in itertools.combinations(sorted(group),2):
            predicted=group[a]['predicted_ns']-group[b]['predicted_ns']
            actual=group[a]['actual_ns']-group[b]['actual_ns']
            result=('actual-tie' if abs(actual)<=tolerance_ns else
                    'prediction-tie' if abs(predicted)<=tolerance_ns else
                    'correct' if actual*predicted>0 else 'wrong')
            comparisons.append(dict(recovery_us=period,a=a,b=b,result=result,
                                    predicted_delta_ns=predicted,actual_delta_ns=actual))
    return dict(comparisons=comparisons,failed=failures,
                interpretation='pair relations share plans and input; not independent samples')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group',action='append',required=True,help='LABEL=SCORES_JSON')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();output={}
    for spec in args.group:
        label,path=spec.split('=',1)
        if label in output:raise ValueError('duplicate group')
        data=json.loads(Path(path).read_text())
        output[label]=dict(source=path,**compare(data))
    with args.output.open('x') as stream:json.dump(output,stream,indent=2)
    for label,group in output.items():
        for period in sorted({r['recovery_us'] for r in group['comparisons']}):
            counts={kind:sum(r['result']==kind and r['recovery_us']==period for r in group['comparisons'])
                    for kind in ('correct','wrong','prediction-tie','actual-tie')}
            print(label,period,counts)


if __name__=='__main__':main()
