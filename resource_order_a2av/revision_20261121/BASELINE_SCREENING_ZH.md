# 相近研究方法初筛

2026-11-21。当前为文献/输入接口核查，尚未实现或运行任何新研究基线，不依据未测性能作取舍。

## 筛选原则

基线按研究问题、可用输入、路径/拆分约束及执行语义选，不以是否弱于 Resource-Order 筛选。需要逐项说明能否表示相同的不等长需求、能否固定原路径、是否转发/拆分/聚合、输出能否在共同执行器中保持原方法的关键约束。若只能提取排序策略，应明确比较的是策略，不冒称整个系统。

## 现代综合器

| 方法 | 已核查证据 | 下一步判断点 |
|---|---|---|
| TACCL | [官方代码](https://github.com/microsoft/taccl)使用 Gurobi；[collectives.py](https://github.com/microsoft/taccl/blob/main/taccl/collectives.py) 的 Alltoall 构造给每个通信对 chunk，Chunk 记录未直接包含逐消息 byte 长度。 | 追踪链路时长与 chunk 的映射，确认能否表示原不等长矩阵而不改变算法；还需固定路由和共同执行依赖。不能仅因它也离线或用求解器而排除。 |
| TE-CCL | [官方代码](https://github.com/microsoft/TE-CCL)采用流守恒/容量约束及时间 epoch；[base_formulation.py](https://github.com/microsoft/TE-CCL/blob/main/teccl/solvers/base_formulation.py) 的默认 Alltoall generator 按统一 chunk 数创建需求。 | 有公开实现，但原样入口不是任意 byte 矩阵的消息排序器。需核查需求自定义、流分配及路径限制，不把 LP 的模型时间和我们的 ns-3 时间直接相除。 |
| HeteCCL | [官方论文](https://www.usenix.org/system/files/nsdi26-hei.pdf)按异构链路容量组织 chunk 并使用 SMT/CEGIS。 | 在本轮打开的官方页面和定向检索中尚未确认其实现仓库；这不等于已证明“未开源”。仍是需正面解释差别的近邻，不能仅因暂未找到代码而声称无法比较。 |

## 更接近不等长消息排序的经典工作

**CC-MPI，PPoPP 2003**：[作者论文](https://www.cs.fsu.edu/~xyuan/paper/03ppopp.pdf)，§4.2、Fig.4。

它直接处理 MPI_Alltoallv 的不等长消息。给出两种算法：大消息优先填充合法阶段的 greedy；以及先用包含最大未调度消息的循环配对组，再用未调度消息填空的 all-to-all-based 策略。这比仅写一个“最长优先”名称更有明确研究出处。

但有两个不能忽略的区别：原文主要假定竞争发生在端点链路，且阶段间有 barrier；还有将全部小消息装进一阶段的可选阈值。若迁移到我们的一发一收异步执行器，应记录移除了全局 barrier、保留了消息分组/端点顺序，以及小消息阈值采用何值。只提取排序规则的结果不等于完整 CC-MPI 库性能。

这两种策略值得优先核查可复现性，但**尚未确定足以单独回应现代综合器比较缺口**。尤其不能给基线加 barrier 而给我们移除 barrier，再把收益全归给排序。

**Faraj–Yuan，IPDPS 2005**：[作者论文](https://www.cs.fsu.edu/~xyuan/paper/05ipdps.pdf)。它在树形交换网络上构造路径无争用阶段，理论模型使用等大小消息和等链路带宽。与共享资源问题很相关，但其最优性结论不能直接搬到本项目的不等长、异构带宽场景。作为进一步的拓扑感知排序候选保留，不为了得到较差结果而强行移植。

## 目前建议

先完成获批的 Leaf–Spine 单输入补测。基线方面并行推进“现代综合器可比性表”和 CC-MPI 排序策略的精确映射说明；没有实际运行证据前，不给出新基线排名，也不把已有 isolated-group 目标对照改名为任何发表算法。
