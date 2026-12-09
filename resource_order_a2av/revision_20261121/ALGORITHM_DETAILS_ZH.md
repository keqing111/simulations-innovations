# Algorithm 1 的实现补充（供返修合并）

只补全说明，不修改冻结算法、停止条件或历史结果。主稿暂不覆盖。

## 量和参数

- C 为有序的 K=N−1 个完整匹配，P[k][s] 是源 s 在第 k 个匹配的目的端。
- 初始 C 为固定服务器交错编号上的循环配对，具体编号来自 `scheduler.interleaved_ranks(network, across_racks=False)`；随后由 `cover.initial_cover` 生成。
- Phi(C)：各逻辑组的最大有向资源串行化工作之和。它是规划代理，不是实际异步 makespan。
- D(C)：固定整消息路径的独占串行化时间加信用/data/ACK 传播依赖递推的最后数据完成时间；不在其中模拟共享排队。
- J(C)=max(Phi(C),D(C))。
- 第一阶段容差 epsilon=1e−9 μs。不是 1 ps，也不是可以降低几个百分点的容差。
- 第二阶段量化格点 delta=1e−6 μs=1 ps。两个时间分别除以 delta 后用 Python `round`（最邻近，精确半整数取偶数）转为整数，按降序组成二元组 Q。
- 缓存开启；第二阶段 `critical_pruning=False`。没有预设接受交换次数上限，不用 ns-3 结果选候选。

## Scan：枚举哪些候选，以什么顺序扫描

```text
Scan(C):
    moves = []
    for a = 0, …, K−2:
        for b = a+1, …, K−1:
            inverse[P[a][s]] = s for each source s
            remaining = {0, …, N−1}
            while remaining is not empty:
                s = smallest element in remaining
                cycle = []
                while s belongs to remaining:
                    remove s from remaining; append s to cycle
                    s = inverse[P[b][s]]
                if length(cycle) == 1: continue
                C' = swap P[a][s] and P[b][s] for all s in cycle
                gain = old costs of groups a,b − new costs of groups a,b
                append (a,b,cycle,gain) to moves
    sort moves by (-round(gain,9), a, b, cycle), ascending
    return moves
```

cycle 是遍历得到的有序源编号元组，不重新排序它的成员。所有非平凡交替环均参与候选，包括资源代理 gain≤0 的环；不是只保留 Phi 改善的候选，也不是只允许小环。完整环交换保持每组匹配合法、每个通信对覆盖一次。

缓存只重新构造涉及上次改变的两个组的组对，其他组对复用；每次合并后仍按上述排序。缓存不删减数学候选空间。源代码：`cover.py::alternating_cycles`、`proposals`、`exchange`。

## 第一阶段：严格降低较大代理

```text
repeat:
    moves = Scan(C)
    Phi = evaluate_resource(C)
    D = evaluate_dependencies(C)
    best_score = max(Phi,D); best = NONE
    for m in moves:
        phi_candidate = Phi − m.gain
        if phi_candidate >= best_score − epsilon: continue
        d_candidate = dependency recurrence after exchange m
                      (stop early if value >= best_score − epsilon)
        value = max(phi_candidate, d_candidate)
        if value < best_score − epsilon:
            best_score = value; best = m
    record current state and best
    if best is NONE: stop phase one
    C = exchange(C,best)
```

比较的是候选与**扫描中当前最优值**，每次替换都要求改善超过 epsilon。并非先对所有候选取绝对最小，再只与原状态作一次容差判断；这一细节影响小于容差的平局处理。未达到严格改善的候选不替换，因此扫描顺序决定容差内的保留项。

每次提交后重新计算当前目标；实现要求其比前一轮记录小至少相应严格容差，否则报错。源代码：`cover.py::minimize_joint`。

## 第二阶段：较大代理优先，较小代理破平局

Q(C) 是 `(round(Phi/delta), round(D/delta))` 降序排序后的整数元组。先比较第一项，第一项相同才比较第二项；相同二元组不接受。量化意义下的主项不增，不代表原始浮点主项在亚皮秒范围完全不增。

下列逐项描述同时列出实现中的数值剪枝，以避免将“完整扫描”误写成每个候选都完整重算：

```text
repeat:
    moves = Scan(C)
    Phi = evaluate_resource(C); D = evaluate_dependencies(C)
    best_key = Q(Phi,D); best = NONE
    for m in moves:
        predicted_phi = Phi − m.gain
        cutoff = (best_key[0]+1)*delta
        if predicted_phi > cutoff: continue
        d = dependency recurrence after exchange m, with cutoff
        if d >= cutoff: continue
        if Q(max(0,predicted_phi),d) >= best_key:
            z = predicted_phi/delta
            near = min(abs(z−round(z)−0.5), abs(z−round(z)+0.5))
            if near > 1e−4: continue
        C' = exchange(C,m)
        exact_phi = full resource recomputation on C'
        key = Q(exact_phi,d)
        if key < best_key:
            best_key = key; best = m; best_cover = C'
    record current state and best
    if best is NONE: stop phase two
    C = best_cover
```

`near` 的 1e−4 是无量纲量化边界检查，不是 1e−4 μs 的接受容差。只有经过全量资源复算的严格更小二元组才接受。相同 key 保留扫描中先遇到者。依赖的 native kernel/prefix reuse 是加速相同递推，不是另一个评分模型。源代码：`refinement.py::score_key`、`minimize_leximax`。

## 计数与历史规划时间

一次迭代定义为对当前状态扫描一次候选邻域。一次接受交换不是一个通信轮次。每阶段的 history 包含结束前 `move=None` 的最后扫描，因此扫描数=接受交换数+1。

| 需求种子 | 第一阶段接受交换数 | 第二阶段接受交换数 | 第一阶段规划（s） | 第二阶段规划（s） |
|---|---:|---:|---:|---:|
| 83 | 207 | 2296 | 86.80 | 1486.20 |
| 97 | 271 | 1568 | 109.30 | 896.71 |
| 109 | 250 | 1338 | 100.77 | 854.24 |
| 131 | 210 | 1628 | 93.97 | 984.23 |
| 149 | 150 | 2185 | 64.25 | 1458.45 |

来源：各 `tree-heldout*-4m-base-01` 的 `cover-planning.json` 与 `tree-heldout*-4m-leximax-01/planning.json`。wall time 包括该阶段 checkpoint 写出；不能称为单纯 CPU 内核计时。历史记录没有对应峰值 RSS，不能补造。新拓扑试运行另测当前进程峰值，不能与历史主实验拼接成同环境规模性能结论。

离线算法不要求规划耗时低于一次通信耗时；报告规划成本用于说明搜索规模和复现实验资源。按用户要求不设投稿补充材料：正文用一小表交代扫描/接受次数、时间与实测内存，环境及口径用短句说明，无需再将离线规划表述为“首次调用加速失败”。具体成本分解见 `../revision_20261123/PLANNER_COMPLEXITY_ZH.md`。
