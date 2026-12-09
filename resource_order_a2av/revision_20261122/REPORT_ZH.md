# 端点并发与拓扑敏感性补测

## Material Passport
- Origin Skill: experiment-agent / run + descriptive analysis
- Verification Status: ANALYZED；单槽另有历史事件逐项一致性核对。
- 运行状态：failed；已记录 34/360 单元，其中成功 33。

## 配置与解释
原五份需求，128 GPU，每GPU 4 MiB，Zipf 1.2；固定路由、相同物理容量和传输配置。
C=1/2/4/8表示每GPU独立发送/接收槽数。发送至ACK释放，接收从信用预约至数据到达释放。
FIFO不绕过未就绪队首；同一方法在不同C下复用同一计划。不是NCCL多通道实现，也没有多槽重规划。
树与Leaf–Spine分别统计，不把它们合并成独立重复样本；没有显著性检验。

## 完整配对条件的收益
| 拓扑 | 槽数 | 完整输入数 | 相对最佳简单对照的几何平均时间减少 | 最小 / 最大 | 胜 / 平 / 负 |
|---|---:|---:|---:|---:|---:|
| tree | 1 | 1 | 19.15% | 19.15% / 19.15% | 1/0/0 |
| tree | 2 | 1 | 10.99% | 10.99% / 10.99% | 1/0/0 |
| tree | 4 | 1 | -11.90% | -11.90% / -11.90% | 0/0/1 |

全部单元（含失败）见原始summary.csv；配对数据PAIRED_RESULTS.csv；所有方法均值及样本标准差MEAN_RESULTS.csv。
每种方法样本数不足5时是运行中结果，不代表完整预定矩阵。

## Leaf–Spine的变化不是单独增加路径数量
路由在仿真前固定，没有动态选路或多路径分流。Leaf–Spine移除了树中的汇聚—核心共享割边，
改变了共享关系、跳数和传播时延；机架上联仍然存在竞争。这是拓扑敏感性，不是路径数量单因素实验。
TOPOLOGY_DIAGNOSTICS.csv给出真实固定路径上的容量下界（不是完成时间预测）。

## 统计解释检查
11/11检查：不跨拓扑/槽数混合聚合；不外推真实NCCL；输入预先固定；没有回归控制/分类基率问题；
非极端样本再测；所有失败保留；全部9方法、全部C报告；不依据结果改变算法；
结论仅限共同仿真模型中的干预；计划先于执行，未用仿真结果筛选。

## 复现与存储
运行清单manifest.json保存冻结代码及独立后端指纹。每个result.json附事件/FCT/容量/FIFO验证。
高体积链路日志经SHA256核对后无损压缩为.gz；事件与FCT保留可直接读取。
当前执行器实现位于NativeFastRuntime.h；独立回放及审计位于replay.py；驱动run_study.py。

**停止原因：** RuntimeError('Replay failed; stopping without retry: /home/julius/fast/resource_order_a2av/results/revision-concurrency-20261122/runs/tree-s83-c8-no-resource')
