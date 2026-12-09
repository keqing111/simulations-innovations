# 最近可行研究基线：实现方案（尚未执行）

## 选择与定位

先补 CC-MPI 的两种不等长消息调度规则，来源为 [Karwande、Yuan、Lowenthal，PPoPP 2003，§4.2、Fig.3–4](https://www.cs.fsu.edu/~xyuan/paper/03ppopp.pdf)。它们接受已知源、目的和消息大小，适合与本项目共同输入比较。该选择基于接口接近和规则可核查，不基于预期输赢。

它们是经典研究方法，不是现代拓扑综合器替身。TACCL、TE-CCL、HeteCCL 的可比性说明仍需保留；补此基线不能单独宣称已解决所有现代系统比较问题。

## 原方法与共同执行器的边界

- 采用论文的消息分组/排序逻辑，每条真实消息仍只安排一次，不改路由、不填充字节、不转发。
- 统一由现有 SimAI 信用/data/ACK 执行器推进，均无全局 barrier。原 CC-MPI 库的阶段 barrier 不直接搬入比较，否则不公平地混入同步模型差异。
- 小消息合并阈值固定为 **0 字节**，关闭将全部小消息放入同一阶段的可选机制。该选项会放宽一发一收，不符合本轮共同执行模型；原论文算例也明确使用零阈值。
- 名称采用“CC-MPI greedy ordering”和“CC-MPI all-to-all-based ordering”。比较的是公开调度规则在共同执行器上的结果，不声称复现 TCP/MPI 库的全部性能。
- 消息等大小时用 `(-bytes,id)` 稳定排序。这是我们补明的确定性平局规则，不能写成原文已经指定。ID 沿用冻结输入，不根据结果调整编号。
- 第一版按原 GPU 编号构造循环配对，不偷偷挑一种重编号使对照变差或变好。

## 方法一：大消息优先匹配分组

```text
pending = messages sorted by (-bytes,id)
groups = []
while pending is not empty:
    group = []; used_send = {}; used_recv = {}
    for message in pending, in fixed sorted order:
        if source not in used_send and destination not in used_recv:
            add message to group
            mark source and destination used
    remove selected messages from pending
    append group to groups
return Plan.from_order(messages, concatenate(groups))
```

与已有 Longest first 不同：旧方法直接对全体消息排序后生成端点队列，新的规则先抽取端点不冲突的消息组，再推进下一组。不能把旧结果直接改名。

## 方法二：循环匹配骨架加按大小填空

```text
assign each (s,d) to cyclic group c=(d-s) mod N, c in 1…N−1
pending = messages sorted by (-bytes,id)
groups = []
while pending is not empty:
    anchor = first message in pending
    c = original cyclic group of anchor
    group = every pending message in cyclic group c
    mark senders and receivers used by group
    for message in pending, in fixed sorted order:
        if not already selected and its sender and receiver are unused:
            add message to group and mark its endpoints
    remove group from pending; append group to groups
return Plan.from_order(messages, concatenate(groups))
```

对于本次全部通信对均非零的稠密矩阵，每个循环组本身完整，因此“填空”不会增加边，主要改变各循环组的先后顺序。对稀疏输入，填空才发挥额外作用。这个特性必须如实解释，不能声称它与 Resource-Order 具有相同的重新配对搜索空间。

## 代码接口与验证

拟独立新增 `resource_order/ccmpi_control.py`，不改 `cover.py`、`refinement.py` 或仿真执行器：

```python
def ccmpi_groups(messages, n, policy):
    # policy: 'greedy' 或 'alltoall'
    # 返回有序消息 ID 组；不执行仿真。
    ...

def ccmpi_plan(messages, n, policy):
    # 复用 Plan.from_order；返回现有 Plan 类型。
    ...
```

先做以下正确性验证，再申请执行新基线实验：

1. 原论文六端点例子：greedy 三组、all-to-all-based 两组，逐组通信对符合论文。
2. 所有真实消息覆盖恰好一次、字节不变、每组一发一收；混合大小、稀疏输入均检查。
3. 稠密输入下第二种方法保留 N−1 个完整循环组；确认没有重复或丢失偏移。
4. 端点队列经现有 `EndpointGate` 可以完整推进，无死锁；schedule ABI 的 barrier flags 仍为零。
5. 小例子中与现有 Longest first 的端点队列不同，证明不是重复命名。

朴素复杂度：排序 O(M log M)，构组扫描 O(KM)，M 为真实消息数、K 为产出的组数。第一种策略 K 不保证等于 N−1；第二种每轮清空一个原循环组，K≤N−1。不把分组数当作实际全局同步次数。

## 拟议实验范围

第一步只在原树拓扑 seed83 和已完成的 Leaf–Spine seed83 上各跑两种新规则：四次新 ns-3 回放；Resource-Order 结果复用且须核对需求、路由、配置和后端指纹。其后是否补全原主实验五份输入，另由作者确认。当前尚未实现这两个基线，尚无其性能结果，也未启动新的仿真。
