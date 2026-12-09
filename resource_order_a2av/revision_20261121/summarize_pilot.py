"""Audit saved pilot outputs and produce a report; does not run simulations."""
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from resource_order.model import Message, Plan
from resource_order.simai import encode, validate_events, validate_fct
from resource_order.pairwise_control import normalized_config
from resource_order.benchmark import network_for

PILOT = ROOT/'results/revision-leaf-spine83-20261121'
DEST = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


def main():
    manifest = read(PILOT/'manifest.json')
    assert manifest['status'] == 'completed'
    old = read(ROOT/'results/tree-heldout83-4m-leximax-01/final/plan.json')['messages']
    old_backend = read(ROOT/'results/tree-heldout83-4m-leximax-01/final/result.json')['backend_sha256']
    base_rows = list(csv.DictReader((PILOT/'base/summary.csv').open()))
    runs = [(r['method'], Path(r['path'])) for r in base_rows]
    runs += [(m, PILOT/m) for m in ['pairwise-xor','pairwise-xor-server']]
    runs += [('initial-replay',PILOT/'refine/initial'),('leximax',PILOT/'refine/final')]
    paired_inputs = None
    network = network_for('leaf-spine','128','heterogeneous')
    results = []
    for method, path in runs:
        data = read(path/'plan.json'); result = read(path/'result.json')
        assert result['status'] == 'success' and result['returncode'] == 0
        assert data['messages'] == old, (method, 'demand changed')
        plan = Plan.from_order(tuple(Message(**m) for m in data['messages']), data['order'])
        schedule, commands, mapping = encode(plan,128)
        assert schedule == (path/'schedule.csv').read_text()
        assert commands == (path/'commands.csv').read_text()
        assert commands.splitlines()[0].split(',')[-2:] == ['0','0']
        with (path/'commands.csv.events.csv').open() as stream:
            metrics = validate_events(plan,mapping,csv.DictReader(stream))
        assert all(result[k] == v for k,v in metrics.items())
        with (path/'fct.txt').open() as stream:
            validate_fct(plan,mapping,stream)
        inputs = ((path/'topology.txt').read_bytes(), (path/'routes.csv').read_bytes(),
                  normalized_config(path/'ns3.conf'), result['backend_sha256'], result['send_latency_ns'])
        if paired_inputs is None: paired_inputs = inputs
        assert inputs == paired_inputs, (method, 'execution inputs differ')
        assert result['backend_sha256'] == old_backend
        expected = {tuple(map(int,line.split(','))) for line in (path/'routes.csv').read_text().splitlines()}
        applied = {tuple(map(int,line.split(','))) for line in (path/'routes.csv.applied.csv').read_text().splitlines()}
        assert applied <= expected
        for flow in plan.messages:
            for src,dst in ((flow.src,flow.dst),(flow.dst,flow.src)):
                assert all((u,dst,v) in applied for u,v in network.path(src,dst))
        results.append(dict(method=method,path=str(path.relative_to(ROOT)),**metrics))
    by_method = {r['method']:r for r in results}
    assert by_method['initial-replay']['delivery_ns'] == by_method['cover-joint']['delivery_ns']
    assert by_method['initial-replay']['ack_drain_ns'] == by_method['cover-joint']['ack_drain_ns']
    final = by_method['leximax']['delivery_ns']
    names = [('spreadout','Cyclic'),('spreadout-server','Interleaved cyclic'),
             ('pairwise-xor','XOR'),('pairwise-xor-server','Interleaved XOR'),
             ('small-first','Shortest first'),('large-first','Longest first'),
             ('no-resource','Isolated-time greedy'),('cover-joint','Scalar joint'),
             ('leximax','Resource-Order')]
    table=[]
    for method,label in names:
        row=by_method[method]
        table.append(dict(method=method,label=label,delivery_ns=row['delivery_ns'],
                          delivery_ms=row['delivery_ns']/1e6,
                          resource_order_reduction_pct=100*(1-final/row['delivery_ns'])))
    with (DEST/'PILOT_RESULTS.csv').open('w') as out:
        writer=csv.DictWriter(out,fieldnames=list(table[0]));writer.writeheader();writer.writerows(table)
    phases=[]
    for phase,checkpoint,usage,timing in [
        ('第一阶段',PILOT/'base/leaf-spine-zipf-s83-4096k-cover-joint.planning.json',PILOT/'base-process-usage.json','planning_s'),
        ('第二阶段',PILOT/'refine/planning.json',PILOT/'refine-process-usage.json','refinement_s')]:
        state=read(checkpoint);h=state['history'];rss=read(usage)
        assert h[-1]['move'] is None
        accepted=sum(r['move'] is not None for r in h)
        assert len(h)==accepted+1
        phases.append(dict(phase=phase,planning_s=state[timing],accepted=accepted,scans=len(h),
                           peak_rss_mib=rss['peak_rss_kib']/1024,
                           first_phi_us=h[0]['proxy_us'],last_phi_us=h[-1]['proxy_us'],
                           first_d_us=h[0]['dependency_bound_us'],last_d_us=h[-1]['dependency_bound_us']))
    receipt=dict(status='ANALYZED',runs_audited=len(runs),unique_methods=9,demand_instances=1,
                 seed=83,checks=['exact original messages','schedule/command consistency','event causality and slot dependencies',
                 'FCT bytes and endpoints','same routes/config/backend','applied routes','scalar replay exact'],
                 phases=phases,results=table,
                 source_sha256={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                    for _,folder in runs for p in [folder/'plan.json',folder/'result.json']})
    (DEST/'PILOT_AUDIT.json').write_text(json.dumps(receipt,indent=2)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(6.4,3.3))
    for i,row in enumerate(table):
        ax.barh(i,row['delivery_ms'],color='#287d72' if row['method']=='leximax' else '#8899a6')
        ax.text(row['delivery_ms']+.04,i,f"{row['delivery_ms']:.2f}",va='center',fontsize=9)
    ax.set(yticks=range(len(table)),yticklabels=[r['label'] for r in table],
           xlabel='All-to-Allv completion time (ms)',xlim=(0,4.55))
    ax.invert_yaxis();ax.grid(axis='x',alpha=.15);ax.set_axisbelow(True)
    ax.spines[['top','right']].set_visible(False)
    fig.tight_layout()
    fig.savefig(DEST/'leaf-spine83.png',dpi=180)
    fig.savefig(DEST/'leaf-spine83.pdf')
    plt.close(fig)
    report='''# Leaf–Spine 单输入补测试运行

## Material Passport

- Origin Skill: experiment-agent
- Origin Mode: validate
- Verification Status: ANALYZED（审计保存的结果；仅 scalar 初始计划有执行器内额外重复回放）
- 实验状态：completed；1 份需求、9 种方法、10 次成功 ns-3 回放。
- 范围：只执行获批 seed=83，没有扩展种子、改变算法或按结果挑选 checkpoint。

## 配置与结果

128 GPU、4 机架×4 服务器×8 GPU；每 GPU 4 MiB，Zipf 1.2。
机架到两台 Spine 的每条链路按机架分别为 400/200/400/200 Gbps。
路径固定；每端点一发送/一接收槽，信用/data/ACK 依赖，无全局 barrier。
其余链路及控制参数见 [冻结配置](EXPERIMENT_PLAN.md)。

![全部九种方法的完成时间；单输入，无跨输入误差条](leaf-spine83.png)

| 方法 | 完成时间（ms） | Resource-Order 相对该方法的时间减少 |
|---|---:|---:|
'''
    report+='\n'.join(f"| {r['label']} | {r['delivery_ms']:.2f} | {'—' if r['method']=='leximax' else format(r['resource_order_reduction_pct'],'.2f')+'%'} |" for r in table)
    report+='''

这里最快简单对照是 Isolated-time greedy，而不是 Cyclic。Resource-Order 在该输入上比所有已有简单对照快，但相对最强者的增量较小。没有多个输入，不能据此判断稳定性或计算跨输入标准差/置信区间。

## 规划成本和代理变化

| 阶段 | 规划 wall time（s） | 接受交换数 | 扫描数（含最后停止扫描） | 进程峰值 RSS（MiB） |
|---|---:|---:|---:|---:|
'''
    report+='\n'.join(f"| {p['phase']} | {p['planning_s']:.2f} | {p['accepted']} | {p['scans']} | {p['peak_rss_mib']:.2f} |" for p in phases)
    report+='\n\n'
    report+=f"两阶段规划合计 {sum(p['planning_s'] for p in phases):.2f} s，接受交换共 {sum(p['accepted'] for p in phases)} 次。规划计时包括 checkpoint 写出，不包括 ns-3 回放。\n\n"
    report+='RSS 是各自新启动 Python 驱动进程的高水位，包含 import、规划及回放准备/读写，不包含 ns-3 子进程内存；不是纯优化器对象分配量。第一阶段驱动还生成简单基线，其 RSS 不能完全归因于第一阶段核心函数。\n\n'
    report+='当前环境：Intel Core i5-12600KF、WSL2/Linux 6.6.87.2、Python 3.10.12；完整 affinity 和环境保存在运行 manifest。不能用该记录追认旧主实验的机器负载情况。\n\n'
    p=phases[-1]
    report+=f"第二阶段使 Phi 从 {p['first_phi_us']:.2f} 降至 {p['last_phi_us']:.2f} μs（减少 {100*(1-p['last_phi_us']/p['first_phi_us']):.2f}%），D 从 {p['first_d_us']:.2f} 降至 {p['last_d_us']:.2f} μs（减少 {100*(1-p['last_d_us']/p['first_d_us']):.2f}%）；实际时间减少 {100*(1-final/by_method['cover-joint']['delivery_ns']):.2f}%。代理变化支持存在优化，但不能把 D 的降幅等同于真实网络收益。\n"
    report+='''

## 正确性与范围检查

- 十次回放全部传输 16,256 条消息、536,870,912 字节，与原树拓扑 seed=83 输入逐项一致。
- 重新读取全部事件，核对信用、数据、ACK 次序和端点槽依赖；重新读取 FCT，核对每条消息的源、目的和字节数。
- 全部方法的 topology、routes、传输配置、后端指纹一致；应用的路由与输入一致。
- 第二阶段初始计划回放与 scalar 原结果的 delivery、ACK drain 精确一致。
- 算法/执行器未修改；旧输入和新结果不合并成一组独立重复样本。
- 启动前封装脚本曾将后端指纹字典误作单个哈希字符串比较；在任何仿真启动前修正为逐文件核对。没有丢弃任何已运行的负结果，也没有因此重跑一个仿真条件。

## 描述性检查

11/11 项统计解释风险已逐项考虑：Simpson 聚合反转（不聚合拓扑）；生态谬误（不外推真实集群）；Berkson 选择偏差（仅预选 seed83，覆盖有限）；碰撞变量偏差（无回归调整）；基础率忽略（非分类实验，不适用）；均值回归（未按结果选极值输入）；幸存者偏差（九种方法均报告，无失败删除）；多处搜寻（没有扩展参数后挑最优）；分析分叉（配置先确定，参数冻结）；相关与因果混淆（排序干预限于共同仿真模型，不推断真实训练收益）；逆向因果（计划先生成再执行，未用仿真反馈选计划）。

这里不做显著性检验，也不声称一份需求证明跨拓扑稳健性。现代研究基线仍待核查/实现。

## 本轮文件

- 原始结果：`results/revision-leaf-spine83-20261121/`
- 全部数值：[PILOT_RESULTS.csv](PILOT_RESULTS.csv)
- 审计记录：[PILOT_AUDIT.json](PILOT_AUDIT.json)
- 图：[PNG](leaf-spine83.png) / [PDF](leaf-spine83.pdf)
- 本报告不覆盖论文正文，也未生成新的投稿版 PDF。
'''
    (DEST/'PILOT_REPORT_ZH.md').write_text(report)
    print(json.dumps(dict(runs_audited=len(runs),results=table,phases=phases),indent=2))


if __name__=='__main__':
    main()
