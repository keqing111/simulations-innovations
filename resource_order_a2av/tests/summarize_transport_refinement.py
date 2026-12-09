"""Compare new frozen-plan sensitivity against compatible existing controls."""
import csv
import json
from pathlib import Path

from summarize_refinement import fingerprint


def main():
    output=Path('results/refinement-transport128-01')
    records=[];lines=['# 新方案：冻结计划传输敏感性', '',
        '开发输入：128GPU多级树、种子31、Zipf1.2、4MiB/卡。不重新规划。',
        '每个配置只修改一个条件；旧对照直接复用transport-profile128-01，不增加独立样本计数。',
        '逐配置核对需求、拓扑、路由、配置、后端指纹一致。时间为实际交付μs。', '',
        '| 配置 | 交错循环 | 独占时间贪心 | 旧联合 | 新方案 | 相对旧联合时间减少 |',
        '|---|---:|---:|---:|---:|---:|']
    for profile in ('original','timer300','local400'):
        reference=None;times=[]
        for index,label in enumerate(('交错循环','独占时间贪心','旧联合','新方案')):
            path=(Path('results/transport-profile128-01')/f'source-{index}-{profile}' if index<3
                  else output/f'source-0-{profile}')
            result=json.loads((path/'result.json').read_text())
            if result['status']!='success':raise ValueError('incomplete profile: '+str(path))
            expected={'rp_timer_us':300 if profile=='timer300' else None,
                      'gpu_link_gbps':400 if profile=='local400' else None}
            if result['transport_override']!=expected:raise ValueError('unexpected profile parameters')
            current=fingerprint(path,result)
            if reference is not None and current!=reference:raise ValueError('inputs/backend differ: '+str(path))
            reference=current;times.append(result['delivery_ns']/1000)
            records.append(dict(profile=profile,method=label,delivery_us=times[-1],path=str(path)))
        lines.append('| '+' | '.join([profile]+[f'{t:.3f}' for t in times]+[f'{(1-times[-1]/times[-2])*100:.3f}%'])+' |')
    lines += ['', '- original：原配置；新计划必须精确重现3167.183μs。',
              '- timer300：仅将DCQCN恢复定时器900μs改为300μs。',
              '- local400：GPU本地链路改为400G；同时改变本地搬运容量与源QP起始线速，不是独立QP速率实验。',
              '', '三配置下均保留相对旧联合及这两个基线的优势；本检查不含另外三种基线，不能扩写为该配置下胜过全部对照。',
              '只支持该开发输入的冻结计划稳健性，不与五个新需求种子合并，也不是针对新配置重新优化的结果。']
    (output/'REPORT.md').write_text('\n'.join(lines)+'\n')
    with (output/'comparison.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    print('\n'.join(lines))


if __name__=='__main__':main()
