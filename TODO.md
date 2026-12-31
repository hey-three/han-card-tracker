1: n模型 对大小王识别准确率70左右, 需要加强
2: 显示诊断优化?
3: 大唐斗地主数据加强
4: 打包默认配置
5: 开局触发 --- 仅手牌
6: 手牌触发逻辑优化--- 检测到手牌就开始记牌, 真子集
7: 安装引导, 多余包不去安装
8: 疑似bug, 修改布局后等下一局才开始记牌
9: qq群二维码小一点?
11: 底牌不需要识别, 识别优化
13: 优化布局截图, 页面
14: 自动更新
15: 默认布局手动框选放前面


四、项目架构「高内聚、低耦合」检查报告（未修改，供讨论决定）

整体上，核心推理链路（core/ 的进程协议、Tracker、自动布局、拼图、诊断模块）分层其实已经非常健康，主要耦合和大类集中在 UI 表现层与配置入口：

高优先级（收益最明显）

CardUI（main_window.py，1461 行 / 74 个方法）职责过重

现状：同时承担了 ① 主窗余牌/出牌展示与上下/左右重排、② Windows 原生标题栏与 DPI 几何恢复、③ 设置/布局编辑器/预览窗生命周期编排、④ 20+ 设置项回调与刷新、⑤ 推理 Worker 调度与诊断状态汇总。
建议：把「余牌与出牌面板」抽成独立控件（如 ui/card_board.py），把「设置弹窗/编辑器编排 + 设置项分发」抽成协调器（扩展 ui/settings_controller.py 或新建 ui/settings_coordinator.py），让 CardUI 只负责主窗口壳和信号连线。

SettingsDialog（settings_dialog.py，1364 行 / 50 个方法）接口风格混杂、体积偏大

现状：构造函数同时接收 14 个 on_*_callback 参数，类上又定义了 7 个 Qt Signal，两种通知方式混用导致和 CardUI 强耦合；文件内还内嵌了 LayoutItemDelegate、LayoutComboView、ResponsiveImageLabel 三个通用控件。
建议：将 14 个构造回调统一收拢为 Qt Signal，并把布局下拉自定义视图/代理和高清图片控件拆到独立小模块（如 ui/layout_combo.py），让 SettingsDialog 变成纯视图层、大幅降耦。

设置选项定义分散在多处，容易漏同步

现状：INTERVAL_TEXT_OPTIONS、RESET_TIME_OPTIONS、FRAME_LENGTH_OPTIONS 定义在 ui/main_window.py，CONFIDENCE_OPTIONS / LAYOUT_REFERENCE_LIMIT_OPTIONS 在 config/settings.py，而下拉框文本又在 ui/settings_dialog.py 里各自硬编码一份（像这次改置信度就要改两三处）。
建议：在 config/settings.py（或单独 config/options.py）统一维护各设置项的 (值, 展示文案) 单一真源，UI 下拉和回调都直接消费同一份定义。
中优先级（进一步提升清晰度）

LayoutEditorDialog（layout_editor_dialog.py，943 行）混杂底层窗口避让逻辑

现状：同一个文件里混了 RectCanvas 画布绘制、截图前把本应用窗口移出屏幕/DWM 等待/恢复、多图管理、草稿校验保存。
建议：把 RectCanvas 和「截图窗口避让器」抽成独立模块，编辑器只管页面交互流程。

config/settings.py（839 行）全局可变状态耦合

现状：路径解析、YAML 读写、校验、运行时全局可变变量和布局 CRUD 都在一个模块，其他模块普遍直接读写 settings.XXX 全局变量（单元测试也因此需要大量 patch.object(settings, ...)）。
建议：渐进式把路径解析与配置校验拆成 config/paths.py 和 config/validation.py（对外保留 config.settings 兼容导出），先降模块复杂度，不强行大改调用方。

GameController（game_controller.py，573 行）可把预览与诊断打包解耦

现状：detect_once 同时编排截图、识别、预览图编码与区域框生成、诊断快照冻结。
建议：将预览图/区域标注构建抽成独立 helper，让主检测主干更聚焦业务识别。

你可以看看上面 1～6 项里，想优先做哪几项（或者先试用当前功能、架构优化暂缓），告诉我后我们再一起推进。