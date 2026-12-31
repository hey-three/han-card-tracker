# 项目文档目录

当前运行行为以源码与以下专题文档为准。历史讨论中已取消的方案不再混在使用说明里；值得保留的原因放在设计决策，实测放在验证记录，版本变化放在CHANGELOG。

| 你想了解什么 | 文档 | 对应代码 |
|---|---|---|
| EXE使用、常用设置、源码安装 | [使用说明](使用说明.md) | main.py、ui/ |
| 可调参数与配置保存 | [配置参考](配置参考.md) | config/app_config.py、config/store.py、config/settings.py |
| 一帧如何从截图走到计数 | [架构与数据流](架构与数据流.md) | core/game_controller.py、推理进程协议 |
| 开局、扣牌、结束与保留历史 | [斗地主记牌设计](斗地主记牌设计说明.md) | core/games/doudizhu.py、doudizhu_rules.py、base_tracker.py |
| 自动判断牌组属于哪家 | [自动布局](自动布局设计说明.md) | core/layout/auto_layout.py、bottom_region.py |
| 两阶段拼图、严格选区、在线缩放 | [拼图与自适应](拼图自适应与检测方式.md) | core/packing/frame_packing.py、square_packing.py、packing_scales.py |
| 一个模型兼容原图与拼图 | [训练与拼图](模型训练与拼图约定.md) | config/packing_profile.py、core/vision/model_input.py |
| 日常日志、完整逐帧证据、容量和后台保存 | [诊断记录](诊断记录.md) | core/diagnostics/recorder.py、storage.py、state.py |
| 出错时已有材料、测试证据与未测项 | [排查与验证](排查与验证.md) | core/diagnostics/、tests/ |
| 为什么采用这些规则、哪些路线已放弃 | [设计决策](设计决策.md) | 核心契约摘要 |
| 维护文档、仓库简介、Topics与发布 | [维护与发布](维护与发布.md) | 文档与公开元信息 |

[更新记录](../CHANGELOG.md) · [贡献指南](../CONTRIBUTING.md) · [开发约束](../AGENTS.md)

## 维护原则

一条规则只保留一个主要解释位置。改变功能时同步专题文档、README摘要、AGENTS及相关测试，不通过反复添加“以上作废、以下为准”维持一致性。未实现的功能必须明确标注；测试通过不等于实战或安装验收。
