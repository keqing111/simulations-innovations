# 固定多级树：停滞修正验证

128 GPU，4机架×4服务器×8卡；每卡4 MiB；Zipf 1.2，目的端热度逐sender独立置乱。
整消息、固定路径、真实信用/数据/ACK事件推进。所有时间单位为μs，不含规划。
旧方法最小化 max(Phi,D)；新方法从其终点继续按 (max(Phi,D),min(Phi,D)) 字典序下降。
未完成结果不填0、不视为平局，不发布成功子集的总体收益。开发与新输入验证分开。

| 输入组 | 种子 | 循环 | 交错循环 | 独占时间贪心 | 短流先 | 长流先 | 旧联合 | 新方案 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| development | 31 | 3625.740 | 3652.830 | 4829.732 | 4723.513 | 5060.185 | 3333.535 | 3167.183 |
| development | 47 | 4221.711 | 3869.145 | 4744.678 | 4959.011 | 5121.937 | 3480.048 | 3189.155 |
| development | 59 | 4064.160 | 3808.800 | 4142.294 | 5281.358 | 4888.571 | 3345.039 | 3216.224 |
| held-out | 83 | 3830.103 | 3816.640 | 5022.158 | 4787.328 | 4842.564 | 3291.316 | 3085.569 |
| held-out | 97 | 3971.969 | 3691.235 | 4691.100 | 4540.867 | 5549.528 | 3221.852 | 3172.146 |
| held-out | 109 | 4073.882 | 3740.350 | 4926.486 | 4724.980 | 5997.632 | 3384.050 | 3121.884 |
| held-out | 131 | 3695.862 | 3732.761 | 4017.307 | 5210.190 | 5174.390 | 3294.157 | 3107.761 |
| held-out | 149 | 3965.649 | 3987.739 | 5079.953 | 4854.705 | 5061.112 | 3657.980 | 3323.436 |

## 未参与调优的新输入验证

完整比较 5/5 个种子。

```json
{
  "registered": 5,
  "complete": 5,
  "aggregate_released": true,
  "vs_old_geomean": 1.0650046082539186,
  "vs_best_geomean": 1.1959995216781112,
  "vs_old_range": [
    1.0156695183639088,
    1.1006620858653513
  ],
  "vs_best_range": [
    1.1636396937593667,
    1.2369323129704763
  ],
  "old_win_tie_loss": [
    5,
    0,
    0
  ],
  "best_win_tie_loss": [
    5,
    0,
    0
  ]
}
```

## 规划成本

| 输入组 | 种子 | 原规划/s | 增量修正/s |
|---|---:|---:|---:|
| development | 31 | 63.290 | 1171.554 |
| development | 47 | 78.554 | 1254.429 |
| development | 59 | 196.366 | 526.496 |
| held-out | 83 | 86.805 | 1486.195 |
| held-out | 97 | 109.301 | 896.713 |
| held-out | 109 | 100.772 | 854.236 |
| held-out | 131 | 93.966 | 984.233 |
| held-out | 149 | 64.253 | 1458.450 |

规划为共享主机墙钟，基准规划与增量均须计入；不是在线端到端加速。
逐条运行目录见 all-conditions.csv；成功结果核对原始事件、消息需求、拓扑、路由、传输参数及后端指纹。
固定场景与输入选择协议：../tree-leximax-heldout-protocol-01.json。
此表只回答选定场景的新需求种子是否保持收益，不证明其他拓扑、消息规模或真实MoE负载。

![完整结果对比](completion.png)

运行器异常记录：held-out seed97 leximax driver exit=143; nonzero driver retained; completed network result independently replayed。保留异常，不把独立重放计为新的性能样本。

运行器异常记录：held-out seed109 leximax driver exit=143; nonzero driver retained; completed network result independently replayed。保留异常，不把独立重放计为新的性能样本。

运行器异常记录：held-out seed131 leximax driver exit=unavailable; driver status unavailable; completed network result independently replayed。保留异常，不把独立重放计为新的性能样本。
