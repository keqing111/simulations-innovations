# 原 FAST 到包级执行层：依赖核对

本文件对应 `dependencies.py`。已实现的是**阶段/缓冲区依赖图**，不是已完成的
ns-3 性能基线。图不赋予时间，不增加全局 barrier，也不取代 GPU 内核模拟。

## 原源码依据

源码：`FAST/nvidia/src/fast_alltoall/flash_alltoall_nvshmem.cu`。

| 源码位置 | 行为 | 图中的对应关系 |
|---|---|---|
| `launch_flash_alltoallv`，2515–2555 | 初始信用先发；stream2 执行 balance 并等待本 GPU 的平衡接收；stream1 等 balance 事件 | 首轮信用不依赖 balance；首轮真实发送依赖本 GPU 的 balance 完成 |
| 同函数，2555–2597 | 机间首轮与 intrinsic 分别位于 stream1/stream2 | 首轮机间发送与 intrinsic 没有相互等待 |
| `flash_internode_p2p`，1691–1739 | 等对端信用，发送后 `nvshmem_quiet()`；同一 stream1 的下一次发送串行提交 | 后继发送依赖前一次远端完成；当前包级对应量选择 ACK，属于模拟约定 |
| `grant_credit_to_peer`，1662–1688 | 后继信用等待前轮接收；从第三个真实阶段起等待可复用缓冲区的 dispatch | 第 k 轮信用等待接收 k−1 和 dispatch k−2，而不是等待 dispatch k−1 |
| `launch_flash_alltoallv`，2600–2690 | stream2 按顺序等待接收、执行 dispatch；两块接收缓冲区交替使用 | dispatch k 等待本 GPU 接收 k 以及本地前一工作完成 |

导出器以 0 开始编号真实机间阶段；原 CUDA 的最终 drain 步只做最后一次 dispatch，
没有额外真实机间发送。图将这项工作归入最后真实阶段的 dispatch。

## 事件和不变量

inter/intrinsic/dispatch 记录保留原始 src/dst/bytes/phase/stage，且恰好出现一次。
balance 导出器按远端目的服务器分别列出搬运记录，而原 CUDA 启动的是一次 balance
collective。因此执行前将同一本地 GPU 对的 balance 字节合并，不为每个远端目的端
额外建立一次本地传输；`export_records` 保留合并前记录的编号，逐项核对字节来源。
流事件为 credit_send → credit_arrive → data_release → data_ready → ack_done。
本地搬运也保留为真实传输，不把 balance/intrinsic/dispatch 删除或置零。

每块 GPU 的 balance 完成需其发出的平衡数据和它接收的平衡数据到齐；不是等待全部服务器。
intrinsic 与后续 dispatch 在该 GPU 的本地执行流内串行。图中没有把某机架的慢流
传播成全局 barrier。

`payload_finished` 等待所有真实物理流交付，`transport_drained` 另外等待 ACK。
这两个时刻不可混用。图中的零字节、虚拟匹配不会生成网络流。

## 尚未对齐、不能跳过的部分

1. **本地内核粒度**：原实现有 block 级分块并按本地目的端循环，主机导出器给的是
   汇总 GPU 对字节。当前图只保留内核之间的前后依赖，不声称重现 block 内部执行。
2. **槽位与通道**：物理网络容量应与 Resource-Order 完全相同；机内与机间的并发槽
   是否共用，需要明确的统一模拟约定，不能因为 FAST 有多个 CUDA stream 就赠送带宽。
3. **远端完成**：使用 ns-3 ACK 作为 `quiet()` 的代理须在方法中交代；这不是证明
   NVSHMEM 的控制包与模拟 ACK 在实机上等价。
4. **设备本地复制**：原 GPU 内的 buffer memcpy 没有对应跨 GPU 包流。需统一说明
   本地内存复制是否计价，不能只对一个方法增加或省略这项成本。

这些是执行器集成任务，不是 FAST 算法无法比较的理由。完成包级执行器绑定和
逐事件验证后，才运行小规模端到端试验；本图不产生论文通信时间。

### 一个必须解决的槽位绑定反例

不能机械地把所有 FAST 物理流放进现有“信用发出即占用接收槽”的单槽执行器。
考虑两台服务器，各两块 GPU，存在 balance 0→1、2→3，以及随后机间发送 1↔3。
若 1、3 按原 FAST 流程预先为机间流发送信用，各自唯一接收槽就被占用。
但机间发送须等 balance 完成，而 balance 又无法取得 1、3 的接收槽。这形成等待环。
这是执行模型拼接造成的问题，不是 BvN 分解或原 FAST 实机算法的死锁证明。

原实现的 NVLink 本地搬运与 NVSHMEM 机间接收缓冲不是同一个抽象队列。
后续需要明确选择：对所有比较方法统一区分 scale-up/scale-out 槽池，或在共同
模型下明确改变信用预留规则。不能只给 FAST 放宽约束，也不能悄悄删掉它的预授权。
当前冻结实验仍沿用既定的统一槽池；它们测量的是该已声明模型下的敏感性。

## 验证

`python3 -m unittest discover -s tests -p test_fast_reference_dependencies.py -v`

7 项单元测试通过：物理字节与合并来源守恒；balance/发送依赖；intrinsic 与机间可重叠；
双缓冲释放；dispatch 的本地串行；循环/缺失引用拒绝。
另使用原导出器检查 1×4、2×2、3×4、16×8 配置的图无环，包括零机间需求。
这是逻辑正确性测试，不是性能实验，也不证明尚未绑定的 ns-3 执行器已正确。

## 共同事件执行器进展

`PacketDagRuntime.h` 已接入隔离构建的 `SimAI_packet_dag`，没有修改冻结后端。
`ordering_graph.py` 将普通排序方法编码为同一个执行器上的 FIFO 依赖，
`packet_adapter.py` 为两类计划使用相同网络、配置和槽池，核对全部依赖、槽位、
物理字节和正反路径。

5 项回调级单元测试通过，含 4 份小型排列×1/2/4/8 槽下，与旧执行器的五类
消息事件时刻逐项一致。测试使用固定的人工回调延迟；它不保证真实包队列中的
同时间事件枚举也逐字节一致。包级接通验证命令已另行请求确认，尚未运行。

独立槽池只分离并发资格，不增加链路容量；两类流仍在真实共同路径上竞争。
当前执行器采用汇总 GPU 对本地消息，不声称逐 CUDA block 重放。
