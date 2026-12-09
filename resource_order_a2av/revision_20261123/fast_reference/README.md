# FAST 最近邻基线：当前接入状态

## 2026-11-25完成更新

共同执行器对照现已40/40成功：树拓扑128GPU、五份既定Zipf需求、机间1/4槽，
机内2槽；FAST、Resource-Order、Spreadout和大流优先使用同一网络库和分离槽池。
FAST包含真实balance/intrinsic/inter/dispatch传输及原机间/双缓冲依赖。
原Resource-Order相对FAST的配对几何平均时间缩短分别为10.99%和10.35%，均5胜0负；
4槽下大流优先仍更强，不能将该结果称为对所有方法稳定占优。

结果与校验：`results/revision-development-summary-20261125/`。
修复前33项成功结果在新库下完全相同；原7个失败条件现已成功。
原库及旧实验未覆盖。下面是接入过程的历史记录，不再代表尚未运行。

## 历史接入记录

目前完成的是**原始主机规划代码的完整计划导出与守恒验证**，不是已经完成的性能基线。
尚未运行 FAST 的新 ns-3 对比，不应将本目录的成功测试解释为 FAST 的性能数据。

## 已完成

直接编译仓库中以下 NVIDIA FAST 主机实现，未改其函数体：

- `FAST/nvidia/src/fast_alltoall/alltoall_matrix.cc`
- `FAST/nvidia/src/fast_alltoall/alltoall_algorithm.cc`
- `FAST/nvidia/src/fast_alltoall/alltoall_local_scheduler.cc`

调用链为：`init_local_scheduler` → 服务器级矩阵 → 原补齐 → 原 `decompose_fastall2all`
→ 原频率排序 → `balance_one_server` → `restore_one_server`。
输出包含 balance、intrinsic、inter、dispatch 四类真实传输；补齐不产生真实流量。
这里只允许 `native`，没有拓扑加权、WAN 修补或自定义匹配混入参考方法。

原头文件的固定容量最多 10 台服务器。`host_compat.h` 仅在隔离构建中将六个相互关联的
存储容量宏扩至 16 台，GPU 上限仍为每台 8 卡。
没有更改原补齐、匹配、频率或整数类型；超过原 uint32 频率和范围的输入明确拒绝。
原源码、原适配器和原已编译仿真器均保持不变。

## 为什么不只检查总字节

`audited_export.cc::audited_restore` 在调用原函数后读取原始 `channel` 记录：
它同时带有源服务器、原始源 GPU、最终目的 GPU 和真实片段字节数。
累计这些记录，逐个核对**原始 GPU 对**的跨机需求是否完整重构。
还核对每个通道不超过真实配额、通道和 dispatch 的字节一致。

`export.py::export` 再从导出的物理流独立检查：

1. 每个源/目的服务器对的跨机字节守恒；
2. 经过 dispatch 后，每块目的 GPU 收到的总量符合输入；
3. intrinsic 逐 GPU 对等于原机内需求；
4. local 阶段不跨服务器，inter 阶段确实跨服务器；
5. 每个原生 stage 使用合法完整服务器匹配和正配额。

balance 和 dispatch 是额外机内搬运，不能要求四类物理流字节之和等于原逻辑输入。
跨机字节应等于原跨机需求，而数据最终归属须由上述来源追踪证明。

## 测试证据

命令：`python3 -m unittest discover -s tests -p test_fast_reference_export.py -v`

- 2 台×2 卡、3 台×4 卡、10 台×8 卡：新导出器与旧导出器的 F/P 输出逐字节相同。
- 16 台×8 卡：四类阶段均存在，原始 GPU 对重构和各项守恒通过。
- 1 台×4 卡：只有真实 intrinsic，无虚构机间阶段。
- 超出原频率和类型范围的输入被拒绝，不静默改为另一种算法。

这些使用的是确定性的单元测试矩阵，不是论文正式需求或性能实验。
构建产物位于 `.tools/fast-reference-<hash>/`，记录源文件、编译器、编译命令和二进制散列。

## 接到当前论文实验还差什么

不能直接复用旧 FAST 性能路径的原因已由代码确认：

- 旧 `simai_a2a/execution.py::modeled_scaleup_schedule` 把 balance、intrinsic、dispatch
  转为每服务器 alpha/beta 集合通信计时器，注释明确为 `no local packets`；
- 当前 Resource-Order 的 `resource_order/simai.py` 将同服务器 GPU 通信也作为真实 ns-3 包流；
- 原 FAST CUDA 启动代码 `launch_flash_alltoallv` 使用独立机内、机间与信用流，
  balance 后机间传输可与 intrinsic/dispatch 流水重叠，接收缓冲区复用还依赖前面的 dispatch；
- 现有多槽包装器仅适用于 barrier-free Resource-Order，并明确拒绝旧 FAST local timing 模式。

因此不能仅把导出的 inter 流放进当前队列，再删掉 balance/dispatch，或者把三个本地阶段设为零。
也不能把旧计时器总时间与当前全包流算子的总时间直接放在同一张端到端比较表里。

后续需要共同的机内计价和经核对的流水依赖：保留 FAST 的真实机内搬运和缓冲复用依赖，
并明确端点槽位约束如何作用于机内与机间流。完成这一层和小规模逐事件测试后，
才能申请正式 FAST 对照实验配置。主机规划导出已经可用，但**执行语义尚未对齐**。

这一发现支持优先尝试 FAST 作为最近邻研究基线，而不是因为尚未接好就宣称它无法比较。

阶段/双缓冲依赖现已独立整理为 `dependencies.py`，7 项单元测试通过，
源码对应关系和未解决的传输模型选择见 `EXECUTION_CONTRACT_ZH.md`。
`PacketDagRuntime.h`、`GraphRuntimeAdapter.h` 和 `packet_adapter.py` 已提供共同事件执行器，
普通 FIFO 方法通过 `ordering_graph.py` 使用同一规则。隔离后端已编译，5 项回调级测试通过，
包括与旧统一槽池事件递推的一致性验证。还没有包级接通结果或 FAST 性能数据。

待确认的接通检查：`python3 -u revision_20261123/run_fast_transport_check.py`。
8 GPU 小配置，共 8 次回放；不纳入论文主实验，不自动重试，不覆盖任何现有结果。
