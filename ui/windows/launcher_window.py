# -*- coding: utf-8 -*-
"""现代化桌面配置大厅与控制中心窗口。

采用 Fluent 风格侧边栏 + 卡片流布局，整合新手首次引导、卡片式布局管理、
常规设置、高级诊断、赞赏支持与关于页面，并在启动阶段同步展示后台 YOLO 模型
预加载进度，支持「下次跳过大厅直接记牌」偏好。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QPixmap, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config.app_config import AppConfig, ConfigStore, PLACEHOLDER_LAYOUT_NAME
from config.options import (
    CONFIDENCE_OPTIONS,
    CONFIDENCE_TEXT_OPTIONS,
    DEVICE_OPTIONS,
    FRAME_LENGTH_TEXT_OPTIONS,
    INTERVAL_TEXT_OPTIONS,
    LAYOUT_REFERENCE_LIMIT_OPTIONS,
    LAYOUT_REFERENCE_LIMIT_TEXT_OPTIONS,
    MANUAL_INFERENCE_OPTIONS,
    OPENING_TRIGGER_OPTIONS,
    PANEL_ARRANGEMENT_OPTIONS,
    RESET_TIME_OPTIONS,
    RESET_TIME_TEXT_OPTIONS,
    nearest_numeric_index,
)
import config.settings as settings
from config.version import APP_VERSION_TAG
from ui.theme.icons import line_icon
from ui.theme.tokens import ThemeTokens, build_launcher_stylesheet, resolve_theme_tokens
from ui.widgets.fluent_controls import (
    BrandMarkWidget,
    FluentComboBox,
    FluentDoubleStepper,
    LayoutPresetCard,
    SegmentedControl,
    SettingsCard,
    SidebarNavButton,
    StatusBadge,
)
from ui.widgets.layout_workspace import LayoutEditorWorkspace
from ui.widgets.responsive_image import ResponsiveImageLabel
from ui.widgets.switch_control import SwitchControl

if TYPE_CHECKING:
    from ui.windows.tracker_window import CardUI

_PAGE_META: tuple[tuple[str, str, str], ...] = (
    ("开始与布局", "home", "开始与布局"),
    ("常规设置", "sliders", "常规设置"),
    ("高级与诊断", "tune", "高级与诊断"),
    ("赞赏支持", "heart", "赞赏支持"),
    ("关于软件", "info", "关于软件"),
)


class LauncherWindow(QWidget):
    """Han 记牌器现代化配置大厅与设置控制中心。

    Attributes:
        start_tracking_requested: 用户点击「开始记牌」或「返回记牌器」时发射。
        launcher_hidden: 配置大厅隐藏（返回主悬浮窗）时发射。
        launcher_exit_requested: 用户在尚未进入记牌器前直接关闭大厅时发射。
    """

    start_tracking_requested = Signal()
    launcher_hidden = Signal()
    launcher_exit_requested = Signal()

    def __init__(
        self,
        owner: CardUI,
        parent: QWidget | None = None,
        *,
        config_store: ConfigStore | None = None,
    ) -> None:
        """创建配置大厅并绑定主窗口设置回调与后台服务状态。

        Args:
            owner: 关联的主记牌器窗口实例。
            parent: 可选父控件，默认独立顶层窗口。
            config_store: 可选配置管家；省略时沿用 ``owner.config_store``。
        """
        super().__init__(parent)
        self._owner = owner
        self._config_store: ConfigStore = config_store if config_store is not None else owner.config_store
        self._tokens: ThemeTokens = resolve_theme_tokens(self)
        self._applying_theme = False
        self._first_show = True
        self._tracking_active = False
        self._layout_filter = 0  # 0 全部, 1 手动框选, 2 自动布局
        self._nav_buttons: list[SidebarNavButton] = []
        self._last_layout_cards_signature: object = None
        self._copy_qq_timer = QTimer(self)
        self._copy_qq_timer.setSingleShot(True)
        self._copy_qq_timer.timeout.connect(self._reset_copy_qq_label)

        self.setObjectName("LauncherWindow")
        self.setWindowTitle(f"Han 记牌器 {APP_VERSION_TAG} · 配置中心")
        self.setMinimumSize(760, 520)
        self.resize(880, 620)

        self._build_ui()
        self._bind_mirrored_controls()
        self._apply_theme()
        self.refresh_from_settings()
        self.update_worker_status(owner.worker.state, owner.worker.is_loading_model)

    @property
    def _config(self) -> AppConfig:
        """返回配置管家中的最新不可变配置快照。"""
        return self._config_store.current

    def _build_ui(self) -> None:
        """搭建顶层堆栈：常规浏览壳（侧边栏 + 右侧三段式）与内置专注布局编辑工作台。"""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.root_stack = QStackedWidget(self)
        outer.addWidget(self.root_stack, 1)

        # 视图 0：常规配置中心浏览壳
        self.main_shell = QWidget(self.root_stack)
        root = QHBoxLayout(self.main_shell)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 左侧导航栏
        self.sidebar = QFrame(self.main_shell)
        self.sidebar.setObjectName("LauncherSidebar")
        self.sidebar.setFixedWidth(200)
        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(14, 18, 14, 14)
        side_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 4, 8)
        brand_row.setSpacing(10)
        self.brand_mark = BrandMarkWidget(self._tokens.accent, self.sidebar)
        brand_row.addWidget(self.brand_mark)

        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(2)
        self.lbl_brand = QLabel("Han 记牌器", self.sidebar)
        self.lbl_brand.setObjectName("LauncherBrandTitle")
        brand_text.addWidget(self.lbl_brand)
        self.lbl_version_pill = QLabel(APP_VERSION_TAG, self.sidebar)
        self.lbl_version_pill.setObjectName("LauncherVersionPill")
        self.lbl_version_pill.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        brand_text.addWidget(self.lbl_version_pill)
        brand_row.addLayout(brand_text, 1)
        side_layout.addLayout(brand_row)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for index, (label, icon_name, _) in enumerate(_PAGE_META):
            btn = SidebarNavButton(label, icon_name, self.sidebar)
            self.nav_group.addButton(btn, index)
            side_layout.addWidget(btn)
            self._nav_buttons.append(btn)
        self._nav_buttons[0].setChecked(True)
        self.nav_group.idClicked.connect(self._switch_page)

        side_layout.addStretch(1)

        # 左下角后台推理引擎预热状态卡片
        self.sidebar_status_card = QFrame(self.sidebar)
        self.sidebar_status_card.setObjectName("SidebarStatusCard")
        status_layout = QVBoxLayout(self.sidebar_status_card)
        status_layout.setContentsMargins(12, 10, 12, 10)
        status_layout.setSpacing(6)

        self.engine_badge = StatusBadge("正在加载模型…", "warning", self.sidebar_status_card)
        status_layout.addWidget(self.engine_badge)

        self.lbl_engine_hint = QLabel(
            f"当前模型：{self._config.yolo_model_name or '未选择'}",
            self.sidebar_status_card,
        )
        self.lbl_engine_hint.setObjectName("SettingRowDesc")
        self.lbl_engine_hint.setWordWrap(True)
        status_layout.addWidget(self.lbl_engine_hint)

        self.btn_restart_worker = QPushButton("重启识别服务", self.sidebar_status_card)
        self.btn_restart_worker.setObjectName("GhostButton")
        self.btn_restart_worker.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restart_worker.clicked.connect(self._owner.on_restart_clicked)
        self.btn_restart_worker.hide()
        status_layout.addWidget(self.btn_restart_worker)
        side_layout.addWidget(self.sidebar_status_card)

        root.addWidget(self.sidebar)

        # 右侧主内容区（页头 + 滚动堆栈 + 固定底部操作栏）
        right_panel = QWidget(self.main_shell)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.header_frame = QFrame(right_panel)
        self.header_frame.setObjectName("LauncherHeader")
        header_layout = QHBoxLayout(self.header_frame)
        header_layout.setContentsMargins(26, 14, 26, 12)
        header_layout.setSpacing(12)
        self.lbl_page_title = QLabel(_PAGE_META[0][2], self.header_frame)
        self.lbl_page_title.setObjectName("LauncherPageTitle")
        header_layout.addWidget(self.lbl_page_title)
        header_layout.addStretch(1)

        self.btn_new_layout = QPushButton(" 新建布局", self.header_frame)
        self.btn_new_layout.setObjectName("PrimaryButton")
        self.btn_new_layout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new_layout.setIconSize(QSize(14, 14))
        self.btn_new_layout.setToolTip("在当前窗口内新建手动框选或自动布局")
        self.btn_new_layout.clicked.connect(lambda: self.open_layout_workspace("manual", None))
        header_layout.addWidget(self.btn_new_layout)
        right_layout.addWidget(self.header_frame)

        self.page_stack = QStackedWidget(right_panel)
        self.page_stack.addWidget(self._wrap_scroll(self._build_home_page()))
        self.page_stack.addWidget(self._wrap_scroll(self._build_general_page()))
        self.page_stack.addWidget(self._wrap_scroll(self._build_advanced_page()))
        self.page_stack.addWidget(self._build_donation_page())
        self.page_stack.addWidget(self._wrap_scroll(self._build_about_page()))
        right_layout.addWidget(self.page_stack, 1)

        # 底部固定主操作栏
        self.footer_frame = QFrame(right_panel)
        self.footer_frame.setObjectName("LauncherFooter")
        footer_layout = QHBoxLayout(self.footer_frame)
        footer_layout.setContentsMargins(24, 12, 24, 12)
        footer_layout.setSpacing(12)

        self.switch_skip_footer = SwitchControl("下次跳过配置大厅", self.footer_frame)
        self.switch_skip_footer.setObjectName("SkipLauncherFooterSwitch")
        footer_layout.addWidget(self.switch_skip_footer)

        lbl_skip = QLabel("下次启动直接开始记牌（跳过此页）", self.footer_frame)
        lbl_skip.setObjectName("FooterSkipLabel")
        lbl_skip.setToolTip("仅在已创建有效布局时生效；若尚未新建布局，启动时仍会自动进入此页引导。")
        footer_layout.addWidget(lbl_skip)
        footer_layout.addStretch(1)

        self.btn_start_tracking = QPushButton("  开始记牌", self.footer_frame)
        self.btn_start_tracking.setObjectName("PrimaryButton")
        self.btn_start_tracking.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start_tracking.setIconSize(QSize(15, 15))
        self.btn_start_tracking.setMinimumWidth(148)
        self.btn_start_tracking.clicked.connect(self._on_primary_action_clicked)
        footer_layout.addWidget(self.btn_start_tracking)

        right_layout.addWidget(self.footer_frame)
        root.addWidget(right_panel, 1)
        self.root_stack.addWidget(self.main_shell)

        # 视图 1：页内二级专注布局编辑工作台（进入时自动隐藏左侧栏，整窗供画布使用）
        self.layout_workspace = LayoutEditorWorkspace(
            config_store=self._config_store,
            parent=self.root_stack,
        )
        self.layout_workspace.back_requested.connect(self._exit_layout_workspace)
        self.layout_workspace.manual_saved.connect(self._on_workspace_manual_saved)
        self.layout_workspace.auto_saved.connect(self._on_workspace_auto_saved)
        self.root_stack.addWidget(self.layout_workspace)

    @staticmethod
    def _bind_mirror_segments(
        controls: Sequence[SegmentedControl],
        callback: Callable[[int], None],
    ) -> None:
        """绑定成对分段控件：任意一处切换时静默同步镜像端并派发一次回调。

        Args:
            controls: 互为镜像的分段选择器序列。
            callback: 实际执行设置变更的槽函数。
        """
        def _on_changed(index: int) -> None:
            for ctrl in controls:
                ctrl.set_current_index_silently(index)
            callback(index)

        for ctrl in controls:
            ctrl.index_changed.connect(_on_changed)

    @staticmethod
    def _bind_mirror_switches(
        controls: Sequence[SwitchControl],
        callback: Callable[[int], None],
    ) -> None:
        """绑定成对滑动开关：任意一处切换时静默同步镜像端并派发一次回调。

        Args:
            controls: 互为镜像的滑动开关序列。
            callback: 实际执行设置变更的槽函数。
        """
        def _on_changed(value: int) -> None:
            if value not in (0, 1):
                return
            enabled = bool(value)
            for ctrl in controls:
                ctrl.set_checked_silently(enabled)
            callback(value)

        for ctrl in controls:
            ctrl.value_changed.connect(_on_changed)

    def _bind_mirrored_controls(self) -> None:
        """统一连接跨页面镜像控件组，消除多处手工双向同步。"""
        self._trigger_mirrors = (self.seg_home_trigger, self.seg_general_trigger)
        self._skip_mirrors = (self.switch_skip_footer, self.switch_skip_general)
        self._bind_mirror_segments(self._trigger_mirrors, self._owner.on_opening_trigger_changed)
        self._bind_mirror_switches(self._skip_mirrors, self._owner.on_skip_launcher_changed)

    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        """把内容页包进无边框自适应滚动区，避免较矮或高缩放屏幕压扁控件。

        Args:
            content: 页面内容容器。

        Returns:
            已配置好的 ``QScrollArea``。
        """
        content.setObjectName("LauncherScrollContent")
        area = QScrollArea(self)
        area.setObjectName("LauncherScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(content)
        return area

    def _build_home_page(self) -> QWidget:
        """构建首页「开始与布局」：新手引导横幅 + 卡片式布局列表 + 快捷参数。"""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 18, 26, 22)
        layout.setSpacing(16)

        # 新手首次配置引导横幅（仅无有效布局时显示）
        self.onboarding_banner = QFrame(page)
        self.onboarding_banner.setObjectName("OnboardingBanner")
        banner_layout = QHBoxLayout(self.onboarding_banner)
        banner_layout.setContentsMargins(16, 14, 16, 14)
        banner_layout.setSpacing(14)

        banner_text = QVBoxLayout()
        banner_text.setSpacing(4)
        lbl_ob_title = QLabel("欢迎使用 Han 记牌器 · 3 步完成首次配置", self.onboarding_banner)
        lbl_ob_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        lbl_ob_desc = QLabel(
            "① 先打开你的斗地主游戏窗口  →  ② 点击右上角「新建布局」框选五区或绑定自动布局  →  ③ 点击右下角「开始记牌」",
            self.onboarding_banner,
        )
        lbl_ob_desc.setObjectName("SettingRowDesc")
        lbl_ob_desc.setWordWrap(True)
        banner_text.addWidget(lbl_ob_title)
        banner_text.addWidget(lbl_ob_desc)
        banner_layout.addLayout(banner_text, 1)

        self.btn_onboarding_new = QPushButton("立即新建布局", self.onboarding_banner)
        self.btn_onboarding_new.setObjectName("PrimaryButton")
        self.btn_onboarding_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_onboarding_new.clicked.connect(lambda: self.open_layout_workspace("manual", None))
        banner_layout.addWidget(self.btn_onboarding_new, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.onboarding_banner)

        # 布局筛选工具栏（页头右侧统一放置「+ 新建布局」，此处保持清爽留白）
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        self.seg_layout_filter = SegmentedControl(["全部", "手动框选", "自动布局"], page)
        self.seg_layout_filter.index_changed.connect(self._on_filter_changed)
        toolbar.addWidget(self.seg_layout_filter)
        toolbar.addStretch(1)

        lbl_filter_hint = QLabel("点击卡片切换 · 点右侧图标页内编辑", page)
        lbl_filter_hint.setObjectName("SettingRowDesc")
        toolbar.addWidget(lbl_filter_hint)
        layout.addLayout(toolbar)

        # 卡片式布局列表容器
        self.layout_cards_host = QWidget(page)
        self.layout_cards_layout = QVBoxLayout(self.layout_cards_host)
        self.layout_cards_layout.setContentsMargins(0, 0, 0, 0)
        self.layout_cards_layout.setSpacing(10)
        layout.addWidget(self.layout_cards_host)

        # 首页快捷识别参数卡片
        quick_card = SettingsCard("快速识别参数", page)
        self.seg_home_inference = SegmentedControl(
            [label for _, label in MANUAL_INFERENCE_OPTIONS], quick_card,
        )
        self.seg_home_inference.index_changed.connect(self._owner.on_manual_inference_changed)
        quick_card.add_setting_row(
            "手动检测方式",
            "拼图检测会放大手牌与出牌区，推荐开启；自动布局始终使用整图检测",
            self.seg_home_inference,
        )

        self.seg_home_trigger = SegmentedControl(
            [label for _, label in OPENING_TRIGGER_OPTIONS], quick_card,
        )
        quick_card.add_setting_row(
            "开局触发方式",
            "仅底牌：底牌出现即开局并扣手牌；仅手牌：无视底牌，手牌稳定直接扣除并自动补扣增牌",
            self.seg_home_trigger,
        )
        layout.addWidget(quick_card)
        layout.addStretch(1)
        return page

    def _build_general_page(self) -> QWidget:
        """构建「常规设置」页：推理与开局 + 悬浮窗外观 + 启动行为。"""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 18, 26, 22)
        layout.setSpacing(16)

        infer_card = SettingsCard("识别与模型", page)
        self.seg_general_trigger = SegmentedControl(
            [label for _, label in OPENING_TRIGGER_OPTIONS], infer_card,
        )
        infer_card.add_setting_row(
            "开局触发",
            "仅底牌适合标准斗地主；底牌过小难识别时切换“仅手牌”",
            self.seg_general_trigger,
        )

        self.combo_model = FluentComboBox(
            infer_card,
            on_before_popup=self._refresh_model_combo,
        )
        self.combo_model.setFixedWidth(132)
        self.combo_model.addItems(self._config_store.available_models())
        self.combo_model.currentIndexChanged.connect(self._on_model_combo_changed)
        infer_card.add_setting_row(
            "YOLO 模型",
            "选择 yolo/weights/ 下的模型目录，更强模型准确率更高但耗时略增",
            self.combo_model,
        )

        device_labels = (
            [DEVICE_OPTIONS[0][1]]
            if self._config_store.cpu_only_build
            else [label for _, label in DEVICE_OPTIONS]
        )
        self.seg_device = SegmentedControl(device_labels, infer_card)
        self.seg_device.index_changed.connect(self._owner.on_device_changed)
        infer_card.add_setting_row(
            "推理设备",
            "有兼容 CUDA 的 NVIDIA 显卡可选 GPU；无独立显卡选 CPU",
            self.seg_device,
        )
        layout.addWidget(infer_card)

        appearance_card = SettingsCard("悬浮窗外观", page)
        self.seg_arrangement = SegmentedControl(
            [label for _, label in PANEL_ARRANGEMENT_OPTIONS], appearance_card,
        )
        self.seg_arrangement.index_changed.connect(self._owner.on_panel_arrangement_changed)
        appearance_card.add_setting_row(
            "界面排列",
            "切换剩余牌数与出牌记录的上下/左右排布，切换不会清空当前牌局",
            self.seg_arrangement,
        )

        self.switch_topmost = SwitchControl("窗口置顶", appearance_card)
        self.switch_topmost.value_changed.connect(self._owner.on_always_on_top_changed)
        appearance_card.add_setting_row(
            "窗口置顶",
            "记牌器悬浮条与实时预览窗保持显示在游戏窗口最上方",
            self.switch_topmost,
        )

        self.switch_played = SwitchControl("显示出牌记录", appearance_card)
        self.switch_played.value_changed.connect(self._owner.on_show_played_cards_changed)
        appearance_card.add_setting_row(
            "显示出牌记录",
            "展示上家、本家、下家已确认打出的完整出牌历史",
            self.switch_played,
        )

        self.switch_status = SwitchControl("显示状态提示", appearance_card)
        self.switch_status.value_changed.connect(self._owner.on_show_layout_status_changed)
        appearance_card.add_setting_row(
            "显示状态提示",
            "在标题栏展示当前识别状态短文案（关闭后故障告警仍会显示）",
            self.switch_status,
        )

        self.switch_timing = SwitchControl("显示识别耗时", appearance_card)
        self.switch_timing.value_changed.connect(self._owner.on_show_timing_changed)
        appearance_card.add_setting_row(
            "显示识别耗时",
            "在标题栏显示单帧模型推理与整轮流程毫秒数",
            self.switch_timing,
        )
        layout.addWidget(appearance_card)

        startup_card = SettingsCard("启动行为", page)
        self.switch_skip_general = SwitchControl("跳过配置大厅", startup_card)
        startup_card.add_setting_row(
            "下次启动跳过配置大厅",
            "已有有效布局时，启动程序直接进入悬浮记牌器；随时可点左上角齿轮返回本页",
            self.switch_skip_general,
        )
        layout.addWidget(startup_card)

        layout.addStretch(1)
        return page

    def _build_advanced_page(self) -> QWidget:
        """构建「高级与诊断」页：精度与节拍 + 调试与诊断。"""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 18, 26, 22)
        layout.setSpacing(16)

        tuning_card = SettingsCard("识别精度与节拍", page)
        self.combo_confidence = FluentComboBox(tuning_card)
        self.combo_confidence.setFixedWidth(98)
        self.combo_confidence.addItems(list(CONFIDENCE_TEXT_OPTIONS))
        self.combo_confidence.currentIndexChanged.connect(self._owner.on_confidence_changed)
        tuning_card.add_setting_row(
            "识别置信度",
            "越低越不容易漏牌但可能误检，越高越严格；推荐 0.55～0.6",
            self.combo_confidence,
        )

        self.combo_interval = FluentComboBox(tuning_card)
        self.combo_interval.setFixedWidth(98)
        self.combo_interval.addItems(list(INTERVAL_TEXT_OPTIONS))
        self.combo_interval.currentIndexChanged.connect(self._owner.on_interval_changed)
        tuning_card.add_setting_row(
            "检测间隔",
            "期望抓帧节奏，单轮耗时超过间隔时会自动无缝接续下一帧",
            self.combo_interval,
        )

        self.combo_reset_time = FluentComboBox(tuning_card)
        self.combo_reset_time.setFixedWidth(98)
        self.combo_reset_time.addItems(list(RESET_TIME_TEXT_OPTIONS))
        self.combo_reset_time.currentIndexChanged.connect(self._owner.on_reset_time_changed)
        tuning_card.add_setting_row(
            "结束等待时长",
            "本家手牌清空持续满该时长与确认帧数后，自动重置记牌器迎接下一局",
            self.combo_reset_time,
        )

        self.combo_frame_length = FluentComboBox(tuning_card)
        self.combo_frame_length.setFixedWidth(98)
        self.combo_frame_length.addItems(list(FRAME_LENGTH_TEXT_OPTIONS))
        self.combo_frame_length.currentIndexChanged.connect(self._owner.on_frame_length_changed)
        tuning_card.add_setting_row(
            "确认帧数",
            "连续多少帧识别一致才确认开局、首扣或出牌，防止动画误检",
            self.combo_frame_length,
        )
        layout.addWidget(tuning_card)

        diag_card = SettingsCard("预览与排查诊断", page)
        self.switch_preview = SwitchControl("YOLO 实时预览", diag_card)
        self.switch_preview.value_changed.connect(self._owner.on_show_current_screenshot_changed)
        diag_card.add_setting_row(
            "YOLO 实时预览",
            "弹出独立小窗实时查看送给模型的原图或拼图画面，便于核对框选覆盖",
            self.switch_preview,
        )

        self.combo_ref_limit = FluentComboBox(diag_card)
        self.combo_ref_limit.setFixedWidth(98)
        self.combo_ref_limit.addItems(list(LAYOUT_REFERENCE_LIMIT_TEXT_OPTIONS))
        self.combo_ref_limit.currentIndexChanged.connect(self._owner.on_layout_reference_limit_changed)
        diag_card.add_setting_row(
            "布局参考图张数",
            "手动布局编辑器为每个布局本机保留的最新参考截图张数（5～15 张，默认 10 张）",
            self.combo_ref_limit,
        )

        self.switch_debug = SwitchControl("输出调试日志", diag_card)
        self.switch_debug.value_changed.connect(self._owner.on_debug_mode_changed)
        diag_card.add_setting_row(
            "输出调试日志",
            "在终端打印逐帧识别结果与流水线耗时（不影响磁盘截图保存）",
            self.switch_debug,
        )

        self.switch_diagnostics = SwitchControl("完整诊断", diag_card)
        self.switch_diagnostics.value_changed.connect(self._owner.on_full_diagnostics_changed)
        diag_card.add_setting_row(
            "完整诊断（排查问题时开启）",
            "按局保存原图与逐帧状态用于定位识别误差；日常使用建议关闭以节省性能",
            self.switch_diagnostics,
        )

        self.spin_diag_disk = FluentDoubleStepper(
            minimum=0.1,
            maximum=1024.0,
            decimals=2,
            step=0.5,
            suffix=" GiB",
            parent=diag_card,
        )
        self.spin_diag_disk.setFixedWidth(148)
        self.spin_diag_disk.editingFinished.connect(self._on_diag_disk_edited)
        diag_card.add_setting_row(
            "诊断磁盘上限",
            "诊断文件总额度（0.1～1024 GiB），超额自动清理已结束旧局",
            self.spin_diag_disk,
        )
        layout.addWidget(diag_card)

        layout.addStretch(1)
        return page

    def _build_donation_page(self) -> QWidget:
        """构建「赞赏支持」页：简洁居中卡片 + 高 DPI 清晰二维码。"""
        page = QWidget(self)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(26, 18, 26, 22)
        outer.setSpacing(12)

        card = SettingsCard("", page)
        card_body = QVBoxLayout()
        card_body.setContentsMargins(10, 8, 10, 8)
        card_body.setSpacing(0)

        image_path = os.path.join(settings.RESOURCE_DIR, "images", "QR.png")
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            qr_widget: QWidget = QLabel(f"无法加载赞赏图片：{image_path}", card)
            qr_widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
        else:
            qr_widget = ResponsiveImageLabel(pixmap, card)
            qr_widget.setObjectName("LauncherDonationQR")
            qr_widget.setMinimumHeight(260)
        card_body.addWidget(qr_widget, 1)

        wrapper = QWidget(card)
        wrapper.setLayout(card_body)
        card.add_body_widget(wrapper)
        outer.addWidget(card, 1)
        return page

    def _build_about_page(self) -> QWidget:
        """构建「关于软件」页：品牌介绍卡片 + 链接与 QQ 群一键复制。"""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 18, 26, 22)
        layout.setSpacing(16)

        hero = SettingsCard("", page)
        hero_widget = QWidget(hero)
        hero_layout = QVBoxLayout(hero_widget)
        hero_layout.setContentsMargins(0, 4, 0, 4)
        hero_layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.about_brand_mark = BrandMarkWidget(self._tokens.accent, hero_widget)
        top.addWidget(self.about_brand_mark)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        t_name = QLabel(f"Han 记牌器  {APP_VERSION_TAG}", hero_widget)
        t_name.setStyleSheet("font-size: 16px; font-weight: 700;")
        t_sub = QLabel("Windows 斗地主视觉记牌工具 · 非商业许可协议（商用需作者授权）", hero_widget)
        t_sub.setObjectName("SettingRowDesc")
        title_box.addWidget(t_name)
        title_box.addWidget(t_sub)
        top.addLayout(title_box, 1)
        hero_layout.addLayout(top)

        desc = QLabel(
            "基于 YOLO11 与 PySide6 的 Windows 桌面斗地主记牌助手，支持手动框选两阶段拼图与自动布局识别，"
            "帮助你专注牌局与复盘。使用过程中如遇任何问题或有改进建议，欢迎随时联系反馈！",
            hero_widget,
        )
        desc.setWordWrap(True)
        desc.setObjectName("SettingRowDesc")
        hero_layout.addWidget(desc)
        hero.add_body_widget(hero_widget)
        layout.addWidget(hero)

        links_card = SettingsCard("文档与反馈", page)
        project_url = "https://github.com/hey-three/han-card-tracker"
        guide_url = project_url + "/blob/main/docs/%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E.md"

        def make_link(text: str, href: str, object_name: str = "") -> QLabel:
            lbl = QLabel(f'<a href="{href}">{text}</a>', links_card)
            if object_name:
                lbl.setObjectName(object_name)
            lbl.setToolTip(href)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setOpenExternalLinks(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            return lbl

        links_card.add_setting_row(
            "使用说明", "查看安装步骤、框选技巧与常见问题解答",
            make_link("打开在线文档 →", guide_url, object_name="AboutUsageGuideLink"),
        )
        links_card.add_setting_row(
            "项目主页", "访问 GitHub 获取最新版本与更新记录",
            make_link("GitHub 仓库 →", project_url),
        )
        links_card.add_setting_row(
            "联系邮箱 / 商业授权", "反馈问题或咨询商业使用书面授权",
            make_link("3556988585@qq.com", "mailto:3556988585@qq.com"),
        )

        qq_row = QWidget(links_card)
        qq_box = QHBoxLayout(qq_row)
        qq_box.setContentsMargins(0, 0, 0, 0)
        qq_box.setSpacing(8)
        qq_num = QLabel("1140626900", qq_row)
        qq_num.setStyleSheet("font-weight: 600;")
        qq_box.addWidget(qq_num)
        self.btn_copy_qq = QPushButton(" 复制群号", qq_row)
        self.btn_copy_qq.setObjectName("GhostButton")
        self.btn_copy_qq.setIconSize(QSize(13, 13))
        self.btn_copy_qq.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_qq.clicked.connect(self._copy_qq_group)
        qq_box.addWidget(self.btn_copy_qq)
        links_card.add_setting_row("QQ 交流群", "欢迎加群交流使用心得与反馈识别样本", qq_row)

        layout.addWidget(links_card)
        layout.addStretch(1)
        return page

    def _copy_qq_group(self) -> None:
        """一键复制 QQ 交流群号并提供短暂成功提示（使用随窗口销毁的子定时器）。"""
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText("1140626900")
        self.btn_copy_qq.setText(" 已复制 ✓")
        self._copy_qq_timer.start(1800)

    def _reset_copy_qq_label(self) -> None:
        """恢复复制群号按钮的默认文字。"""
        if hasattr(self, "btn_copy_qq"):
            self.btn_copy_qq.setText(" 复制群号")

    def _refresh_model_combo(self) -> None:
        """展开模型下拉框前实时扫描权重目录，避免运行期增删模型导致下标错位。"""
        models = self._config_store.available_models()
        displayed = str(
            self._owner.settings_controller.value_for_display(
                "yolo_model_name",
                self._config.yolo_model_name,
            )
            or ""
        )
        current_items = [self.combo_model.itemText(i) for i in range(self.combo_model.count())]
        if current_items != models:
            self.combo_model.blockSignals(True)
            try:
                self.combo_model.clear()
                self.combo_model.addItems(models)
                idx = self.combo_model.findText(displayed)
                if idx >= 0:
                    self.combo_model.setCurrentIndex(idx)
            finally:
                self.combo_model.blockSignals(False)

    def _on_model_combo_changed(self, index: int) -> None:
        """按当前下拉项的实际模型名称提交切换，杜绝磁盘列表变化引发的错选。

        Args:
            index: 下拉框选中下标。
        """
        if index < 0 or index >= self.combo_model.count():
            return
        model_name = self.combo_model.itemText(index).strip()
        if model_name:
            self._owner.on_model_changed(model_name)

    def _apply_theme(self) -> None:
        """按当前系统明暗主题更新样式表、品牌徽章与所有矢量图标颜色。"""
        if self._applying_theme:
            return
        self._applying_theme = True
        try:
            self._tokens = resolve_theme_tokens(self)
            self.setStyleSheet(build_launcher_stylesheet(self._tokens))
            self.brand_mark.set_accent(self._tokens.accent)
            if hasattr(self, "about_brand_mark"):
                self.about_brand_mark.set_accent(self._tokens.accent)
            for btn in self._nav_buttons:
                btn.refresh_icon(self._tokens)
            self.engine_badge.apply_theme(self._tokens)
            accent = QColor(self._tokens.accent)
            self.btn_new_layout.setIcon(line_icon("plus", QColor("#FFFFFF")))
            self.btn_start_tracking.setIcon(line_icon("play", QColor("#FFFFFF")))
            if hasattr(self, "btn_copy_qq"):
                self.btn_copy_qq.setIcon(line_icon("copy", accent))
            if hasattr(self, "layout_workspace"):
                self.layout_workspace.apply_theme(self._tokens)
        finally:
            self._applying_theme = False

    def _switch_page(self, index: int) -> None:
        """切换右侧页面并更新页头标题、新建按钮可见性与侧边栏图标强调色。

        Args:
            index: 0～4 导航页索引。
        """
        if not 0 <= index < len(_PAGE_META):
            return
        self.page_stack.setCurrentIndex(index)
        _, _, title = _PAGE_META[index]
        self.lbl_page_title.setText(title)
        self.btn_new_layout.setVisible(index == 0)
        for btn in self._nav_buttons:
            btn.refresh_icon(self._tokens)

    def _on_filter_changed(self, index: int) -> None:
        """按全部/手动/自动筛选首页布局卡片。

        Args:
            index: 0 全部、1 手动框选、2 自动布局。
        """
        self._layout_filter = index
        self._rebuild_layout_cards()

    def _rebuild_layout_cards(self, selected_name: str | None = None) -> None:
        """根据当前已保存布局与筛选条件按需重建首页卡片列表；签名未变时跳过重建。

        Args:
            selected_name: 可选高亮布局名称；省略时优先采用最新在途切换目标。
        """
        active_name = selected_name or self._owner.displayed_layout_name
        usable = self._config_store.has_usable_layout()
        current_is_placeholder = active_name == PLACEHOLDER_LAYOUT_NAME
        self.onboarding_banner.setVisible((not usable) or current_is_placeholder)

        layout_snapshot = tuple(
            (name, "auto" if cfg.get("mode") == "auto" else "manual", str(cfg.get("window_title", "")))
            for name, cfg in self._config.window_layouts.items()
        )
        signature = (self._layout_filter, active_name, self._tokens.is_dark, layout_snapshot)
        if signature == self._last_layout_cards_signature:
            return
        self._last_layout_cards_signature = signature

        while self.layout_cards_layout.count():
            item = self.layout_cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        entries: list[tuple[str, dict]] = []
        for name, cfg in self._config.window_layouts.items():
            mode = "auto" if cfg.get("mode") == "auto" else "manual"
            if self._layout_filter == 1 and mode != "manual":
                continue
            if self._layout_filter == 2 and mode != "auto":
                continue
            entries.append((name, cfg))
        # 所有手动框选排在自动布局上方，同类型内部保持原创建顺序。
        entries.sort(key=lambda item: 1 if item[1].get("mode") == "auto" else 0)

        if not entries:
            empty_card = SettingsCard("", self.layout_cards_host)
            empty_lbl = QLabel("当前分类下还没有已保存的布局，点击上方按钮即可新建。", empty_card)
            empty_lbl.setObjectName("SettingRowDesc")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_lbl.setContentsMargins(12, 18, 12, 18)
            empty_card.add_body_widget(empty_lbl)
            self.layout_cards_layout.addWidget(empty_card)
            return

        for name, cfg in entries:
            mode = "auto" if cfg.get("mode") == "auto" else "manual"
            card = LayoutPresetCard(
                name=name,
                mode=mode,
                window_title=str(cfg.get("window_title", "")),
                is_selected=(name == active_name),
                tokens=self._tokens,
                is_placeholder=(name == PLACEHOLDER_LAYOUT_NAME),
                parent=self.layout_cards_host,
            )
            card.selected.connect(self._on_layout_card_selected)
            card.edit_clicked.connect(self._on_layout_card_edit)
            card.delete_clicked.connect(self._on_layout_card_delete)
            self.layout_cards_layout.addWidget(card)

    def _on_layout_card_selected(self, layout_name: str) -> None:
        """点击布局卡片后提交切换并刷新界面状态。

        Args:
            layout_name: 被选中的布局名。
        """
        if layout_name != self._owner.displayed_layout_name:
            self._owner.on_layout_changed(layout_name)

    def _on_layout_card_edit(self, layout_name: str) -> None:
        """按布局类型打开对应的手动或自动布局编辑器。

        Args:
            layout_name: 待编辑布局名称。
        """
        cfg = self._config.window_layouts.get(layout_name, {})
        mode = "auto" if cfg.get("mode") == "auto" else "manual"
        self.open_layout_workspace(mode, layout_name)

    def _on_layout_card_delete(self, layout_name: str) -> None:
        """确认后删除指定布局。

        Args:
            layout_name: 待删除布局名称。
        """
        if len(self._config.window_layouts) <= 1:
            QMessageBox.warning(self, "无法删除", "至少需要保留一个布局配置。")
            return
        confirm = QMessageBox.question(
            self,
            "确认删除",
            f"确定删除布局“{layout_name}”吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self._owner.on_layout_delete_clicked(self, layout_name)

    @property
    def is_editing_layout(self) -> bool:
        """返回当前是否正处于配置中心内置布局编辑子页。"""
        return self.root_stack.currentIndex() == 1

    def open_layout_workspace(self, mode: str = "manual", layout_name: str | None = None) -> None:
        """在配置中心窗口内切入专注布局编辑工作台，不额外弹出独立窗口。

        Args:
            mode: ``manual`` 或 ``auto``。
            layout_name: 已有布局名；``None`` 表示新建。
        """
        self.layout_workspace.open_session(mode, layout_name)
        self.root_stack.setCurrentIndex(1)

    def _exit_layout_workspace(self) -> None:
        """退出页内布局编辑子页并恢复常规浏览壳与最新卡片列表。"""
        self.root_stack.setCurrentIndex(0)
        self.refresh_layout_list()

    def confirm_close_active_editor(self) -> bool:
        """关闭前检查内置布局工作台是否有未保存修改。

        Returns:
            允许继续关闭时为 True，用户选择留下编辑时为 False。
        """
        if not self.is_editing_layout:
            return True
        if not self.layout_workspace.confirm_discard():
            return False
        self._exit_layout_workspace()
        return True

    def _on_workspace_manual_saved(self, saved_name: str, set_current: bool) -> None:
        """内置手动布局保存完成后返回首页列表并按需提交切换。

        Args:
            saved_name: 成功保存的手动布局名。
            set_current: 用户是否勾选了保存后设为当前布局。
        """
        self.root_stack.setCurrentIndex(0)
        apply_saved = bool(set_current) or saved_name == self._owner.layout_name
        self.refresh_layout_list(selected_name=saved_name if apply_saved else self._owner.displayed_layout_name)
        if apply_saved and not self._owner._closing:
            self._owner.on_layout_changed(saved_name)

    def _on_workspace_auto_saved(self, name: str, window_title: str) -> None:
        """内置自动布局表单提交后返回首页列表并交由主窗口经后端确认后保存。

        Args:
            name: 自动布局名称。
            window_title: 目标游戏窗口标题。
        """
        self.root_stack.setCurrentIndex(0)
        self._owner.submit_auto_layout(name, window_title)
        self.refresh_layout_list()

    def _on_diag_disk_edited(self) -> None:
        """提交编辑后的诊断磁盘上限。"""
        val = self.spin_diag_disk.value()
        if val != float(self._config.diagnostic_disk_gib):
            self._owner.on_diagnostic_disk_changed(val)

    def _on_primary_action_clicked(self) -> None:
        """点击右下角「开始记牌 / 返回记牌器」按钮时的校验与流转。"""
        if (not self._tracking_active) and (
            not self._config_store.has_usable_layout()
            or self._owner.displayed_layout_name == PLACEHOLDER_LAYOUT_NAME
        ):
            self._switch_page(0)
            self._nav_buttons[0].setChecked(True)
            answer = QMessageBox.question(
                self,
                "请先新建布局",
                "当前还没有配置指向游戏窗口的有效布局。\n是否现在打开「新建布局」？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.open_layout_workspace("manual", None)
            return
        self.start_tracking_requested.emit()

    def set_tracking_active(self, active: bool) -> None:
        """根据悬浮记牌器是否已处于运行态，切换底部主按钮文案。

        Args:
            active: True 表示从记牌器点齿轮返回本页，False 表示首次启动尚未进入记牌。
        """
        self._tracking_active = bool(active)
        self.btn_start_tracking.setText("  返回记牌器" if active else "  开始记牌")

    def update_worker_status(self, state: str, loading_model: bool) -> None:
        """实时更新左下角后台推理引擎预热/就绪/故障状态卡片。

        Args:
            state: ``stopped`` / ``starting`` / ``ready`` / ``failed``。
            loading_model: 当前是否处于启动或模型/设备切换加载期。
        """
        model_name = str(
            self._owner.settings_controller.value_for_display(
                "yolo_model_name",
                self._config.yolo_model_name,
            )
            or "未选择"
        )
        self.lbl_engine_hint.setText(f"当前模型：{model_name}")
        if state == "failed":
            self.engine_badge.set_status("服务异常", "danger", self._tokens)
            self.sidebar_status_card.setToolTip("推理进程启动或运行异常，可检查模型/设备后点击重启")
            self.btn_restart_worker.show()
        elif state == "starting" or loading_model:
            self.engine_badge.set_status("正在加载模型…", "warning", self._tokens)
            self.sidebar_status_card.setToolTip("后台正在加载模型（首次转换 ONNX/TRT 可能稍久）")
            self.btn_restart_worker.hide()
        elif state == "ready":
            self.engine_badge.set_status("模型已就绪", "success", self._tokens)
            self.sidebar_status_card.setToolTip("")
            self.btn_restart_worker.hide()
        else:
            self.engine_badge.set_status("服务未启动", "neutral", self._tokens)
            self.sidebar_status_card.setToolTip("识别引擎已停止")
            self.btn_restart_worker.show()

    def refresh_layout_list(self, selected_name: str | None = None) -> None:
        """重建首页布局卡片并同步手动检测方式可用性。

        Args:
            selected_name: 可选高亮布局名称；省略时优先采用最新在途切换目标。
        """
        active_name = selected_name or self._owner.displayed_layout_name
        self._rebuild_layout_cards(active_name)
        cfg = self._config.window_layouts.get(active_name, {})
        self.seg_home_inference.setEnabled(cfg.get("mode", "manual") != "auto")

    def refresh_from_settings(self) -> None:
        """将当前已确认的运行设置无副作用地同步到全部五个页面控件。"""
        owner = self._owner
        cfg = self._config
        sc = owner.settings_controller
        self.refresh_layout_list(owner.displayed_layout_name)

        trigger = str(sc.value_for_display("opening_trigger", cfg.opening_trigger))
        trigger_idx = int(trigger == "hand_only")
        for ctrl in self._trigger_mirrors:
            ctrl.set_current_index_silently(trigger_idx)

        packed = bool(sc.value_for_display("packed_inference", cfg.packed_inference))
        self.seg_home_inference.set_current_index_silently(0 if packed else 1)
        self.seg_arrangement.set_current_index_silently(int(cfg.panel_arrangement == "horizontal"))
        device = str(sc.value_for_display("device_choice", cfg.device_choice))
        self.seg_device.set_current_index_silently(
            1 if (not self._config_store.cpu_only_build and device == "cuda") else 0
        )

        model_name = str(sc.value_for_display("yolo_model_name", cfg.yolo_model_name) or "")
        self._refresh_model_combo()
        self._set_combo_safely(self.combo_model, self.combo_model.findText(model_name))
        self._set_combo_safely(
            self.combo_confidence,
            nearest_numeric_index(
                CONFIDENCE_OPTIONS,
                float(sc.value_for_display("yolo_confidence_threshold", cfg.yolo_confidence_threshold)),
            ),
        )
        self._set_combo_safely(
            self.combo_interval,
            self.combo_interval.findText(f"{owner.detect_interval_sec}秒"),
        )
        self._set_combo_safely(
            self.combo_reset_time,
            nearest_numeric_index(
                RESET_TIME_OPTIONS,
                float(sc.value_for_display("reset_time", cfg.reset_time)),
            ),
        )
        self._set_combo_safely(
            self.combo_frame_length,
            self.combo_frame_length.findText(str(sc.value_for_display("frame_length", cfg.frame_length))),
        )
        self._set_combo_safely(
            self.combo_ref_limit,
            nearest_numeric_index(LAYOUT_REFERENCE_LIMIT_OPTIONS, int(cfg.layout_reference_limit)),
        )

        self.switch_topmost.set_checked_silently(bool(cfg.always_on_top))
        self.switch_played.set_checked_silently(bool(cfg.show_played_cards))
        self.switch_status.set_checked_silently(bool(cfg.show_layout_status))
        self.switch_timing.set_checked_silently(bool(cfg.show_timing))
        for ctrl in self._skip_mirrors:
            ctrl.set_checked_silently(bool(cfg.skip_launcher))
        self.switch_preview.set_checked_silently(bool(owner._preview_requested))
        self.switch_debug.set_checked_silently(bool(sc.value_for_display("debug_mode", cfg.debug_mode)))
        self.switch_diagnostics.set_checked_silently(
            bool(sc.value_for_display("full_diagnostics", cfg.full_diagnostics))
        )

        self.spin_diag_disk.set_value_silently(
            float(sc.value_for_display("diagnostic_disk_gib", cfg.diagnostic_disk_gib))
        )
        self.update_worker_status(owner.worker.state, owner.worker.is_loading_model)

    @staticmethod
    def _set_combo_safely(combo: QComboBox, index: int) -> None:
        """静默回显下拉索引，不触发二次保存。

        Args:
            combo: 目标下拉框。
            index: 有效下标；负数忽略。
        """
        if index < 0 or index >= combo.count():
            return
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def showEvent(self, event: QShowEvent) -> None:
        """首次展示时按当前屏幕可用区域自动钳制尺寸并居中，适配各种分辨率与缩放。

        Args:
            event: Qt 显示事件。
        """
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                w = min(max(self.minimumWidth(), 880), max(self.minimumWidth(), int(avail.width() * 0.88)))
                h = min(max(self.minimumHeight(), 620), max(self.minimumHeight(), int(avail.height() * 0.88)))
                self.resize(w, h)
                self.move(
                    avail.left() + max(0, (avail.width() - w) // 2),
                    avail.top() + max(0, (avail.height() - h) // 2),
                )

    def changeEvent(self, event: QEvent) -> None:
        """跟随 Windows 系统明暗主题动态切换配色与图标，防止样式重设递归触发。

        Args:
            event: Qt 状态变更事件。
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.ApplicationPaletteChange and not self._applying_theme:
            new_tokens = resolve_theme_tokens(self)
            if new_tokens != self._tokens:
                self._apply_theme()
                self._rebuild_layout_cards()

    def closeEvent(self, event: QCloseEvent) -> None:
        """关闭大厅前先保护内置编辑器未保存修改；已进入记牌仅隐藏，否则退出整个程序。

        Args:
            event: Qt 关闭事件。
        """
        if not self.confirm_close_active_editor():
            event.ignore()
            return
        if self._tracking_active:
            event.ignore()
            self.hide()
            self.launcher_hidden.emit()
            return
        event.accept()
        self.launcher_exit_requested.emit()
