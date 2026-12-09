"""A fixed seed-31 mechanism comparison; no selection by observed speedup."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resource_order.diagnostics import analyze
from resource_order.cover_diagnostics import resource_gap_queue_state, observed_chain


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--replot', action='store_true', help='render saved audited records only')
    args = parser.parse_args()
    if args.replot:
        render(json.loads((args.output/'mechanism.json').read_text()), args.output)
        return
    root = Path('results')
    cases = [
        ('Original joint', root/'cover-128-tree-zipf31-4m-joint-01/final',
         root/'tree-leximax128-4m-01/planning.json', 0),
        ('Dependency only', root/'tree-dependency128-4m-01/tree-zipf-s31-4096k-cover-dependency',
         root/'tree-dependency128-4m-01/tree-zipf-s31-4096k-cover-dependency/cover-planning.json', -1),
        ('Lexicographic refinement', root/'tree-leximax128-4m-01/final',
         root/'tree-leximax128-4m-01/planning.json', -1)]
    records = []; critical = None; demand = None
    for name, path, checkpoint, state_index in cases:
        summary, messages, resources = analyze(path)
        if critical is None:
            critical = (resources[0]['src'], resources[0]['dst'])
            demand = sorted((f['src'], f['dst'], f['bytes']) for f in messages)
        elif demand != sorted((f['src'], f['dst'], f['bytes']) for f in messages):
            raise ValueError('demand mismatch')
        resource = next(r for r in resources if (r['src'], r['dst']) == critical)
        queue = resource_gap_queue_state(path, critical)
        if queue['internal_nonpayload_ns'] != resource['internal_nonpayload_ns']:
            raise ValueError('independent gap calculations differ')
        state = json.loads(checkpoint.read_text())['history'][state_index]
        chain = observed_chain(messages)
        parts = dict(first_payload_ns=resource['first_ns'], payload_service_ns=resource['busy_ns'],
                     internal_nonpayload_ns=resource['internal_nonpayload_ns'],
                     tail_after_port_ns=summary['delivery_ns']-resource['last_ns'])
        if min(parts.values()) < 0 or sum(parts.values()) != summary['delivery_ns']:
            raise ValueError('port-interval accounting does not reconstruct collective completion')
        records.append(dict(name=name, path=str(path), delivery_ns=summary['delivery_ns'],
                            phi_us=state['proxy_us'], dependency_us=state['dependency_bound_us'],
                            resource=resource, queue=queue, observed_chain=chain,
                            completion_accounting=parts))
        print(name, summary['delivery_ns'], queue, flush=True)
    if len({r['resource']['required_bytes'] for r in records}) != 1:
        raise ValueError('fixed-route resource work changed')
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/'mechanism.json').write_text(json.dumps(records, indent=2))
    lines = ['# 开发种子31：资源约束与端点依赖缺一不可', '',
             '固定128GPU多级树，Zipf1.2、4MiB/卡；比较三个预先指定方案，整消息与路由不变。', '',
             '| 方法 | Phi/μs | D/μs | 实际交付/μs | 最重端口载荷服务/μs | 端口空闲且队列为空/μs |',
             '|---|---:|---:|---:|---:|---:|']
    for r in records:
        lines.append(f"| {r['name']} | {r['phi_us']:.3f} | {r['dependency_us']:.3f} | "
                     f"{r['delivery_ns']/1000:.3f} | {r['resource']['busy_ns']/1000:.3f} | "
                     f"{r['queue']['tx_idle_queue_empty_ns']/1000:.3f} |")
    lines += ['', '## 完整通信时间的事件区间核对', '',
              'T = 首个载荷包开始时刻 + 载荷服务 + 载荷包之间的非载荷间隙 + 最后端口发送后的尾部。',
              '这是同一时间轴的精确区间恒等式，不是假设各原因相互独立的因果分摊。', '',
              '| 方法 | 起始/μs | 载荷服务/μs | 内部非载荷间隙/μs | 端口之后尾部/μs |',
              '|---|---:|---:|---:|---:|']
    for r in records:
        lines.append('| ' + ' | '.join([r['name']] + [f'{v/1000:.3f}' for v in r['completion_accounting'].values()]) + ' |')
    delta = {k:(records[0]['completion_accounting'][k]-records[2]['completion_accounting'][k])/1000
             for k in records[0]['completion_accounting']}
    lines += ['', f"旧联合到新方案：起始提前{delta['first_payload_ns']:.3f}μs，载荷服务相同，"
              f"内部间隙减少{delta['internal_nonpayload_ns']:.3f}μs，端口后尾部增加{-delta['tail_after_port_ns']:.3f}μs；"
              f"相抵后完整交付减少{sum(delta.values()):.3f}μs。", '',
              f'跟踪有向端口：{critical[0]}→{critical[1]}，由原需求的最大容量工作量选定。',
              'Phi为各逻辑组最大链路工作量之和，D为无争用条件下端点依赖递推；都不是完整拥塞预测。',
              '旧最大值目标在Phi主导时看不到D的继续下降；字典序规则允许同等资源代价下改善端点顺序。',
              '仅优化D却会允许Phi变差，故较低D不一定转化为较短真实通信时间。',
              '端口载荷服务包含数据包线速发送时间；非载荷时间另分为控制服务、空队列空闲及其它状态。',
              '空队列说明该端口当时没有等待报文，不等于没有上游需求，也不证明所有空闲均能消除。',
              'mechanism.json保留完整实际尾部前驱链及事件分类；它们是观察结果，不是独立因果分摊。', '',
              '![目标与实际时间](mechanism.png)']
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')
    render(records, args.output)


def render(records, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1,2,figsize=(11,3.8))
    ax=axes[0]
    for offset, field, label, scale in [(-.25,'phi_us','Resource proxy',1),
                                       (0,'dependency_us','Isolated dependency estimate',1),
                                       (.25,'delivery_ns','Actual ns-3 delivery',1000)]:
        ax.bar([i+offset for i in range(3)], [r[field]/scale for r in records], .25, label=label)
    ax.set_xticks(range(3),[r['name'] for r in records],fontsize=8)
    ax.set_ylabel('Time (microseconds)');ax.set_axisbelow(True);ax.grid(axis='y',alpha=.2)
    ax.set_ylim(0,max(max(r['phi_us'],r['dependency_us'],r['delivery_ns']/1000) for r in records)*1.35)
    ax.legend(fontsize=7)
    ax=axes[1];bottom=[0.]*len(records)
    for key,label,color in [('first_payload_ns','Before first payload','#aaaaaa'),
                            ('payload_service_ns','Payload wire service','#377eb8'),
                            ('internal_nonpayload_ns','Internal non-payload intervals','#e66101'),
                            ('tail_after_port_ns','After last port transmission','#4daf4a')]:
        values=[r['completion_accounting'][key]/1000 for r in records]
        ax.bar(range(3),values,bottom=bottom,label=label,color=color)
        bottom=[a+b for a,b in zip(bottom,values)]
    ax.set_xticks(range(3),['Original joint','Dependency only','Refinement'],fontsize=8)
    ax.set_ylabel('Actual time accounting (microseconds)');ax.legend(fontsize=7)
    ax.set_ylim(0,max(r['delivery_ns']/1000 for r in records)*1.45)
    ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    axes[0].set_xticks(range(3),['Original joint','Dependency only','Refinement'],fontsize=8)
    fig.tight_layout();fig.savefig(output/'mechanism.png',dpi=180);plt.close(fig)


if __name__ == '__main__':
    main()
