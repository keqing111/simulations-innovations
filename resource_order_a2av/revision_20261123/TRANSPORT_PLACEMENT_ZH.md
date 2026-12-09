# RDMA 端点位置与初始速率：只读核查

## Material Passport

- Origin Skill: academic-research-suite / experiment-agent
- Origin Mode: validate（源码、构建记录与已有轨迹核对）
- Origin Date: 2026-11-23
- Verification Status: ANALYZED；未进行参数敏感度回放。
- 本文是内部模型核查，不是新增论文实验；未改冻结算法、后端、参数或原始数据。

## 1. 核查结论

当前模型把 GPU 作为 RDMA 端点。GPU 与机内交换节点之间的链路为约
3.48 Tbps，机内交换节点到 ToR 的共享服务器出口为 400 Gbps。
RDMA QP 的初始速率及增速目标上限取自 GPU 的第一跳接口速率，**不是**
400 Gbps 服务器出口。该出口仍以 400 Gbps 逐包串行发送，未突破物理容量。

这表明当前模型同时包含“高速注入、较慢服务器出口”和拥塞控制反馈。
它不同于直接在 400 Gbps RNIC 上创建传输端点的模型。
不能由此直接认定算法退化是后端 bug，也不能认为这不可能影响排序效果。

## 2. 从配置到执行的证据链

代码路径相对于项目根目录 `resource_order_a2av/`。

| 环节 | 位置 | 核实内容 |
|---|---|---|
| 物理链路 | `resource_order/topology.py::build_topology` | GPU 接入 `8/.0023` Gbps、0.1 μs；服务器出口 400 Gbps、0.7 μs |
| QP 网卡选择 | `.tools/backend-source-rebuild-02/source/src/point-to-point/model/rdma-hw.cc::GetNicIdxOfQp` | 按路由选 GPU 节点上的接口 |
| 初始速率 | 同文件 `AddQueuePair`，第 298–306 行 | `m_rate`、`m_max_rate`、DCQCN `m_targetRate` 初始化为该接口的 `GetDataRate()` |
| 恢复目标 | 同文件 `ActiveIncreaseMlx` / `HyperIncreaseMlx` | 目标速率上限仍为所选接口速率 |
| 中间转发 | `nvswitch-node.cc::SendToDev`、`qbb-net-device.cc::Receive` | 非本节点目的包走交换转发、准入与 PFC，不在服务器出口重新创建该消息的 QP |
| 链路计时 | `qbb-net-device.cc::TransmitStart`，第 615 行 | 每个输出设备用自己的 `m_bps.CalculateBytesTxTime(...)` 计算发送时间 |

上述 ns-3 文件位于同一复制构建目录。已核对：

- `rdma-hw.cc` SHA-256 为
  `ab1422cbc49516a44f01012690c59ced56c22a1f6d6f7a48edae8b7127b0d919`，
  与 `.tools/backend-source-rebuild-02/manifest.json` 一致。
- `libns3.36.1-point-to-point-debug.so` SHA-256 为
  `24b1c0a5d2dc5d494a4a2fb418595351ed9c5ebe8596e19c886723787186e268`，
  与当前并发后端 `.tools/concurrency-backend-20261122/manifest.json` 所记录库一致。

这核实了被分析的源码记录和所链接库指纹；不是重新构建或实机验证。

## 3. 实际轨迹见证

输入：`results/revision-concurrency-20261122/runs/tree-s83-c4-leximax/`。
该运行采用 `CC_MODE=1`，并启用窗口与拥塞反馈。其 `topology.txt` 包含：

```text
72 137 3478.26086957Gbps 0.1us 0
137 146 400Gbps 0.7us 0
62 135 3478.26086957Gbps 0.1us 0
135 145 400Gbps 0.7us 0
```

`rate.txt.gz` 中 GPU 72 → 62 的数据 QP 首条匹配记录：

```text
time=2020000 ns, size=1134965 B, curr_rate=3478260869570 bit/s
```

该消息有效负载是 1,134,957 B，QP size 另含 8 B 标签。
日志是 QP 允许发送速率，不是 400 Gbps 出口的实际吞吐量。
此消息后期降速和恢复的记录见 `DIAGNOSIS_ZH.md` §2；不能把两种速率混用。

## 4. 现实解释与未验证部分

NVIDIA 的 GPUDirect 文档说明，网络适配器可直接访问 GPU 内存；
GPU Operator 文档进一步将其描述为 GPU 与网络接口等设备经 PCIe 交换数据。
因此，不能仅凭使用 SimAI 的 RDMA 类，就把当前 GPU—机内交换—ToR 的
统一包级模型等同于具体硬件 RNIC 的传输控制位置。
来源：[GPUDirect](https://developer.nvidia.com/gpudirect)、
[GPUDirect RDMA 文档](https://docs.nvidia.com/datacenter/cloud-native/gpu-operator/latest/gpu-operator-rdma.html)。

从现有记录能证明配置、初始化和转发行为，不能证明：

- 初始速率是某项退化的唯一原因，或者改变它必定改善 Resource-Order；
- 把每个 QP 简单限到 400 Gbps 就等价于实现共享 RNIC；多个 QP 仍会竞争；
- 同一后端下的相对结果自动适用于不同端点放置、真实 NCCL 或实机。

## 5. 对后续优化的约束

继续完成冻结矩阵，保留同一执行器下所有方法的正负结果。
多槽依赖评分 DC 的修正仍有独立理由，但它不建模此处的排队、反馈与恢复，
不能承诺修正 DC 就消除尾部问题。

如另做传输位置或速率上限敏感度，必须作为独立实验变量：相同计划、相同流量、
对全部比较方法应用相同设置，同时保留原模型结果；不能为了改变输赢替换冻结参数。
真正的 RNIC 放置需要区分本地搬运和网络传输，其改动范围大于调整一个速率常数。
本次未启动这些实验，也未据此改变论文结论。
