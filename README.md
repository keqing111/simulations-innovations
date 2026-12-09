# Resource-Order：代码与实验执行归档

本分支是2026-12-09的精简代码快照，不继承早期实验大文件历史。
保留可重新生成需求、规划调度和执行SimAI/ns-3实验的代码与配置，
不保存完整历史原始日志，不承诺不同机器上的时间、编译哈希逐字节一致。
论文、Word/PDF、海报及账户凭据不在本分支中。

## 两条算法路线

| 路线 | 代码入口 | 执行与用途 |
|---|---|---|
| 已录用文章 Resource-Order | `resource_order_a2av/resource_order/cover.py`、`refinement.py` | 联合资源与端点依赖，两阶段交替环优化；论文主实验为单发送/接收槽 |
| 后续四槽优化 | `resource_order_a2av/four_slot_20261130/__init__.py::plan` | 最大消息量匹配构造＋四位置资源窗口重排；每GPU共用4发送槽、4接收槽 |

两条路线都保持整消息和固定路径，逻辑匹配不构成运行时全局屏障。
四槽版本不是文章原算法；当前完整匹配构造要求规则非零需求支持图，
不规则稀疏需求会被拒绝，不隐式补齐。

## 从这里开始

1. 读[执行指南](REPRODUCE.md)，安装依赖并运行`make test`。
2. 使用`tools/experiment.py --plan-only`检查调度生成，不需要GPU或网络仿真后端。
3. 使用`tools/build_backend.py`构建随包提供的后端，再执行小规模smoke配置。
4. 使用`configs/paper-tree.json`、`configs/fast-comparison.json`或`configs/four-slot-tree.json`开展实验。

不要直接把历史脚本中的本机绝对路径当作新机器的默认配置。
新的统一入口自动采用当前检出目录，原算法函数体未为归档而修改。
历史`revision_*`、部分旧测试和报告保留用于理解实现过程；其中依赖已删除历史日志的分析脚本不属于可直接运行入口。

## 内容

- `resource_order_a2av/`：算法、对照、拓扑、执行器、测试、新实验接口及配置。
- `backend/backend-sources.tar.gz`：实际使用的定制ns-3后端完整源码，不是二进制安装包。
- `FAST/nvidia/src/`：FAST主机计划导出所需的原始代码，保留其许可证。
- `SimAI/.../tools/`：FAST主机导出器依赖的两个小型兼容文件。
- `reference/`：精简历史参考表、结果状态及可选最终计划包。旧路径是历史溯源，部分所指原始日志已清理。
- `VERIFICATION.md`：本归档构建与功能验证记录。

论文结果和新四槽结果分别保存，不跨执行器拼接绝对时间；失败和负结果不因整理被改成成功。
后续实验需写入全新输出目录。删除的大日志如需再次分析，应重新回放生成，而不是假定仍能恢复。

## 许可

FAST源文件遵循`FAST/LICENSE`及上游文件声明。后端源码的许可证在压缩包的`source/LICENSE`
和各源文件中（含ns-3相关许可）。顶层LICENSE沿用既有项目许可，不覆盖第三方各自条款。
