# 返修拓扑试运行（2026-11-21）

## Material Passport

- 类型：代码仿真；当前状态：配置获作者批准，执行状态以 results/revision-leaf-spine83-20261121/manifest.json 为准。
- 目的：检查冻结的最终 Resource-Order 在另一种固定路由拓扑上是否仍能改善通信时间；不调算法参数。
- 作者批准范围：先只做种子 83，不执行 97/109，不因试运行结果自动扩跑。
- 工作目录：`/home/julius/fast/resource_order_a2av`。
- 命令：`timeout --signal=TERM --kill-after=10s 10830s python3 -u revision_20261121/run_pilot.py`。
- 运行入口封装现有 `resource_order.benchmark`、`resource_order.refinement` 和 `pairwise_control.pairwise_xor`；不改算法/后端。

## 配置

128 GPU，4 机架，每机架 4 台服务器，每服务器 8 GPU。每机架接两台 Spine；两个方向独立全双工。

| 链路 | 带宽 | 单向单跳传播 |
|---|---:|---:|
| GPU—机内交换节点 | 约 3.48 Tbps | 0.1 μs |
| 服务器—ToR | 400 Gbps | 0.7 μs |
| ToR 0 / 1 / 2 / 3—每台 Spine | 400 / 200 / 400 / 200 Gbps | 0.7 μs |

与原树拓扑具有相同 GPU/服务器配置及每机架总上联容量（800/400/800/400 Gbps）。Leaf–Spine 不含原树的聚合—核心链路，因此不是仅重命名节点，路径共享关系确实改变。并不声称所有最小割容量或传播距离与原树完全相同。

使用现有确定性最短跳路径选择：等价下一跳按目标服务器编号选择。不是动态 ECMP 或流量感知选路。所有方法共用路径、物理带宽及 DCQCN/PFC 配置。保持一发送/一接收槽、信用/data/ACK 依赖，不新增 barrier。

输入为已有 seed=83 的 128×128 Zipf 1.2 矩阵，每 sender 4 MiB。要求从生成器重建结果与旧 `plan.json` 的消息 ID、src、dst、bytes 完全一致。不存在新随机挑选。

比较七个顺序对照（cyclic、interleaved cyclic、XOR、interleaved XOR、shortest first、longest first、isolated-time greedy），再加 scalar joint 与完整两阶段 Resource-Order。每个最终方案一次 ns-3 回放；第二阶段另回放 scalar 初始计划，必须精确重现其原有完成时间与后端指纹。

## 记录与停止

- 主指标：最后真实数据交付时间；ACK drain 单独保留。保留每个方法原始时间，不只报告最佳对照。
- 规划：分别读取两个阶段 checkpoint 的 wall time、接受交换数及扫描数（含停止前最后一次扫描）。
- 内存：每阶段在新 Python 进程执行，记录 `RUSAGE_SELF.ru_maxrss`（Linux KiB）。包含规划进程的 import、JSON、回放准备开销，不包含 ns-3 子进程内存，不称为纯核心算法分配量。
- 当前环境、CPU affinity、源代码/native 库与后端指纹随结果保留；不会用新环境记录追认历史实验环境。
- 总试运行上限 3 小时（含回放）；单次 ns-3 上限 120 秒。失败不自动重试、不换种子、不用零填结果。
- 全部结果保留；若无收益，则说明拓扑适用边界，不能把已测负结果写成尚未测试的展望。
- 本轮是一份输入的可运行性/机制试运行，不据此作多拓扑稳健性结论。
