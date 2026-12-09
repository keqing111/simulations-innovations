"""Compact figure from a verified snapshot; unfinished campaigns need --preview."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from paired_summary import analyze, normalize, verify_results, METHODS, TOPOLOGIES, SLOTS

BASELINES=METHODS[:-1]
LABELS=('Cyclic','Interleaved\ncyclic','XOR','Interleaved\nXOR','Shortest\nfirst','Longest\nfirst',
        'Isolated-time\ngreedy','First\nphase')


def prepare_data(records,*,preview=False):
    indexed=normalize(records)
    if not preview and len(indexed)!=360:
        raise ValueError('unfinished matrix: wait for all 360 terminal records or use --preview')
    result=analyze(records)
    comparisons={(r['topology'],r['slots'],r['baseline']):r for r in result['comparisons']
                 if r['candidate']=='leximax'}
    # No derived gate and no per-input "best" oracle in the figure.
    grid=[[comparisons[fabric,slots,method] for method in BASELINES]
          for fabric in TOPOLOGIES for slots in SLOTS]
    return grid,result


def render(grid,root,*,preview=False,test_label=None):
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    values=np.array([[r['gm_time_reduction_pct'] if r['n_pairs'] else np.nan for r in row] for row in grid])
    finite=values[np.isfinite(values)]
    bound=max(5.,float(np.max(np.abs(finite))) if finite.size else 5.)
    cmap=plt.get_cmap('RdBu').copy();cmap.set_bad('#eeeeee')
    fig,axes=plt.subplots(2,1,figsize=(7.2,4.5))
    for index,(ax,fabric) in enumerate(zip(axes,TOPOLOGIES)):
        block=values[index*4:(index+1)*4]
        art=ax.imshow(block,cmap=cmap,vmin=-bound,vmax=bound,aspect='auto')
        ax.set_xticks(range(8),LABELS,fontsize=7)
        ax.set_yticks(range(4),SLOTS,fontsize=8)
        ax.set_ylabel('Slots per GPU',fontsize=8)
        ax.tick_params(length=0)
        for spine in ax.spines.values():spine.set_visible(False)
        for i in range(4):
            for j in range(8):
                row=grid[index*4+i][j]
                text=f"{block[i,j]:+.2f}%\nn={row['n_pairs']}" if row['n_pairs'] else 'Unavailable\nn=0'
                color='white' if np.isfinite(block[i,j]) and abs(block[i,j])>bound*.65 else 'black'
                ax.text(j,i,text,ha='center',va='center',fontsize=7,color=color)
        label='Heterogeneous tree' if fabric=='tree' else 'Heterogeneous Leaf–Spine'
        ax.text(.5,-.40,f"({'ab'[index]}) {label}",transform=ax.transAxes,ha='center',fontsize=9)
    fig.subplots_adjust(left=.09,right=.86,bottom=.15,top=.91,hspace=.9)
    bar=fig.colorbar(art,cax=fig.add_axes([.89,.24,.018,.58]))
    bar.set_label('Paired communication-time reduction (%)',fontsize=8)
    bar.ax.tick_params(labelsize=8)
    if test_label:fig.suptitle(test_label,fontsize=10,color='darkred')
    elif preview:fig.suptitle('INCOMPLETE MATRIX — descriptive preview only',fontsize=10,color='darkred')
    for ext in ('pdf','png'):fig.savefig(root/f'sensitivity.{ext}',dpi=250,bbox_inches='tight')
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--preview',action='store_true')
    args=parser.parse_args()
    raw=(args.snapshot/'source-summary.csv').read_bytes()
    provenance=json.loads((args.snapshot/'manifest.json').read_text())
    sha=hashlib.sha256(raw).hexdigest()
    if provenance['source_sha256']!=sha:raise ValueError('snapshot hash mismatch')
    records=list(csv.DictReader(io.StringIO(raw.decode())))
    verify_results(records)
    grid,result=prepare_data(records,preview=args.preview)
    args.output.mkdir(parents=True,exist_ok=False)
    render(grid,args.output,preview=args.preview)
    # A compact companion table for the same fixed method, not best-of-input
    # selection; population dispersion and missing conditions stay explicit.
    selected=[r for r in result['means'] if r['method']=='leximax']
    with (args.output/'completion_dispersion.csv').open('x') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(selected[0]));writer.writeheader();writer.writerows(selected)
    (args.output/'manifest.json').write_text(json.dumps(dict(snapshot=str(args.snapshot.resolve()),
        snapshot_sha256=sha,script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        preview=args.preview,recorded=len(records),candidate='frozen leximax',baselines=BASELINES,
        missing='gray cells or reduced paired n; never imputed as zero',
        ratio='100 * (1 - exp(mean(log(T_candidate / T_baseline))))',
        purpose='local figure preparation, not an approved manuscript replacement'),indent=2)+'\n')
    (args.output/'CAPTION_NOTES.txt').write_text(
        'Frozen Resource-Order versus each comparison method under endpoint concurrency. '
        'Each GPU has C send slots and C receive slots, with C given by the row label. '
        'Positive values denote shorter communication time. Each cell uses paired inputs; '
        'n is the number of successful pairs, not independent simulation repetitions. '
        'All comparisons use the same ACK-gated FIFO execution model. '
        'Unfinished/failed/unavailable inputs are not assigned a fictitious completion time.\n'
        'This figure does not supply the missing recent research baseline or ACK-timing sensitivity.\n')


if __name__=='__main__':main()
