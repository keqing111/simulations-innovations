# 重新开展实验

目标是能够从源码重新生成调度并完成网络仿真，不是复原每一份旧日志。
Linux/WSL2，无需真实GPU。历史环境为Ubuntu 22.04、Python 3.10、GCC 11；
推荐使用相近工具链。本文命令均从仓库根目录开始，进入项目后运行。

## 1. 环境与正确性测试

系统需要`g++`、`make`、`cmake`、`ninja`、`pkg-config`、Python 3.10+及Python开发头文件。
GSL、SQLite3、libxml2等可选ns-3依赖由CMake检测；以实际配置输出为准。
Python安装推荐使用虚拟环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r resource_order_a2av/requirements.txt
cd resource_order_a2av
make test
```

`make test`构建原生依赖估计内核，执行不依赖旧实验日志的正确性测试。
完整`tests/`还含历史证据分析和审计脚本；不应直接把其缺失历史数据报错当作算法错误。

先只生成计划：

```bash
python tools/experiment.py --config configs/smoke-paper.json --output results/plan-paper --plan-only
python tools/experiment.py --config configs/smoke-graph.json --output results/plan-graph --plan-only
```

每个输出目录只能使用一次。结果包括需求、计划、规划诊断、配置及状态，不含伪造的仿真完成时间。

## 2. 构建后端

```bash
python -u tools/build_backend.py --jobs 2 --graph
```

脚本校验源包、解包到当前目录的`.tools/backend-source-rebuild-02/`，用CMake/Ninja构建，
随后构建事件DAG执行器和隔离的队列初始化修正库。返回路径保存到`.tools/runtime.json`。
原始单槽执行器与DAG执行器分别记录，不互相覆盖。构建缓存会占额外空间，可重新生成，不提交Git。

两类执行器有明确用途：

- `legacy`：文章主实验的原始单槽接口；每GPU一个共用发送槽和接收槽。
- `graph`：FAST共同执行器和后续多槽实验；显式指定槽数、共用/独立槽池，并载入队列修正库。

不要将两种执行器的时间不加区分地合并统计。未经改造的上游SimAI不能直接替代本源包中的接口。

先做小规模运行检查：

```bash
python -u tools/experiment.py --config configs/smoke-paper.json --output results/smoke-paper
python -u tools/experiment.py --config configs/smoke-graph.json --output results/smoke-graph
```

8 GPU测试用于检查接口、字节守恒和事件依赖，不是论文性能证据。

## 3. 正式规模配置

共同设置为128 GPU，4机架×4服务器×8 GPU。服务器共用400 Gbps外联；
每条GPU—本地交换资源使用代码中的`8/0.0023 Gbps`、单向0.1微秒，
服务器外联和上层链路单跳单向0.7微秒。容量不会按GPU数重复分配。

- 树形：四条机架上联800/400/800/400 Gbps；两个汇聚到核心400/800 Gbps。
- Leaf–Spine：两台Spine，各机架到每台Spine的链路分别400/200/400/200 Gbps。
- 固定路由：最短跳数候选按目的服务器确定性选择，同一输入的各方法路径一致。
- 数据量为每GPU的总发送量，不是每通信对的数据量。
- Zipf指数1.2，逐行整数分配守恒；`zipf`对目的地独立置换，`zipf-shared`共用目的热度；
  `mixed`是独立热度与共享热度的字节混合，0/25/100是混合百分比，不是端点数量比例。
- 具体拥塞控制、阈值、缓冲及监控配置来自`ns3.conf`和`resource_order/simai.py::prepare`，
  每次运行都会输出实际`ns3.conf`、`topology.txt`、`routes.csv`。

配置入口：

| 文件 | 条件及用途 |
|---|---|
| `configs/paper-tree.json` | 树形，单槽，Zipf，4 MiB/GPU，种子83/97/109/131/149；七种简单顺序及三个目标方案 |
| `configs/fast-comparison.json` | 相同规模/需求，DAG执行器，机内/机间独立槽池；FAST保留balance/inter/dispatch依赖，与Resource-Order等共同计价 |
| `configs/four-slot-tree.json` | 共用四槽，种子181，1/4 MiB×共享热度0/25/100%；四槽组合及Spreadout、大消息优先、仅匹配构造对照 |

```bash
python -u tools/experiment.py --config configs/paper-tree.json --output results/new-paper-tree
python -u tools/experiment.py --config configs/fast-comparison.json --output results/new-fast
python -u tools/experiment.py --config configs/four-slot-tree.json --output results/new-four-slot
```

要测试Leaf–Spine，复制配置并仅将`topology`改为`leaf-spine`；
要测试负载边界，调整`cells`中的`kib_per_rank`为1024、`load`为`balanced`或`zipf-shared`。
均衡是确定性输入，不应将改变种子误当成不同需求样本。
可把`methods`缩小做单独检查，不要事后删去退化或失败行。

算法规划与仿真计时分开。新统一入口默认规划最多1800秒、每次ns-3最多120秒，
文章两阶段共享最多4000次扫描；达到时限记失败，不自动重试或选取最快检查点。
这套保护上限可能使部分慢机器上的大规模规划无法完成，不能把缺失项记为零。
原历史规划计时包含不同的检查点开销，因此新运行不保证重现历史规划秒数。

## 4. 输入、输出与对齐

每个`cells`条目产生一份需求，各方法共享此需求。最终`summary.csv`和`manifest.json`
记录方法、条件、状态、规划秒数及`delivery_ns`；通信时间是最后真实载荷交付时间，
`ack_drain_ns`另行记录。FAST会产生真实机内搬运，不要求其物理字节总数等于原始需求。

`replay/`内保存事件、FCT、拓扑、路由、配置及可再生成的诊断日志。
执行器校验字节覆盖、端点信用/ACK依赖、槽数和实际固定路径；没有全局轮次屏障。
多槽意味着相邻逻辑匹配可以异步重叠，而不是四个强制同步轮次。

`reference/`保存过去的结果供核对趋势，不将旧结果冒充新执行。
`reference/selected-plans.tar.gz`可选解到新的空目录，内有五份文章最终计划和新四槽输入/计划。
完整历史日志已不属于本归档；需要队列或服务时间线时应重新回放记录。

## 5. 哪些代码有变化

归档没有修改文章算法或四槽算法的函数体。新增`tools/experiment.py`统一输入、配置、计时和调用；
新增后端构建脚本，消除必须先拥有原工作区的条件。一个运行时测试的旧绝对缓存引用
改为随包提供的历史头文件fixture。其余历史驱动保留原样，可能仍需旧数据，不作为推荐入口。

完整构建与smoke验证情况见仓库根目录`VERIFICATION.md`。仅把已实际验证的范围标为通过。
