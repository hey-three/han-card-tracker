# Han 记牌器 · Dou Dizhu Card Tracker

> **看清余牌，专注出牌**
> 一款面向 Windows 桌面的开源斗地主记牌器，基于 YOLO 实时识别游戏画面，统计剩余未知牌与三家出牌记录。

[使用说明](docs/使用说明.md) · [文档目录](docs/README.md) · [更新记录](CHANGELOG.md)  · [模型训练仓库](https://github.com/hey-three/yolo-for-han-card-tracker) · [❤ 赞赏支持](SUPPORT.md) · QQ 交流群：`1140626900`

---

## 简介

Han Card Tracker 使用 Python、PySide6 与 YOLO 目标检测，持续识别游戏窗口中的牌面与位置，自动扣除本家初始手牌和对手已打出的牌，并分家展示上家、本家、下家的出牌历史。

程序支持 **CPU / NVIDIA GPU** 硬件推理，提供**自动布局**与**手动框选**两种方式，以及**上下排列**、**左右排列**两种紧凑悬浮窗口，适合放在屏幕边缘随时查看。

![Han记牌器上下排列：剩余牌数量与出牌历史](images/interface1.png)

![Han记牌器左右排列：长条界面](images/interface2.png)

> **使用注意**
> - **当前 YOLO 模型主要基于《欢乐斗地主》画面训练。** 在其他斗地主软件或皮肤上可能存在识别偏差；如遇漏牌或误检，多数源于模型未能正确识别牌面，可自行补充样本训练或向作者反馈。

---

## 核心功能

- **全新现代化配置大厅**：启动即进入侧边栏 + 卡片流配置中心（自动跟随 Windows 明暗双主题与高 DPI 缩放），无布局时自动引导新建，后台同步预热 YOLO 模型，支持“下次跳过直接开始记牌”。
- **剩余牌与出牌历史**：自动统计尚未打出的牌（`整副牌 − 本家首次确认手牌 − 对手已确认出牌`），分栏展示上、本、下三家出牌历史，本家后续出牌只记历史不重复扣减。
- **自动布局与手动框选**：自动布局选择游戏窗口即可使用；手动框选支持精确划定五区，并自动保存参考截图，方便随时编辑微调。
- **纯拼图放大识别**：手动模式默认使用两阶段拼图，按实测单牌高度在线自适应缩放，提升小底牌与密集手牌清晰度；全程纯拼图不闪回原图，也可随时切换原图检测。
- **灵活的开局触发**：默认**仅底牌**触发开局；如游戏底牌过小易漏检，可在基本设置切换为**仅手牌**（检测到稳定手牌直接开局扣牌，手牌后续补全或成为地主扩充为超集时自动补扣新增牌面）。
- **上下 / 左右双界面**：在基本设置随时切换上下排列或左右排列，窗口置顶不挡操作，切换不清空当前牌局。
- **多后端硬件加速**：CPU 优先导出并运行 ONNX Runtime，NVIDIA GPU 优先 TensorRT FP16，环境不满足时自动回退 PyTorch。
- **实时预览与逐帧诊断**：高级设置提供 **YOLO 实时预览** 查看实际送检画面；排查问题时可开启按局保存的**完整诊断**与磁盘上限管理。

当前维护范围为 **Windows 斗地主**，不自动操作游戏，不提供 OCR 方案、其他牌类支持或 Android APK。

---

## 快速上手

### 1. 下载 EXE（推荐普通用户）

Windows 发布包分为 **CPU 版** 和 **CPU/GPU 版**：

- **CPU 版**：不含 CUDA 运行库，体积较小，适合无独立显卡或轻度使用。
- **CPU/GPU 版**：支持 CPU 及兼容 CUDA 的 NVIDIA 显卡。

详细下载入口、解压与图形界面配置教程请查看 **[使用说明](docs/使用说明.md)**。当前功能以 `main` 源码与 [更新记录](CHANGELOG.md) 为准。

### 2. 从源码运行

需要 **Windows 与 Python 3.11（64 位）**，更多安装细节与 CPU 依赖命令见[源码安装步骤](docs/使用说明.md#安装依赖)：

```powershell
git clone https://github.com/hey-three/han-card-tracker.git
cd han-card-tracker
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cu121
.\.venv\Scripts\python.exe main.py
```

- `requirements.txt` 固定了 CUDA 12.1 版 PyTorch，安装依据 [PyTorch 官方旧版本说明](https://pytorch.org/get-started/previous-versions/)；纯 CPU 环境可使用 `requirements-cpu.txt`。
- YOLO 权重位于 `yolo/weights/<模型目录>/best.pt`，新增模型须在同目录提供 `model_config.yaml` 注明训练输入宽高，见[模型放置与尺寸规范](docs/模型训练与拼图约定.md)。训练代码在独立仓库 [yolo-for-han-card-tracker](https://github.com/hey-three/yolo-for-han-card-tracker)。

### 3. 三步开始记牌

1. **保持游戏窗口可见**：打开斗地主窗口，避免最小化或被其他窗口遮挡。
2. **配置游戏布局**：在启动后的配置大厅（或点左上角齿轮唤起）的 **开始与布局** 页点击 **“＋ 新建布局”**，选择**自动布局**（选窗口命名即可）或**手动框选**（框选五区，支持“边玩边采图”并推荐开启**拼图检测**）；仓库自带样例布局仅作起点，首次使用请新建自己的布局。
3. **开局前启用并核对**：建议在高级设置开启 **YOLO 实时预览**，核对首次扣牌与出牌画面正常后再关闭预览。

---

## 记牌规则速览

- **开局与确认**：所有稳定确认均统一遵循设置中的**确认帧数**（`FRAME_LENGTH`）。默认“仅底牌”模式在底牌连续满帧后开局，底牌计数期间同步累计手牌滑窗，手牌同步稳定时可同帧首扣；切换“仅手牌”时无需底牌亦无 17/20 张限制，检测到稳定手牌直接扣减，后续手牌扩充为真超集时仅补扣新增差集。
- **合法牌型与防重扣**：出牌区仅接受斗地主合法牌型（单手 ≤ 20 张）；未出现空帧时的局部真子集闪烁不重复扣牌、超集补全仅补扣差集，出现空帧即解除归并。
- **结束与自动重置**：进入记牌阶段后，两种开局模式均不再依赖底牌区（拼图同步切为手牌 + 三家出牌四区），本家手牌区为空达到帧数与**结束等待时长**（`RESET_TIME`）后立即结束并重置记牌器等待下一局。

完整业务规则与拼图算法见 [斗地主记牌设计](docs/斗地主记牌设计说明.md) 与 [拼图与自适应设计](docs/拼图自适应与检测方式.md)。

---


## 文档与开发计划

- **用户文档**：[使用说明](docs/使用说明.md) · [配置参考](docs/配置参考.md) · [排查与验证](docs/排查与验证.md)
- **开发文档**：[架构与数据流](docs/架构与数据流.md) · [自动布局](docs/自动布局设计说明.md) · [设计决策](docs/设计决策.md)
- **模型与规范**：[训练与拼图约定](docs/模型训练与拼图约定.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [AGENTS.md](AGENTS.md) · [维护与发布](docs/维护与发布.md)

**下一步计划**
- 补充大小王与拼图实战样本，持续提升大小王区分度与底牌识别稳定性。
- 持续优化完整诊断展示与排查体验。
- 探索 Android 端侧移植方案（尚未提供安卓 APK）。

---

## 交流反馈

使用过程中遇到任何问题或有改进建议，欢迎随时反馈，非常感谢你的支持！

- **QQ 交流群**：`1140626900`
- **Issue 反馈**：[GitHub Issues](https://github.com/hey-three/han-card-tracker/issues)

![QQ交流群二维码](images/qq_group_QR.png)

---

## 赞赏支持

如果这个项目对你有帮助，欢迎通过 [微信或支付宝二维码](SUPPORT.md) 自愿赞赏，或在程序“设置 → 赞赏”中查看本地二维码。

![微信与支付宝赞赏二维码](images/QR.png)

---

仓库采用 [PolyForm Noncommercial License 1.0.0](LICENSE)（个人学习、研究与日常娱乐可免费使用，未经作者书面同意禁止任何商业用途；如需商业授权请联系 `3556988585@qq.com`，作者本人保留全部商业化及另行授权权利）；第三方组件、模型与数据遵循各自许可证，使用时请遵守目标软件相关规则。

[![Star History Chart](https://api.star-history.com/svg?repos=hey-three/han-card-tracker&type=Date)](https://www.star-history.com/#hey-three/han-card-tracker&Date)
