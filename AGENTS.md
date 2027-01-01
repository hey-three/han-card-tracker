# AGENTS 指南 · Han记牌器

每次修改代码、结构或配置后都检查本文件和相关专题文档是否需要同步。默认简体中文，正确性优先，复用已验证上下文；优先API/CLI，避免重复工具调用。高成本浏览器自动化先评估；用户已明确授权的操作不反复确认。

## 1. 先读与文档职责

- [文档目录](docs/README.md)是入口，README负责项目介绍与上手，不重复详细契约。
- 使用说明（docs/使用说明.md）先讲EXE操作与常用设置，再讲简明源码安装；未提供的新版EXE明确标为待发布。当前界面图与操作截图统一放在images/（interface1.png上下、interface2.png左右及pic01.png～pic07.png）；更新图片时同步README及使用说明引用。
- [架构](docs/架构与数据流.md)、[记牌规则](docs/斗地主记牌设计说明.md)、[自动布局](docs/自动布局设计说明.md)、[拼图](docs/拼图自适应与检测方式.md)是当前实现说明。
- [设计决策](docs/设计决策.md)保留长期取舍，[排查与验证](docs/排查与验证.md)区分真实证据/未测项，[CHANGELOG](CHANGELOG.md)记版本变化；不通过层叠“以上废弃”维护当前规则。
- [配置参考](docs/配置参考.md)、[模型训练](docs/模型训练与拼图约定.md)、[维护与发布](docs/维护与发布.md)随对应变更同步。
- 仓库赞赏按钮由.github/FUNDING.yml的custom链接指向SUPPORT.md；桌面程序设置页也从images/QR.png展示微信/支付宝二维码。更新入口或图片时同步README和维护文档，不自动改写收款二维码。

## 2. 编码要求

开发约束统一在本文件维护，删除的重复AI开发标准文档不再作为必读入口。正确性优先，兼顾运行效率、清晰分层和可维护性；复用既有机制，小规模重构应降低重复和复杂度，不引入无关依赖。每个def、class和__init__均有中文Google风格Docstring；参数/返回注解完整，异常触发条件写入Raises，可运行示例使用>>>。错误类型抛TypeError，非法值抛ValueError。优先X | None、list、dict及只读Sequence/Mapping，不滥用Any。优先清晰分层与有意义回归，不为低影响文档变更添加镜像实现的测试。

## 3. 范围与入口

当前仅维护Windows斗地主，不合并够级逻辑；设置页不提供游戏选择，推理链固定使用doudizhu；TRACKER_REGISTRY只启用doudizhu，新增YAML不等于新增游戏支持。Android和第三方APK分析是独立工程，不把第三方代码/权重/图片复制进来。

入口main.py建立QApplication、样式、CardUI(auto_start_detect=False)与现代化配置大厅LauncherWindow，必须保留multiprocessing.freeze_support。启动时先在后台预热YOLO模型；仅当skip_launcher/SKIP_LAUNCHER为true且存在非占位有效布局（非“请新建布局”）时直接跳过大厅进入悬浮记牌器，否则先展示配置大厅（左侧导航+右侧卡片流+底部固定“下次跳过”开关与“开始记牌/返回记牌器”主按钮），悬浮条齿轮按钮同步唤起该大厅。UI包按职责分为四层：ui/theme/（tokens.py、styles.py、icons.py、ui.qss）、ui/widgets/（fluent_controls.py、switch_control.py、responsive_image.py、card_board.py、title_bar.py、rect_canvas.py、layout_workspace.py）、ui/windows/（tracker_window.py、launcher_window.py、preview_window.py、capture_bar_window.py）、ui/controllers/（settings_sync.py、capture_hide.py、layout_status.py），旧版独立对话框（SettingsDialog、LayoutComboView、ui/dialogs/、DialogCoordinator）均已退役移除。主链：ui/windows/tracker_window.py（组合 ui/widgets/card_board.py 与 ui/windows/launcher_window.py） → core/inference_process.py → core/controller_process.py → core/game_controller.py → core/{layout,games,vision,packing,diagnostics}。共享零依赖几何/检测与零图像拷贝还原类型位于core/types.py；配置拆分 config/{app_config,options,paths,validation,store,settings}.py（`AppConfig` 不可变配置快照 + `ConfigStore` 唯一写入口依赖注入，移除旧模块级可变全局变量，`config/settings.py` 仅保留静态路径/牌局常量与 Store 工厂）；`utils/` 仅保留运行期代码（`layout_editor/` 与牌名转换），离线拼图预览与单牌尺度测量工具统一收口到 `scripts/tools/`；控制器诊断桥接在 core/diagnostics/controller_bridge.py，协议在core/inference_protocol.py。

## 4. 进程与协议硬约束

- UI主进程、推理子进程独立；子进程不创建或操作Qt对象。主进程`InferenceWorker`起轻量阻塞收件线程`HanResultReceiver`监听结果队列（通过哨兵对象立即唤醒退出，无 50ms 轮询）并通过Qt队列信号即时唤醒主线程消费，辅以100ms低频看门狗定时器检查子进程异常静默退出；`_next_response`不绕过活动收件线程以防乱序竞争；`fail()`向存活子进程发送`None`哨兵促其快速退出；UI仅在成功发送检测后置busy；若单轮耗时≥检测间隔，UI在`on_worker_finished`立即通过`QTimer.singleShot(0, request_one_update)`派发下一帧并重置节拍，避免空等整拍。推理子进程内由`core/vision/frame_buffer.py`的`AsyncFrameBuffer`起后台线程`HanCapturePacker`专职截图与拼图并写入容量为1的最新帧覆写槽（捕获单次抓帧异常不杀线程，旧未消费帧直接丢弃覆写），推理主线程直接取最新预准备帧执行YOLO与业务更新，两线程流水线重叠；空闲超时后自动暂停后台抓帧并在下次请求自动唤醒。拼图坐标还原与去重通过`core/types.py`的`build_restored_result`/`RestoredResult`零图像拷贝构造结果，禁止每帧将整张高清原图转换为BGR数组；进程间结果与控制参数采用轻量结构拷贝替代逐帧 `deepcopy`，`ok`/`error` 回执顺带附带 `diagnostic_status`。
- Command(request_id,generation,name,payload)，None终止。reset/配置切换递增generation，旧结果丢弃。switch_layout必须携带完整标题与区域，不能只传名称。
- ready/fatal负责启动，ok/error回执指定请求，finished只负责检测/故障结束，不能解锁其他设置请求。结果计数、历史和performance入队前复制。
- Worker状态stopped→starting→ready，错误进入failed；恢复新建进程/队列、初始化牌局并保留用户暂停偏好。关闭回收轮询和队列，不等待向已死进程发送残留命令。
- 业务结果remain_cards、zone_cards、yolo_ms；可选screenshot_jpeg为实际YOLO输入，screenshot_regions使用实际输入的归一化坐标：普通区域键画原图框，packed:裁片序号:区域键只显示拼图名称；拆片重复标签允许，帧间清空，整图回退必须清last_input_plan，不能沿用旧拼图坐标。performance仅发布当前代次。diagnostic_status是独立的运行状态，不能混入牌局代次或检测busy回执。

## 5. 记牌契约

- 开局与稳定确认统一遵循设置FRAME_LENGTH（无硬编码两帧），并受配置opening_trigger/OPENING_TRIGGER（缺省bottom_only仅底牌，可选hand_only仅手牌；旧配置bottom_or_hand启动平滑兼容为hand_only）控制：bottom_only模式要求底牌区连续FRAME_LENGTH帧有任意牌（不比较牌面或张数）进HAS_STARTED，且在WAIT_BEGIN底牌计数期间同步维护`frame_caches['player_hand']`滑窗；底牌达标当帧若最近FRAME_LENGTH帧非空合法手牌已一致，则同帧直接进STARTED_RECORD_CARD并首扣（若前两帧才稳定则下一帧凑满即首扣，不限17/20张，空手牌不能通过，首扣后无17→20补扣）；hand_only模式不依赖底牌、不设17/20张门槛，只要非空合法手牌（总张数≤20）连续FRAME_LENGTH帧稳定即直接开局并扣除该手牌进STARTED_RECORD_CARD，且本局记牌期间若后续稳定合法手牌为已扣手牌的真超集（原已扣手牌为新稳定手牌的真子集，如345→345678910或叫地主17张升为地主20张，由core/games/doudizhu_rules.py#compute_hand_superset_diff判定），仅补扣新增差集并更新_initial_hand，绝不重复扣旧牌；子集或非超集手牌变化不扣牌。空/未知/暂停中断开局计数。
- remain_cards排除本家已确认初始手牌（hand_only含同局真超集增量补扣）及已确认的对手出牌。本家后续任何出牌只记历史，不按出牌反推或补扣初始手牌。底牌不另扣。has_found_empty需连续FRAME_LENGTH帧全空，维护连续两手相同牌的空区过渡；has_seen_empty_frame在出现至少1帧明确已知为空时立即置真（未知帧不置真），并与同牌重出独立解耦。出牌确认须通过斗地主合法牌型校验（总张数≤20，含四带二两单/两对、单顺/连对/飞机等，由core/games/doudizhu_rules.py#is_valid_doudizhu_play校验）；仅在自上一手以来从未出现任何明确空帧（has_seen_empty_frame为False）时，上一手的真子集视为边缘漏检闪烁不重复扣牌，超集补全仅更新原记录并补扣差集；一旦出现过至少1帧明确空帧，后续稳定新牌组不再走真子集/超集归并。
- frame_caches只保留最新阈值帧；阈值变小时下一帧即可确认，变大需等足够帧。
- 连续确认与已记录牌组比较使用Counter，比较牌点及张数而非排列；显示保持画面阅读顺序，先上行再下行、每行从左到右。自动布局as_boxes复用group_rows，不能再按类别名排序输出；手动布局按框左沿排序。空区过渡仍控制连续相同牌组的再次确认。
- 进入STARTED_RECORD_CARD记牌阶段后，bottom_only与hand_only均不再依赖底牌区，采用纯手牌双轨结束机制（零依赖本家出牌区）：①空区超时：本家手牌区已知为空连续FRAME_LENGTH帧且持续RESET_TIME秒内部结束（不再与3取最大值，结束前当帧出牌仍先完成确认记录）；仅在HAS_STARTED尚未首扣阶段，bottom_only仍要求底牌和手牌均为空才结束；②手牌滑动时间窗突变热切换（core/games/doudizhu_rules.py#is_hand_round_anomaly，阈值HAND_ANOMALY_NEW_CARDS_THRESHOLD=4）：当前连续FRAME_LENGTH帧稳定合法手牌相对上一稳定手牌新增异牌≥4张时，再回溯对比过去RESET_TIME秒滑动时间窗的手牌包络，若仍新增≥4张异牌则判定新一局（窗口内遮挡恢复或叫地主+3张底牌不误触发；hand_only开局未见对手出牌时的真超集展牌仍优先增量补扣），其中hand_only直接重置旧局并当帧扣除当前新手牌继续记牌，bottom_only重置回WAIT_BEGIN等待新局底牌出现。同帧模型复查只算一次。未知、截图失败、暂停/恢复中断空区累计。
- begin_waiting立即调用reset()将remain_cards恢复整副54张并清空show_cards与_initial_hand，同时置awaiting_next_round=True等待下一局按当前opening_trigger与FRAME_LENGTH确认开局；在WAIT_BEGIN阶段热切换OPENING_TRIGGER时同步清零底牌计数并复位_hand_cleared_for_next_round，避免换局突变后切至hand_only被门锁卡住。手牌滑动时间窗（_hand_history）使用deque队头弹出过期快照（均摊O(1)），连续帧比对先校验长度与全空再构建Counter。显式reset亦立即清空。不按某家零张或底牌牌面变化额外结束。
- 缺区域键是未知，有键空列表才是已知为空。未知清该区确认缓存、保留出牌与空帧历史；未观测区不能补成空区。

## 6. 布局、拼图与尺度

- 自动mode:auto仅需窗口标题和空layout，始终整图。按行组成完整牌组、合并相邻行后归属；短末行不能因初始评分被拆给本家，多重集排序防换行重复扣。回归fixture为tests/fixtures/right_wrapped_play.json。
- core/layout/bottom_region.py独立判断底牌：检测框中心在横向15%～85%、纵向初搜0～25%内即为候选，不依赖手牌中心、宽高或牌面。高度提议=各候选下沿加半框高的最大值，封顶25%；连续FRAME_LENGTH帧提议差≤屏高3%时取最大值锁定，本局不因少牌/空帧/未知而收缩。学习不增加推理或阻塞业务门禁；同帧校准转跟踪只能推进一次。截图尺寸改变仅重学底牌框，长宽比>5%仍按原契约重学全局几何并保留牌账；新局/布局/显式重置也清学习。顶部计数栏误检与搜索范围外布局仍不保证。
- 自动几何initial是定位通知，Controller不得直接初始化扣牌。底牌不要求三张，也不作必需几何锚点；无底牌时允许凭至少2张稳定下部手牌先完成几何定位以支持仅手牌开局，且局部窄手牌后续扩充为更宽合法超集时同步扩展横向参照宽度（出牌减少不收缩）。中央翻牌不等于上方底牌到位。
- 自动长宽比变化超过5%只重学几何，保留本局历史；未知/歧义暂停，不保证中途恢复或所有皮肤兼容。
- 旧布局缺mode视manual。PACKED_INFERENCE/packed_inference是所有手动布局共用的布尔偏好，缺省true；自动不受影响，切手动原图/拼图不重扣牌。
- 手动拼图WAIT_BEGIN/HAS_STARTED阶段：bottom_only只拼底牌+手牌二区，hand_only仅拼手牌一区（不拼底牌）；进入STARTED_RECORD_CARD后两种模式均只拼手牌+三家出牌四区（去掉底牌以放大其余四区面积）。手动拼图全程仅执行拼图推理，不做同帧整图回退或原图复查；拼图异常时返回未知等待下一帧。
- 用户框就是源边界，向内取整，只用1e-7像素误差容差；不向四周或下沿扩框，不为框外牌补救。内部保护重叠也只在原框内。
- Tile.source_region区分人工边界与内部切口。落在图块灰缝中的伪框与紧贴内部切口线的残片直接忽略（由相邻重叠裁片里的完整画面负责识别），绝不整帧作废；人工边缘可接受但有完整副本时仍优先去重。按原位置/类别去重，不能按牌点去重。
- core/vision/model_input.py在加载所选best.pt时读取同目录model_config.yaml，width/height为正的32倍数、resize:letterbox、rect:false；新增模型必须附带该文件，已有非法文件报错，仅缺文件旧模型兼容768×480画布。正式拼图使用所选模型的实际像素(W,H)，不是仅比例固定；config/packing_profile.py保留后备尺寸、阶段区域及INITIAL_REGION_SCALES。初值底牌1.652110、手牌0.703958、上下家约1、本家出牌0.836045；不在无底牌时试探放大。
- core/packing/packing_scales.py复用当前检测框学习普通单牌高度，排除大小王长框。三帧最高/最低≤1.2确认，10%迟滞、权重0.25～8；当请求区域含底牌时须先测准底牌与参照，记牌四区不含底牌时只要测准参照（优先出牌、其次手牌）即可动态缩放，底牌目标多12%。未知/空区中断未确认测量。
- 布局、截图尺寸、模型、显式重置和检测方式切换隔离学习，二区→四区保留参照。规划缓存只存几何和画布，每帧重新识别；不旋转、不拉伸裁片。make_square_plan是历史/对照接口，正式用加权make_rect_plan，二者均带分支定界（Branch & Bound）上界剪枝加速装箱搜索。

## 7. 配置、UI与资源

- 仅主进程通过 `ConfigStore`（`config/app_config.py`）及 `config/store.py` 写盘。同目录唯一临时文件+os.replace（遇 Windows `WinError 5/32/33` 短暂占用有界重试，缺父目录自动创建）；成功后发布新 `AppConfig` 不可变快照并通知订阅者，读取损坏必须报错，字段非法回退默认且不覆写磁盘。业务组件与界面层均通过构造函数显式注入 `ConfigStore` 或 `AppConfig`，推理子进程通过 `create_runtime_store(snapshot)` 持有独立内存 Store（`config/settings.py` 默认 Store 惰性初始化，子进程导入不读盘），禁止通过模块级可变全局变量隐式共享配置。
- 后端成功回执后保存并刷新；后端失败保留旧组件，保存失败停止检测并提示重启。故障时允许修正持久化参数供新进程使用。
- SettingsController按请求保存设置字段及待确认值；配置大厅的布局切换、模型/设备及各热更新设置回显均优先该字段最新在途选择（包括子进程 `starting` 预加载模型期间），其他设置刷新、较早回执和重开设置不得用旧持久值覆盖；对应请求失败后回退已确认值。配置大厅左下角状态卡片仅保留模型状态徽章与 `当前模型：<名称>`（异常/停止时附重启按钮）；首页布局列表手动框选始终排在自动布局上方，页头右上角提供单一「+ 新建布局」主按钮，新建/编辑手动与自动布局均在配置中心内通过 `LayoutEditorWorkspace` 专注二级子页完成（自动收起左侧栏、零多余弹窗，自动布局表单「布局名称」在「目标游戏窗口」上方，新建布局目标窗口默认留空防误选、点开下拉框自动扫描窗口（移除刷新按钮），手动选窗后自动先截首图，且支持「边玩边采图」迷你置顶悬浮条 `FloatingCaptureBar`（蓝色高亮引导；开启期间统一隐藏含悬浮记牌器与配置中心在内的其他可见应用窗口，结束时恢复；采图进行中拦截 Esc/关闭）一键连续采图并在满上限时 FIFO 覆盖最早一张，保存前具备缺项防呆指引与五区完整性二次确认）。YOLO 实时预览在进入记牌（`_tracking_started`）后再弹出并跟随窗口置顶偏好；预览仅发送SHOW_CURRENT_SCREENSHOT，完整诊断仅发送FULL_DIAGNOSTICS，二者不相互启停。
- 设置页所有布尔项使用滑动开关，持久化配置键保持不变；其他有多个取值的设置使用分段开关或下拉框。预览偏好先保存/更新UI，再直接同步传图（不重复走 SettingsController）；点叉/Esc持久化关闭，退出主程序仅隐藏；窗口最小化时延迟解码预览图，恢复时再渲染。实际预览、终端日志和完整诊断三项功能独立，完整诊断为推理运行证据的唯一图片保存入口；手动布局编辑参考图为独立本机缓存。
- 配置大厅（`LauncherWindow`）左侧导航依次为开始与布局、识别与界面、高级与诊断、赞赏支持、关于软件；布局卡片按“手动框选在上、自动布局在下”展示，支持卡片内直接切换、铅笔图标页内编辑和垃圾桶图标删除（无旧版 `SettingsDialog`/`AutoLayoutDialog`/`LayoutComboView`）。`last_layouts` 按 `auto`/`manual` 记录上次成功使用名并与 `current_layout` 同次原子保存，后台失败恢复实际模式，删除清理失效历史。模型下拉框展开前动态刷新扫描目录，高级页提供识别置信度（0.4～0.8，步长 0.05）、检测间隔、结束等待时长（2.0～8.0 秒，步长 0.5 秒）、确认帧数、YOLO 实时预览、布局参考图张数（`layout_reference_limit`/`LAYOUT_REFERENCE_LIMIT`，5～15 张、缺省 10）、输出调试日志、完整诊断和诊断磁盘上限；赞赏页只显示 `images/QR.png`，由 `ResponsiveImageLabel` 按屏幕 `devicePixelRatioF` 缓存缩放并保持二维码可扫描性。
- 编辑器参考图由 `utils/layout_editor/reference_store.py` 保存在 `CONFIG_PATH` 同目录 `layout_previews/<名称哈希>/` 下，按拍摄序号递增存为 PNG 并内嵌名称/窗口身份，每个布局按 FIFO 保留最多 `LAYOUT_REFERENCE_LIMIT`（5～15，缺省 10）张（超出自动删最早一张），兼容读取并无缝迁移旧版单张 `<哈希>.png`，删除布局同步清理缓存，原子写入并带 Windows 暂态锁（`WinError 5/32/33`）有界重试且 Git 忽略，不进入诊断配额或推理链；读取时按从新到旧逆序只解码所需上限张数（`load_reference_image` 仅解码最新 1 张）。重开直接加载已保存参考图（默认展示最新一张）并叠加 YAML 已保存的五区，支持按钮及左右方向键切换参考图且保留框选区域叠加核对；旧布局无缓存需补截一次。同窗重截追加参考图并立即落盘原布局缓存，新建/改目标/另存名称在保存成功后建立关联；换窗口清空旧参考图和旧框选；缓存失败保留草稿并提示。画布 `RectCanvas` 缓存缩放底图并在 `paintEvent` 叠加五区框；编辑器不按图像尺寸 resize 或居中，画布直接按当前视口缩放。同名编辑直接覆盖，另存为已存在名称需确认；保存失败保留草稿，取消保护未保存修改。五区完整后启用保存，保存时直接校验五区齐全、坐标范围和截图目标；右下坐标允许到图片 width/height，极小拖动不覆盖旧框。
- 编辑布局先保存内容，后端确认切换再保存current_layout。删除当前布局先确认替代布局；失败不删除原记录。
- 模型/设备/布局切换重建相应组件并重置牌局。控制设置有白名单，子进程只改内存，不写YAML。
- BASE_DIR是可写运行目录，RESOURCE_DIR负责冻结资源/_internal解析；首次冻结运行复制配置到可写目录。
- UI增量更新计数/历史；出牌标签保留布局归属仅切可见性。depleted/count动态属性更新需unpolish/polish。
- panel_arrangement/PANEL_ARRANGEMENT为纯UI偏好，缺省vertical，可选horizontal；基本设置“界面排列”切换上下/左右长条，原子保存后只重排同一对QFrame，不重启推理或清牌局。两区同底色，无外框、无圆角、无区域标题；PlayedCardsPanel的arrangement动态属性控制单边分隔线，上下用横线、左右用竖线，隐藏出牌区时同时隐藏线；出牌行简称上/本/下并靠左，完整历史可悬停查看。上下默认宽495逻辑像素（原550缩10%），左右默认900且两区始终等宽（相同最小宽和1:1伸缩）；左右模式缩减内边距/行距并将最小高度下限降到80，内容最小高度仍优先，实际最小尺寸受字体/DPI影响；显式切换时收拢；首显允许收拢，并在标题栏子QTimer回调中待原生布局生效后补算一次（_initial_size_pending先清再resize），不保留创建期间的临时高度；后续重显及置顶仍保留用户尺寸。布局二级配置用palette(window)/palette(mid)，不再蓝色底纹。
- 标题栏三个操作统一使用ui/theme/icons.py按主题绘制的细线图标；ui/controllers/layout_status.py仅压缩展示文案到最多六字，不改变业务状态。ui/widgets/title_bar.py在耗时后显示更小字号的短状态，悬停显示完整说明；正常布局提示不占底行且只刷新标题栏；完整诊断backpressure暂缓仅在标题栏显示“诊断暂缓”，悬停完整原因，不受show_layout_status影响，恢复后回显布局提示；故障、诊断暂停和日志错误也只在顶部显示，优先级为识别故障/错误→持久诊断告警→诊断暂缓→普通布局；悬停详情包含并存告警。完全不创建QStatusBar，并拦截StatusTip事件防止Qt隐式创建；顶部“重启”仅failed时显示，状态变化不计算窗口尺寸。空间不足时标题文字省略，不挤占原生窗口按钮。
- 主窗口设置、暂停/继续、重置图标与运行标题显示在Windows原生标题栏同一行左侧；Qt 6.9+扩展客户区中，CardUI自身及central_widget都关闭WA_ContentsMarginsRespectsSafeArea，避免主窗口把整行再次下推。右侧按钮避让读取DWM物理宽度并按devicePixelRatioF转换；子QTimer在显示/缩放后刷新，不轮询。首次可见在延迟回调中收拢一次；后续重显只按需增高，保留用户尺寸。已撤回无效的底层QWindow标志切换。ui/widgets/title_bar.py的clip_native_title_overlay只裁剪本窗口的_q_titlebar子窗口，让Qt标题叠加层仅显示右侧系统按钮，隐藏左侧默认图标/重复文字；显示、缩放和切换屏幕后重新设置，依赖Qt 6.10/6.11的Windows标题层实现。窗口名称固定Han记牌器，运行状态/耗时只交由MainTitleBar显示，保留系统最小化/最大化/关闭提示。NoTitleBarBackgroundHint固定为False，让右侧Qt标题叠加层先绘制不透明主题底色后再画悬停高亮，避免深色半透明白色悬停合成白块；左侧默认内容仍由原有裁剪隐藏，不切换其他底层QWindow标志。右侧系统窗口控制按钮及窗口缩放仍由Windows处理。赞赏页仅在配置大厅赞赏支持页展示，顶部标题栏不放赞赏按钮。关于页采用顶部标题+版本标签、分隔线、两字首行缩进简介（含欢迎反馈说明，不含“不是作弊/外挂”字样）及圆角信息卡片排版，卡片内依次提供GitHub上docs/使用说明.md入口、项目主页、mailto:3556988585@qq.com联系链接和QQ群1140626900；更新项目地址/联系方式时同步使用说明。
- 窗口置顶仅标志变化时设置并保留几何，不反复adjustSize；普通窗口重显后先QWindow.resize恢复Qt逻辑尺寸，再setPosition恢复位置，避免150%缩放下边框换算漂移1像素；最大化/最小化仍用序列化状态。YOLO 实时预览窗（ScreenshotPreviewDialog）与主窗口同步跟随always_on_top，打开配置大厅期间一并临时取消置顶，关闭大厅后同步恢复置顶并保留原位置尺寸。配置大厅（LauncherWindow）为非模态独立窗口（parent=None，不置顶），打开期间主窗口仍可自由拖动，期间调整置顶开关实时保存但延后至关闭大厅生效；在页内布局工作台（LayoutEditorWorkspace）开启「边玩边采图」悬浮条（FloatingCaptureBar）时统一隐藏其他可见应用窗口（含悬浮记牌器与配置中心），结束后恢复；关闭主窗口时若仅开着配置大厅则一并关闭，若页内布局编辑器有未保存修改则先确认并允许拦截退出。配置大厅打开时后台检测继续，关闭不发送touch_time、不重启已运行定时器；保留手动暂停、busy及后端故障保护。
- 截图下沉/恢复统一Qt逻辑坐标，防止重入，失败也恢复。延迟定时器随窗口销毁。show_layout_status仅隐藏正常提示，故障和恢复按钮始终可见。

## 8. 图像、计时与模型

- 原图完整性：regions=None时必须把完整截图交给模型，仅letterbox等比补边，不按模型比例裁切。ScreenCapture在per-monitor线程DPI上下文内优先PrintWindow完整渲染（采用8×8稀疏中心非黑探针判断黑屏，按窗口标题去重“没找到窗口”日志）；失败/黑输出才桌面GetDC(0)+BitBlt回退（需完整可见无遮挡），最小化返回未知而非小位图，结束恢复原DPI。预览按contentsRect完整等比显示，标题标实际原图/拼图、像素及桌面回退（解码失败标“截图读取失败”）；切换确认或当前无帧清除旧图，旧代次不得清新图。截图与预览应以受控遮挡/四角测试和用户实际窗口验证，不冒充所有游戏渲染或完整实战验收。

- full_diagnostics/FULL_DIAGNOSTICS缺省false，经设置回执/原子保存启用。run_controller_loop注入DiagnosticRecorder，GameController单独使用默认不落诊断文件；进程退出finally有界收尾。
- core/diagnostics/recorder.py只在完整诊断开启时建立一个后台线程；主识别线程先预留预算、复制RGB图和CPU结果/状态再提交。每次模型调用输入必须在调用前冻结，不能把复用画布、GPU张量或Qt对象入队；异常模型调用同样留证。
- 帧数上限8（含正在写的一帧），待保存RGB+JSON预算64MiB，单帧JSON256KiB；后台编码、绘制标注、SHA、配额清理（队列直接携带整型frame_id，写盘线程不重复解析JSON）。队列/总内存压力进入backpressure跳过采样，降到最多4帧且有足够字节后自动恢复；区间由后台写入events.jsonl，缺帧使complete为false；缺帧段数满128触发暂停时即时发通知并记日常日志。写盘故障排空队列期间跳过配额变更以保留原始病因；单帧过大/容量/写入错误仍暂停并报告，不能阻塞或改变识别业务，也不能隐性丢帧称完整。`core/diagnostics/state.py` 只读原因解释按 `opening_trigger` 与当前阶段区分，记牌期与仅手牌模式不再误报底牌未知/暂停。
- core/diagnostics/storage.py负责diagnostics/session_*/的manifest/逐帧证据/索引，按waiting/game_XXXX分局；diagnostic_disk_gib/DIAGNOSTIC_DISK_GIB为持久化GiB总额度，缺省1.0、0.1–1024且最多两位小数。只清已封口旧会话及当前会话已封口旧局，保护当前局/未封口/未知目录；日常logs/runtime.jsonl只记关键状态/错误，10MiB×5轮转。两目录均gitignore。
- 诊断局/会话标记及帧目录原子替换遇Windows错误5/32/33时，只在保存线程最多6次、累计770ms有界重试；不重复写帧或索引、不延长主线程关闭等待。持续失败仍暂停并保留原因，其他错误立即报告。真实Windows读锁及暂态/持续故障分别回归；不能从WinError5推定具体占用进程。
- diagnostic_status含当前预算、待写字节与跳过数；独立Response状态diagnostic携带diagnostic_status，不回执或解锁检测；异步状态含单调时间戳，UI拒绝旧通知。暂停警告不随show_layout_status隐藏，后台实际状态不能与保存的开关混淆。
- 详见[诊断记录](docs/诊断记录.md)。关闭最多等待250ms，退出最多1秒；超时不宣称完整；暂未实现一键导出/自动回放；会话跨多局但每局独立子目录，冻结round_id随帧保存；开局边界最多128条元数据按帧序由写线程处理，即使跳过全部图帧也建局标记。GameController._sync_diagnostic_round只观察业务状态转换，不改Tracker规则。清理按所设总额度触发，记录retention_cleanup和pruned_rounds，清理后complete为false。额度改变只在后台下次检查执行；已暂停需关闭重开。
- 已移除同步图片保存模块及其构造参数、开关、白名单与旧YAML键；YoloInferencer只推理，Tracker只记牌。已有本地历史图片不自动删除。
- 有模型旁置配置时，原图/拼图与静态导出统一使用配置(H,W)，预测rect=False；首帧前只初始化后端核对实际绑定和步长，不额外跑整图。CPU优先ONNX、CUDA优先TensorRT FP16，再回退同尺寸PT。core/vision/model_export_cache.py在原PT同目录生成同名.onnx/.engine及独立.meta.json，按PT内容SHA、尺寸、静态batch=1、精度、环境与设备校验；不信任旧同名文件，目录内短期工作区导出并验证后原子替换，原PT不改。根model_cache已按用户要求删除，不搬迁、不再创建；目录不可写回退同尺寸PT。配置/哈希/导出仅在模型加载时处理，不入逐帧路径。缺旁置文件旧模型才保留原动态请求/旧静态兼容行为。
- yolo_ms含本轮全部Ultralytics调用及内部前后处理/回退，GPU同步；主进程整轮另含截图/队列/轮询，子进程performance也不等于物理显示延迟。
- ONNX加载前比较Python包装/原生库主次修订版本，混装则明确回退PT；不只相信安装记录。requirements锁定ORT1.26.0、onnx1.21.0和onnxslim0.1.94。导出显式simplify=False，应用再单独用已安装的onnxslim简化ONNX、保留元数据并校验；避免Ultralytics按CUDA是否可用自动叠装onnxruntime-gpu。缺导出依赖不自动安装，回退PT。导出校验格式version=3。
- 权重仅在yolo/weights/<目录>/best.pt，新模型同目录必须提供model_config.yaml（模板yolo/model_config.example.yaml）；model描述不决定n/s结构，实际网络来自PT。训练仓库hey-three/yolo-for-han-card-tracker。一个模型混合原图与两阶段图，尺寸以真实训练批次为准（960×608为30:19，不是严格8:5），按牌局先划分，未启动训练或承诺200ms。

## 9. 验证与提交边界

- 版本号单一真源为config/version.py（APP_VERSION/APP_VERSION_TAG，当前v0.5.3），采用标准三段语义化版本vMAJOR.MINOR.PATCH，供打包脚本与界面关于页共用；后续发布仅维护main分支与小写vX.Y.Z标签，不新建版本号分支。
- Windows发布由scripts/build_release.py及scripts/packaging/han_tracker.spec生成，CPU与CPU/GPU必须使用不同PyTorch轮子。CPU运行钩子在导入配置前声明CPU_ONLY_BUILD，设备仅CPU且拒绝cuda；CPU/GPU保留两种选择。冻结入口先freeze_support再导入Qt并处理windowed空标准流。环境和产物均在artifacts/并忽略Git；发布使用独立默认配置，关闭诊断/预览并选原图，不复制个人配置/诊断/日志/模型机器缓存。需实际冻结EXE验证Qt资源、Worker与spawn模型调用，再上传两包及SHA256。
- 预览标签统一上/下/本/底/手，默认495逻辑像素。自动底牌框必须原样显示bottom_region实际判断边界，空区也显示；只有尚未定位手牌保留search:示意，不得再用宽泛底牌示意替代真实范围。拼图按实际Plan标裁片名称。
- core/vision/detection_filter.py在原图坐标恢复后、区域解析前统一过滤同位置候选：IoU≥0.65通常取最高置信度，同分保留先出现者；J与大小王同位置或符合竖排内嵌字母几何时优先大小王，不额外增加大小王置信度门槛。不同位置相同点数保留。拼图异类完整候选保留到统一过滤器，不再仅因类别冲突回退；紧贴内部切口线的残片在还原阶段直接忽略，不能拿残片高分替代完整牌也不整帧作废。原始调用证据保留；final_boxes为过滤后结果，visual_filter记录duplicate_detections_resolved、策略与移除项，visual_filter_ms包含于布局阶段。不钳制剩余计数，不恢复本家出牌补扣。

- 回归：python -X faulthandler -B -m unittest discover -s tests -v；doctest见排查文档。常规测试不加载真实模型，Qt offscreen；配置测试仅tests/.tmp，主动销毁窗口/DeferredDelete防跨测试遗留事件。原生窗口、截图和DPI测试另以windows平台执行。
- 模型、真实截图、GPU/静态后端、打包与Android需分别验收；不要把单测、真实spawn测试或静态图调用说成完整实战。依赖锁定环境与既有本机验证环境不同。
- 通常不提交个人配置与权重替换；需同步config/config.yaml或yolo/weights时应先取得用户明确授权。
- 诊断、日志、tmp参考图、tests/.tmp、games_images、布局参考图、本地编辑器及导出工作区/机器校验缓存仍不提交，也不因清理文档删除用户现有材料。二维码使用原images/QR.png，README直接展示并保留SUPPORT.md入口。
- 保留诊断按局目录、可配置磁盘额度及8帧/64MiB内存与压力自动恢复。本家出牌补扣仍已撤回，首扣缺张原因保持待查。
- 模型导出在所选PT同目录，加载提示独立于busy与请求回执。InferenceWorker.is_loading_model/model_loading_changed只服务提示，启动及所有模型/设备请求完成前保持；普通布局提示开关不隐藏加载，故障优先。
