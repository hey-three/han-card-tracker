# -*- coding: utf-8 -*-
"""配置中心内置布局编辑工作台（手动框选与自动布局页内一体化）。

直接嵌入 ``LauncherWindow`` 的二级子页中，无需额外弹出独立对话框：
- 新建布局时顶部支持在「手动框选 · 推荐」与「自动布局 · 免框选」间无缝切换；
- 手动框选采用顶部单行工具栏 + 左侧自适应画布（含多参考图切换）+ 右侧五色块牌区清单；
- 自动布局采用居中精简表单卡片，且「布局名称」位于「目标游戏窗口」上方，与手动框选保持一致。
"""

from __future__ import annotations

from collections.abc import Callable
from PIL import Image

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
import shiboken6

from config.app_config import ConfigStore
from ui.controllers.capture_hide import AppWindowCaptureHider
from ui.theme.icons import line_icon
from ui.theme.tokens import ThemeTokens, resolve_theme_tokens
from ui.widgets.fluent_controls import FluentComboBox, SegmentedControl, SettingsCard, StatusBadge
from ui.widgets.rect_canvas import REGION_NAME_CN, RectCanvas
from ui.widgets.switch_control import SwitchControl
from ui.windows.capture_bar_window import FloatingCaptureBar
from utils.layout_editor.coord import (
    DEFAULT_MANUAL_LAYOUT_TEMPLATE,
    REGION_KEYS,
    denormalize_rect,
    normalize_layout,
    normalize_rect,
)
from utils.layout_editor.reference_store import (
    append_reference_image,
    delete_reference_images,
    load_reference_images,
    save_reference_images,
)
from utils.layout_editor.service import (
    capture_window_by_title,
    get_layout_config,
    list_visible_window_titles,
    save_layout,
)
from utils.layout_editor.validator import validate_normalized_layout

_REGION_COLORS: dict[str, str] = {
    "landlord_cards": "#EAB308",
    "player_hand": "#22C55E",
    "player_played": "#0EA5E9",
    "opponent_left": "#F97316",
    "opponent_right": "#A855F7",
}


class _RegionItemButton(QPushButton):
    """右侧五区清单中的单个可点击色块按钮，展示颜色圆点、区名与完成勾选。"""

    def __init__(self, region_key: str, label: str, color: str, parent: QWidget | None = None) -> None:
        """构造牌区选择按钮。

        Args:
            region_key: 牌区键名。
            label: 牌区中文名称。
            color: 该牌区对应的识别色十六进制字符串。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self.region_key = region_key
        self._color = color
        self.setObjectName("RegionItemButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(36)

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(8)

        self._dot = QFrame(self)
        self._dot.setFixedSize(9, 9)
        self._dot.setStyleSheet(f"background-color: {color}; border-radius: 4px; border: none;")
        self._dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self._dot)

        self._name_lbl = QLabel(label, self)
        self._name_lbl.setStyleSheet("background: transparent; border: none; font-size: 13px; font-weight: 500;")
        self._name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self._name_lbl, 1)

        self._state_lbl = QLabel("○", self)
        self._state_lbl.setStyleSheet("background: transparent; border: none; font-size: 12px; font-weight: 700;")
        self._state_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self._state_lbl)

    def set_completed(self, completed: bool, tokens: ThemeTokens) -> None:
        """更新牌区完成状态图标与文字颜色。

        Args:
            completed: 是否已在画布上框选完成。
            tokens: 当前明暗主题令牌。
        """
        self._state_lbl.setText("✓" if completed else "○")
        color = tokens.success_text if completed else tokens.text_muted
        self._state_lbl.setStyleSheet(
            f"background: transparent; border: none; font-size: 12px; font-weight: 700; color: {color};"
        )
        name_color = tokens.accent_soft_text if self.isChecked() else tokens.text_primary
        self._name_lbl.setStyleSheet(
            f"background: transparent; border: none; font-size: 13px; font-weight: {'600' if self.isChecked() else '500'}; color: {name_color};"
        )


class LayoutEditorWorkspace(QWidget):
    """配置中心内置的一体化布局编辑工作台，统一承载手动框选与自动布局。

    Attributes:
        back_requested: 用户取消或点击返回并通过未保存保护时发射。
        manual_saved: 手动布局成功保存后发射 ``(layout_name, set_current)``。
        auto_saved: 自动布局表单校验通过并提交时发射 ``(layout_name, window_title)``。
    """

    back_requested = Signal()
    manual_saved = Signal(str, bool)
    auto_saved = Signal(str, str)

    def __init__(
        self,
        *,
        config_store: ConfigStore,
        window_titles_provider: Callable[[], list[str]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """初始化页内布局工作台控件。

        Args:
            config_store: 统一配置管家实例。
            window_titles_provider: 可选的窗口标题列表提供器（便于测试替换）。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self._config_store = config_store
        self._window_titles_provider = window_titles_provider or list_visible_window_titles
        self._tokens: ThemeTokens = resolve_theme_tokens(self)

        self._mode: str = "manual"
        self._editing_layout_name: str | None = None
        self._active_region_key: str = REGION_KEYS[0]
        self._captured_window_title: str | None = None
        self._reference_warning: str = ""
        self._dirty: bool = False
        self._saving: bool = False
        self._capturing: bool = False
        self._captured_image: Image.Image | None = None
        self._reference_images: list[Image.Image] = []
        self._reference_index: int = -1
        self._draft_normalized: dict[str, tuple[float, float, float, float]] = {}
        self._window_hider: AppWindowCaptureHider | None = None
        self._floating_bar: FloatingCaptureBar | None = None
        self._floating_host: QWidget | None = None
        self._floating_hidden_windows: list[QWidget] = []
        self._floating_target_title: str = ""

        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit_canvas_to_viewport)

        self._region_buttons: dict[str, _RegionItemButton] = {}
        self._build_ui()
        self.apply_theme(self._tokens)

    @property
    def is_capturing(self) -> bool:
        """返回当前是否正处于截图避让执行中。"""
        return self._capturing

    @property
    def is_dirty(self) -> bool:
        """返回当前会话是否存在未保存的修改。"""
        return self._dirty

    @property
    def current_mode(self) -> str:
        """返回当前编辑模式（``manual`` 或 ``auto``）。"""
        return self._mode

    @property
    def is_floating_capturing(self) -> bool:
        """返回当前是否正处于「边玩边采图」悬浮条模式。"""
        return self._floating_bar is not None

    def _build_ui(self) -> None:
        """构建顶部二级页头 + 手动/自动内容堆栈 + 底部固定动作栏。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部二级页头（返回按钮 + 面包屑 + 新建模式切换 / 编辑模式徽章）
        self.header_frame = QFrame(self)
        self.header_frame.setObjectName("EditorHeader")
        header_layout = QHBoxLayout(self.header_frame)
        header_layout.setContentsMargins(18, 12, 20, 12)
        header_layout.setSpacing(12)

        self.btn_back = QPushButton(" 返回", self.header_frame)
        self.btn_back.setObjectName("SecondaryButton")
        self.btn_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back.setIconSize(QSize(14, 14))
        self.btn_back.clicked.connect(self.request_back)
        header_layout.addWidget(self.btn_back)

        lbl_crumb_root = QLabel("开始与布局  /", self.header_frame)
        lbl_crumb_root.setObjectName("SettingRowDesc")
        header_layout.addWidget(lbl_crumb_root)

        self.lbl_editor_title = QLabel("新建布局", self.header_frame)
        self.lbl_editor_title.setStyleSheet("font-size: 15px; font-weight: 700;")
        header_layout.addWidget(self.lbl_editor_title)
        header_layout.addStretch(1)

        self.seg_editor_mode = SegmentedControl(["手动框选 · 推荐", "自动布局 · 免框选"], self.header_frame)
        self.seg_editor_mode.index_changed.connect(self._on_mode_segment_changed)
        header_layout.addWidget(self.seg_editor_mode)

        self.mode_badge = StatusBadge("手动框选", "info", self.header_frame)
        self.mode_badge.hide()
        header_layout.addWidget(self.mode_badge)

        root.addWidget(self.header_frame)

        # 中央编辑堆栈：0 = 手动框选工作台，1 = 自动布局精简表单
        self.body_stack = QStackedWidget(self)
        self.body_stack.addWidget(self._build_manual_body())
        self.body_stack.addWidget(self._build_auto_body())
        root.addWidget(self.body_stack, 1)

        # 底部固定动作栏（与配置中心原底栏风格一致）
        self.footer_frame = QFrame(self)
        self.footer_frame.setObjectName("LauncherFooter")
        footer_layout = QHBoxLayout(self.footer_frame)
        footer_layout.setContentsMargins(20, 11, 20, 11)
        footer_layout.setSpacing(10)

        self.switch_set_current = SwitchControl("保存后切换为当前布局", self.footer_frame)
        self.switch_set_current.setChecked(True)
        footer_layout.addWidget(self.switch_set_current)

        self.lbl_set_current = QLabel("保存后立即切换为当前布局", self.footer_frame)
        self.lbl_set_current.setObjectName("FooterSkipLabel")
        self.lbl_set_current.setToolTip("仅保存新布局时可关闭；编辑当前同名布局仍会自动同步坐标。")
        footer_layout.addWidget(self.lbl_set_current)

        footer_layout.addStretch(1)

        self.btn_cancel = QPushButton("取消", self.footer_frame)
        self.btn_cancel.setObjectName("SecondaryButton")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setMinimumWidth(84)
        self.btn_cancel.clicked.connect(self.request_back)
        footer_layout.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("保存布局", self.footer_frame)
        self.btn_save.setObjectName("PrimaryButton")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.setMinimumWidth(116)
        self.btn_save.clicked.connect(self._on_save_clicked)
        footer_layout.addWidget(self.btn_save)

        root.addWidget(self.footer_frame)

    @staticmethod
    def _configure_window_combo(combo: FluentComboBox) -> None:
        """限制窗口下拉弹层最大宽度并启用末尾省略，防止超长网页标题撑宽全屏。

        Args:
            combo: 目标窗口下拉框控件。
        """
        view = combo.view()
        if view is not None:
            view.setMaximumWidth(460)
            view.setTextElideMode(Qt.TextElideMode.ElideRight)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _build_manual_body(self) -> QWidget:
        """构建手动框选工作台：单行紧凑工具栏 + 75%/25% 画布与五色块清单。"""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        # 顶部单行工具栏卡片：名称 + 目标窗口 + 刷新 + 截取画面
        toolbar_card = QFrame(page)
        toolbar_card.setObjectName("FluentCard")
        bar = QHBoxLayout(toolbar_card)
        bar.setContentsMargins(14, 10, 14, 10)
        bar.setSpacing(10)

        lbl_name = QLabel("布局名称", toolbar_card)
        lbl_name.setObjectName("SettingRowDesc")
        bar.addWidget(lbl_name)

        self.edit_manual_name = QLineEdit(toolbar_card)
        self.edit_manual_name.setObjectName("FluentLineEdit")
        self.edit_manual_name.setPlaceholderText("输入布局名称")
        self.edit_manual_name.setMinimumWidth(136)
        self.edit_manual_name.setMaximumWidth(200)
        self.edit_manual_name.textEdited.connect(self._mark_dirty)
        bar.addWidget(self.edit_manual_name)

        lbl_win = QLabel("目标窗口", toolbar_card)
        lbl_win.setObjectName("SettingRowDesc")
        bar.addWidget(lbl_win)

        self.combo_manual_window = FluentComboBox(
            toolbar_card,
            on_before_popup=self._reload_manual_window_titles,
        )
        self.combo_manual_window.setPlaceholderText("请选择目标游戏窗口…")
        self.combo_manual_window.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_manual_window.setMinimumContentsLength(14)
        self.combo_manual_window.setSizeAdjustPolicy(
            FluentComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._configure_window_combo(self.combo_manual_window)
        self.combo_manual_window.activated.connect(self._on_manual_window_activated)
        self.combo_manual_window.currentTextChanged.connect(self._on_manual_target_changed)
        bar.addWidget(self.combo_manual_window, 1)

        self.btn_capture = QPushButton(" 截取画面", toolbar_card)
        self.btn_capture.setObjectName("SecondaryButton")
        self.btn_capture.setAutoDefault(False)
        self.btn_capture.setDefault(False)
        self.btn_capture.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_capture.setIconSize(QSize(14, 14))
        self.btn_capture.setToolTip("立即截取一次当前选中的目标游戏窗口画面")
        self.btn_capture.clicked.connect(self._capture_window)
        bar.addWidget(self.btn_capture)

        self.btn_floating_capture = QPushButton(" 边玩边采图", toolbar_card)
        self.btn_floating_capture.setObjectName("GhostButton")
        self.btn_floating_capture.setAutoDefault(False)
        self.btn_floating_capture.setDefault(False)
        self.btn_floating_capture.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_floating_capture.setIconSize(QSize(14, 14))
        self.btn_floating_capture.setToolTip(
            "推荐：隐藏配置中心并弹出迷你置顶悬浮条，边打牌边一键采集多张实战参考图，打完再回来画框"
        )
        self.btn_floating_capture.clicked.connect(self.start_floating_capture)
        bar.addWidget(self.btn_floating_capture)

        layout.addWidget(toolbar_card)

        # 主体 75% 画布 + 25% 五色块清单
        split = QHBoxLayout()
        split.setSpacing(12)

        canvas_card = QFrame(page)
        canvas_card.setObjectName("FluentCard")
        canvas_col = QVBoxLayout(canvas_card)
        canvas_col.setContentsMargins(12, 12, 12, 10)
        canvas_col.setSpacing(8)

        self.canvas = RectCanvas(canvas_card)
        self.canvas.rect_changed.connect(self._on_canvas_rect_changed)
        self.canvas_scroll = QScrollArea(canvas_card)
        self.canvas_scroll.setObjectName("CanvasScroll")
        self.canvas_scroll.setWidgetResizable(False)
        self.canvas_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas_scroll.setWidget(self.canvas)
        self.canvas_scroll.viewport().installEventFilter(self)
        canvas_col.addWidget(self.canvas_scroll, 1)

        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(2, 0, 2, 0)
        nav_row.setSpacing(8)
        nav_row.addStretch(1)

        self.btn_prev_reference = QPushButton("◀ 上一张", canvas_card)
        self.btn_prev_reference.setObjectName("SecondaryButton")
        self.btn_prev_reference.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev_reference.setToolTip("切换到上一张参考截图（支持 ← 键）")
        self.btn_prev_reference.clicked.connect(lambda: self._switch_reference_image(-1))
        nav_row.addWidget(self.btn_prev_reference)

        self.lbl_reference_counter = QLabel("参考图 0 / 0", canvas_card)
        self.lbl_reference_counter.setObjectName("SettingRowDesc")
        self.lbl_reference_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_reference_counter.setMinimumWidth(84)
        nav_row.addWidget(self.lbl_reference_counter)

        self.btn_next_reference = QPushButton("下一张 ▶", canvas_card)
        self.btn_next_reference.setObjectName("SecondaryButton")
        self.btn_next_reference.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next_reference.setToolTip("切换到下一张参考截图（支持 → 键）")
        self.btn_next_reference.clicked.connect(lambda: self._switch_reference_image(1))
        nav_row.addWidget(self.btn_next_reference)

        self.btn_delete_reference = QPushButton("删除此图", canvas_card)
        self.btn_delete_reference.setObjectName("DangerGhostButton")
        self.btn_delete_reference.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete_reference.clicked.connect(self._delete_current_reference)
        nav_row.addWidget(self.btn_delete_reference)
        nav_row.addStretch(1)
        canvas_col.addLayout(nav_row)

        split.addWidget(canvas_card, 3)

        # 右侧五色块牌区控制面板
        panel_card = QFrame(page)
        panel_card.setObjectName("FluentCard")
        panel_card.setMinimumWidth(216)
        panel_card.setMaximumWidth(260)
        panel_col = QVBoxLayout(panel_card)
        panel_col.setContentsMargins(12, 12, 12, 12)
        panel_col.setSpacing(8)

        panel_head = QHBoxLayout()
        panel_head.setContentsMargins(0, 0, 0, 0)
        lbl_panel_title = QLabel("牌区列表", panel_card)
        lbl_panel_title.setObjectName("CardSectionTitle")
        panel_head.addWidget(lbl_panel_title)
        panel_head.addStretch(1)
        self.progress_badge = StatusBadge("0 / 5", "warning", panel_card)
        panel_head.addWidget(self.progress_badge)
        panel_col.addLayout(panel_head)

        self._region_group = QButtonGroup(self)
        self._region_group.setExclusive(True)
        for idx, key in enumerate(REGION_KEYS):
            btn = _RegionItemButton(key, REGION_NAME_CN[key], _REGION_COLORS.get(key, "#2563EB"), panel_card)
            self._region_group.addButton(btn, idx)
            self._region_buttons[key] = btn
            panel_col.addWidget(btn)
        self._region_buttons[REGION_KEYS[0]].setChecked(True)
        self._region_group.idClicked.connect(self._on_region_selected)

        panel_col.addStretch(1)

        divider = QFrame(panel_card)
        divider.setObjectName("CardDivider")
        panel_col.addWidget(divider)

        self.lbl_coord_summary = QLabel("坐标：未框选", panel_card)
        self.lbl_coord_summary.setObjectName("SettingRowDesc")
        self.lbl_coord_summary.setWordWrap(True)
        panel_col.addWidget(self.lbl_coord_summary)

        self.lbl_editor_status = QLabel("请先选择窗口并截取画面。", panel_card)
        self.lbl_editor_status.setObjectName("SettingRowDesc")
        self.lbl_editor_status.setWordWrap(True)
        panel_col.addWidget(self.lbl_editor_status)

        self.btn_clear_region = QPushButton("清除当前区域", panel_card)
        self.btn_clear_region.setObjectName("SecondaryButton")
        self.btn_clear_region.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_region.clicked.connect(self._clear_current_region)
        panel_col.addWidget(self.btn_clear_region)

        split.addWidget(panel_card, 1)
        layout.addLayout(split, 1)
        return page

    def _build_auto_body(self) -> QWidget:
        """构建自动布局居中精简表单：布局名称在上，目标游戏窗口在下。"""
        page = QWidget(self)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        card = SettingsCard("", page)
        card.setMinimumWidth(420)
        card.setMaximumWidth(540)

        body = QWidget(card)
        col = QVBoxLayout(body)
        col.setContentsMargins(4, 6, 4, 6)
        col.setSpacing(14)

        tip_box = QFrame(body)
        tip_box.setObjectName("OnboardingBanner")
        tip_layout = QVBoxLayout(tip_box)
        tip_layout.setContentsMargins(14, 10, 14, 10)
        lbl_tip = QLabel(
            "免框选快速配置：填写布局名称并绑定游戏窗口，下次直接选择即可。自动布局始终识别完整画面。",
            tip_box,
        )
        lbl_tip.setObjectName("SettingRowDesc")
        lbl_tip.setWordWrap(True)
        tip_layout.addWidget(lbl_tip)
        col.addWidget(tip_box)

        # 第一项：布局名称（在上，与手动框选保持一致）
        name_group = QVBoxLayout()
        name_group.setSpacing(6)
        lbl_auto_name = QLabel("布局名称", body)
        lbl_auto_name.setObjectName("SettingRowTitle")
        name_group.addWidget(lbl_auto_name)

        self.edit_auto_name = QLineEdit(body)
        self.edit_auto_name.setObjectName("FluentLineEdit")
        self.edit_auto_name.setPlaceholderText("例如：MuMu欢乐斗地主")
        self.edit_auto_name.textEdited.connect(self._mark_dirty)
        name_group.addWidget(self.edit_auto_name)
        col.addLayout(name_group)

        # 第二项：目标游戏窗口（在布局名称下方，展开下拉框时自动实时扫描窗口）
        win_group = QVBoxLayout()
        win_group.setSpacing(6)
        lbl_auto_win = QLabel("目标游戏窗口", body)
        lbl_auto_win.setObjectName("SettingRowTitle")
        win_group.addWidget(lbl_auto_win)

        self.combo_auto_window = FluentComboBox(
            body,
            on_before_popup=self._reload_auto_window_titles,
        )
        self.combo_auto_window.setPlaceholderText("请选择目标游戏窗口…")
        self.combo_auto_window.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_auto_window.setMinimumContentsLength(18)
        self.combo_auto_window.setSizeAdjustPolicy(
            FluentComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._configure_window_combo(self.combo_auto_window)
        self.combo_auto_window.currentIndexChanged.connect(self._on_auto_window_changed)
        win_group.addWidget(self.combo_auto_window)
        col.addLayout(win_group)

        card.add_body_widget(body)
        center_row.addWidget(card)
        center_row.addStretch(1)
        outer.addLayout(center_row)
        outer.addStretch(1)
        return page

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """同步明暗主题图标与徽章颜色。

        Args:
            tokens: 当前明暗主题配色令牌。
        """
        self._tokens = tokens
        fg = QColor(tokens.text_primary)
        accent = QColor(tokens.accent)
        self.btn_back.setIcon(line_icon("back", fg))
        self.btn_capture.setIcon(line_icon("camera", fg))
        self.btn_floating_capture.setIcon(line_icon("window", accent))
        self.mode_badge.apply_theme(tokens)
        self.progress_badge.apply_theme(tokens)
        if self._floating_bar is not None:
            self._floating_bar.apply_theme(tokens)
        self._sync_region_ui()

    def open_session(self, mode: str = "manual", initial_layout_name: str | None = None) -> None:
        """初始化一次新建或编辑布局会话并载入窗口列表与参考图。

        Args:
            mode: ``manual`` 或 ``auto``。
            initial_layout_name: 已有布局名称；``None`` 表示新建。
        """
        if self.is_floating_capturing:
            self.stop_floating_capture(restore_host=False)
        self._mode = "auto" if mode == "auto" else "manual"
        self._editing_layout_name = initial_layout_name
        self._dirty = False
        self._saving = False
        self._reference_warning = ""
        self._captured_window_title = None
        self._captured_image = None
        self._reference_images = []
        self._reference_index = -1
        self._draft_normalized = {}
        self.canvas.clear_image()
        self.switch_set_current.set_checked_silently(True)

        if initial_layout_name:
            self.lbl_editor_title.setText(f"编辑「{initial_layout_name}」")
            self.seg_editor_mode.hide()
            self.mode_badge.show()
            if self._mode == "auto":
                self.mode_badge.set_status("自动布局", "purple", self._tokens)
            else:
                self.mode_badge.set_status("手动框选", "info", self._tokens)
        else:
            self.lbl_editor_title.setText("新建布局")
            self.mode_badge.hide()
            self.seg_editor_mode.show()
            self.seg_editor_mode.set_current_index_silently(1 if self._mode == "auto" else 0)

        # 预填默认手动名称与自动名称
        default_manual = self._next_default_layout_name()
        self.edit_manual_name.setText(initial_layout_name if (initial_layout_name and self._mode == "manual") else default_manual)
        self.edit_auto_name.setText(initial_layout_name if (initial_layout_name and self._mode == "auto") else "")
        self.edit_auto_name.setModified(bool(initial_layout_name and self._mode == "auto"))

        self._reload_manual_window_titles(preserve_current=False)
        self._reload_auto_window_titles(preserve_current=False)

        if initial_layout_name and self._mode == "manual":
            self._prefill_existing_manual(initial_layout_name)
        elif initial_layout_name and self._mode == "auto":
            self._prefill_existing_auto(initial_layout_name)
        elif self._mode == "auto":
            self._on_auto_window_changed()

        self._active_region_key = REGION_KEYS[0]
        self._region_buttons[self._active_region_key].setChecked(True)
        self.canvas.set_active_key(self._active_region_key)
        self._apply_mode_visibility()
        self._dirty = False

    def _next_default_layout_name(self) -> str:
        """生成不与现有配置冲突的默认新建布局名称。"""
        name = "新布局"
        number = 2
        while name in self._config_store.current.window_layouts:
            name = f"新布局 {number}"
            number += 1
        return name

    def _apply_mode_visibility(self) -> None:
        """根据当前模式切换正文表单与底部动作栏按钮。"""
        is_manual = self._mode == "manual"
        self.body_stack.setCurrentIndex(0 if is_manual else 1)
        self.switch_set_current.setVisible(is_manual)
        self.lbl_set_current.setVisible(is_manual)
        self.btn_save.setText("保存布局" if is_manual else "保存并使用")
        if is_manual:
            self._sync_region_ui()
            if self._captured_image is not None:
                self._fit_timer.start(0)
        else:
            self.btn_save.setEnabled(not self._saving)

    def _on_mode_segment_changed(self, index: int) -> None:
        """新建模式下切换手动/自动子页；有未保存草稿时先询问确认。

        Args:
            index: 0 为手动框选，1 为自动布局。
        """
        target = "auto" if index == 1 else "manual"
        if target == self._mode:
            return
        if self._dirty and not self.confirm_discard():
            self.seg_editor_mode.set_current_index_silently(1 if self._mode == "auto" else 0)
            return
        self._mode = target
        self._dirty = False
        if self._mode == "auto" and not self.edit_auto_name.isModified():
            self._on_auto_window_changed()
        self._apply_mode_visibility()

    def _fetch_visible_titles(self) -> list[str]:
        """枚举当前可见的外部窗口标题，排除本程序自身顶层窗口。"""
        own_titles = {w.windowTitle() for w in QApplication.topLevelWidgets() if w.windowTitle()}
        titles = self._window_titles_provider()
        return list(dict.fromkeys(
            t for t in titles if t and not t.startswith("Han记牌器") and t not in own_titles
        ))

    def _reload_manual_window_titles(self, *, preserve_current: bool = True) -> None:
        """刷新手动框选的目标窗口列表；未选择时保持留空不默认选中。"""
        current = self.combo_manual_window.currentText() if preserve_current else ""
        try:
            titles = self._fetch_visible_titles()
        except Exception as exc:
            QMessageBox.warning(self, "读取窗口失败", str(exc))
            return
        if current and current not in titles:
            titles.append(current)
        self.combo_manual_window.blockSignals(True)
        try:
            self.combo_manual_window.clear()
            self.combo_manual_window.addItems(titles)
            for idx, title in enumerate(titles):
                self.combo_manual_window.setItemData(idx, title, Qt.ItemDataRole.ToolTipRole)
            if current:
                self.combo_manual_window.setCurrentText(current)
            else:
                self.combo_manual_window.setCurrentIndex(-1)
        finally:
            self.combo_manual_window.blockSignals(False)
        self.combo_manual_window.setToolTip(self.combo_manual_window.currentText())

    def _reload_auto_window_titles(self, *, preserve_current: bool = True) -> None:
        """刷新自动布局的目标窗口列表；未选择时保持留空不默认选中。"""
        current = self.combo_auto_window.currentText() if preserve_current else ""
        try:
            titles = self._fetch_visible_titles()
        except Exception as exc:
            QMessageBox.warning(self, "读取窗口失败", str(exc))
            return
        if current and current not in titles:
            titles.insert(0, current)
        self.combo_auto_window.blockSignals(True)
        try:
            self.combo_auto_window.clear()
            self.combo_auto_window.addItems(titles)
            for idx, title in enumerate(titles):
                self.combo_auto_window.setItemData(idx, title, Qt.ItemDataRole.ToolTipRole)
            if current:
                self.combo_auto_window.setCurrentText(current)
            else:
                self.combo_auto_window.setCurrentIndex(-1)
        finally:
            self.combo_auto_window.blockSignals(False)
        self.combo_auto_window.setToolTip(self.combo_auto_window.currentText())

    def _prefill_existing_manual(self, layout_name: str) -> None:
        """载入已有手动布局的目标窗口、参考截图与五区坐标。

        Args:
            layout_name: 已有手动布局名称。
        """
        cfg = get_layout_config(layout_name, config_store=self._config_store)
        if not cfg:
            return
        title, regions = cfg
        if title:
            if self.combo_manual_window.findText(title) < 0:
                self.combo_manual_window.addItem(title)
            self.combo_manual_window.setCurrentText(title)
            self.combo_manual_window.setToolTip(title)
            try:
                images = load_reference_images(layout_name, title, config_store=self._config_store)
                if images:
                    self._set_reference_images(images, title, regions if isinstance(regions, dict) else {})
            except (OSError, ValueError) as exc:
                self._reference_warning = f"参考图无法读取，请重新截图：{exc}"

    def _prefill_existing_auto(self, layout_name: str) -> None:
        """载入已有自动布局的名称与目标窗口（窗口未运行时也保留显示）。

        Args:
            layout_name: 已有自动布局名称。
        """
        existing = self._config_store.current.window_layouts.get(layout_name, {})
        title = str(existing.get("window_title", ""))
        if title:
            if self.combo_auto_window.findText(title) < 0:
                self.combo_auto_window.insertItem(0, title)
            self.combo_auto_window.setCurrentText(title)
            self.combo_auto_window.setToolTip(title)

    def _on_auto_window_changed(self, _index: int = -1) -> None:
        """自动布局切换目标窗口时，未手动编辑过的新建草稿自动生成默认名称。"""
        title = self.combo_auto_window.currentText()
        self.combo_auto_window.setToolTip(title)
        if self._editing_layout_name is None and not self.edit_auto_name.isModified():
            self.edit_auto_name.setText(f"自动布局 · {title}" if title else "")
        elif self._editing_layout_name is not None:
            self._dirty = True

    def _on_manual_window_activated(self, _index: int) -> None:
        """用户在手动框选下拉框选定目标窗口后，自动先截取一张画面。"""
        window_title = self.combo_manual_window.currentText().strip()
        if not window_title:
            return
        if (
            self._editing_layout_name is None
            or self._captured_image is None
            or window_title != self._captured_window_title
        ):
            self._capture_window()

    def _on_manual_target_changed(self, title: str) -> None:
        """目标窗口变更后标记未保存并提示重新截图。"""
        self.combo_manual_window.setToolTip(title)
        if self._captured_image is not None and title != self._captured_window_title:
            self._dirty = True
        self._sync_region_ui()

    def _mark_dirty(self, _text: str = "") -> None:
        """记录用户输入变更。"""
        self._dirty = True

    def _ensure_hider(self) -> AppWindowCaptureHider:
        """返回绑定到所属顶层窗口的截图临时避让器。"""
        host = self.window() or self
        if self._window_hider is None or self._window_hider._anchor is not host:
            self._window_hider = AppWindowCaptureHider(host)
        return self._window_hider

    def _capture_window(self) -> None:
        """临时移出配置中心窗口并截取目标游戏画面，完成后恢复显示。"""
        if self._capturing:
            return
        window_title = self.combo_manual_window.currentText().strip()
        if not window_title:
            self.combo_manual_window.setFocus()
            QMessageBox.warning(self, "截图失败", "截图失败，请先选择目标游戏窗口。")
            return

        hider = self._ensure_hider()
        self._capturing = True
        self.btn_capture.setEnabled(False)
        try:
            hider.hide_for_capture()
            image = capture_window_by_title(window_title)
        except Exception as exc:
            hider.restore()
            QMessageBox.warning(self, "截图失败", str(exc))
            return
        finally:
            hider.restore()
            self._capturing = False
            self.btn_capture.setEnabled(True)

        if image is None:
            QMessageBox.warning(self, "提示", "截图失败，请确认目标游戏窗口可见且未被最小化")
            return

        self._ingest_captured_image(window_title, image)

    def _ingest_captured_image(self, window_title: str, image: Image.Image) -> bool:
        """将新截取的画面合入参考图队列（超出上限按 FIFO 覆盖最早一张）并刷新画布。

        Args:
            window_title: 截图来源窗口标题。
            image: 刚捕获的 PIL 图像。

        Returns:
            同窗口追加且触发了满上限覆盖最早一张时返回 True，否则 False。
        """
        limit = max(1, int(self._config_store.current.layout_reference_limit))
        overwritten = False
        same_window = self._captured_window_title == window_title
        if same_window and (self._captured_image is not None or self._draft_normalized):
            if self._captured_image is not None:
                self._sync_draft_from_canvas()
            overwritten = len(self._reference_images) >= limit
            images = [*self._reference_images, image][-limit:]
            normalized = dict(self._draft_normalized)
        else:
            normalized = {}
            if self._editing_layout_name is None:
                normalized = dict(DEFAULT_MANUAL_LAYOUT_TEMPLATE)
            elif self._captured_image is None:
                cfg = get_layout_config(self._editing_layout_name or "", config_store=self._config_store)
                if cfg and cfg[0] == window_title and isinstance(cfg[1], dict):
                    normalized = dict(cfg[1])
            images = [image]
        self._set_reference_images(images, window_title, normalized)
        cfg = get_layout_config(self._editing_layout_name or "", config_store=self._config_store)
        if self._editing_layout_name and cfg and cfg[0] == window_title:
            self._persist_appended_reference(self._editing_layout_name, image)
        self._sync_region_ui()
        return overwritten

    def start_floating_capture(self) -> None:
        """临时隐藏配置中心及悬浮记牌器等本程序全部其他窗口，仅留迷你置顶悬浮条供边玩边采图。"""
        if self._capturing or self._floating_bar is not None:
            return
        window_title = self.combo_manual_window.currentText().strip()
        if not window_title:
            self.combo_manual_window.setFocus()
            QMessageBox.warning(self, "截图失败", "截图失败，请先选择目标游戏窗口。")
            return
        limit = max(1, int(self._config_store.current.layout_reference_limit))
        current_count = len(self._reference_images) if self._captured_window_title == window_title else 0
        bar = FloatingCaptureBar(
            window_title=window_title,
            count=current_count,
            limit=limit,
            tokens=self._tokens,
            parent=None,
        )
        bar.capture_requested.connect(self._capture_from_floating_bar)
        bar.finished_requested.connect(self.stop_floating_capture)
        self._floating_bar = bar
        self._floating_target_title = window_title
        host = self.window()
        self._floating_host = host
        hidden_windows: list[QWidget] = []
        skip_types = (Qt.WindowType.ToolTip, Qt.WindowType.Popup, Qt.WindowType.SplashScreen)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            for widget in app.topLevelWidgets():
                if (
                    widget is None
                    or widget is bar
                    or not shiboken6.isValid(widget)
                    or not widget.isVisible()
                    or widget.windowType() in skip_types
                ):
                    continue
                hidden_windows.append(widget)
                widget.hide()
        elif host is not None and host is not self and host.isVisible():
            hidden_windows.append(host)
            host.hide()
        self._floating_hidden_windows = hidden_windows
        bar.show()
        bar.raise_()

    def _capture_from_floating_bar(self) -> None:
        """在悬浮条模式下静默截取目标窗口并更新计数，不弹出模态弹窗打断牌局。"""
        bar = self._floating_bar
        if self._capturing or bar is None:
            return
        window_title = self._floating_target_title
        self._capturing = True
        bar.set_busy(True)
        hider = AppWindowCaptureHider(bar)
        try:
            hider.hide_for_capture()
            image = capture_window_by_title(window_title)
        except Exception:
            hider.restore()
            bar.show_capture_error("截图失败")
            return
        finally:
            hider.restore()
            self._capturing = False
            if self._floating_bar is bar:
                bar.set_busy(False)

        if image is None:
            bar.show_capture_error("未找到窗口")
            return
        overwritten = self._ingest_captured_image(window_title, image)
        self._dirty = True
        limit = max(1, int(self._config_store.current.layout_reference_limit))
        bar.show_capture_success(len(self._reference_images), limit, overwritten=overwritten)

    def stop_floating_capture(self, *, restore_host: bool = True) -> None:
        """关闭迷你悬浮采图条，按需恢复采图前隐藏的窗口并自适应刷新画布。

        Args:
            restore_host: 为 True 时重新显示采图前隐藏的窗口，并将配置中心置前激活。
        """
        bar = self._floating_bar
        host = self._floating_host
        hidden_windows = self._floating_hidden_windows
        self._floating_bar = None
        self._floating_host = None
        self._floating_hidden_windows = []
        self._floating_target_title = ""
        if bar is not None:
            bar.hide()
            bar.deleteLater()
        if restore_host:
            for widget in hidden_windows:
                if widget is not host and shiboken6.isValid(widget):
                    widget.show()
            if host is not None and host is not self and shiboken6.isValid(host):
                host.show()
                host.raise_()
                host.activateWindow()
        if self._captured_image is not None:
            self._fit_timer.start(0)
        self._sync_region_ui()

    def _sync_draft_from_canvas(self) -> None:
        """将当前画布上的像素矩形同步回归一化草稿。"""
        width, height = self.canvas.image_size
        if width <= 0 or height <= 0:
            return
        rects = self.canvas.get_rects()
        self._draft_normalized = {
            key: normalize_rect(rect, width, height)
            for key, rect in rects.items()
            if key in REGION_KEYS
        }

    def _set_reference_images(
        self,
        images: list[Image.Image],
        window_title: str,
        normalized: dict[str, tuple[float, float, float, float]],
    ) -> None:
        """加载参考图列表并默认显示最新一张，同时按归一化坐标恢复五区。"""
        self._reference_images = list(images)
        self._reference_index = len(self._reference_images) - 1
        self._captured_window_title = window_title
        self._reference_warning = ""
        self._draft_normalized = {
            key: tuple(float(v) for v in normalized[key])
            for key in REGION_KEYS
            if key in normalized and isinstance(normalized[key], (tuple, list)) and len(normalized[key]) == 4
        }
        self._display_current_reference()

    def _display_current_reference(self) -> None:
        """将当前参考图绘制到画布并叠加保留的五区矩形。"""
        if not 0 <= self._reference_index < len(self._reference_images):
            self._captured_image = None
            self.canvas.clear_image()
            self._sync_region_ui()
            return
        image = self._reference_images[self._reference_index]
        self._captured_image = image
        self.canvas.clear_rects()
        self.canvas.set_pixmap_from_pil(image, self.canvas_scroll.viewport().size())
        width, height = image.size
        restored: dict[str, tuple[int, int, int, int]] = {}
        for key in REGION_KEYS:
            if key in self._draft_normalized:
                try:
                    restored[key] = denormalize_rect(self._draft_normalized[key], width, height)
                except (TypeError, ValueError):
                    continue
        self.canvas.set_rects(restored)
        self._fit_timer.start(0)
        self._sync_region_ui()

    def _switch_reference_image(self, delta: int) -> None:
        """前后切换当前参考截图并保留已有框选草稿。"""
        if not self._reference_images:
            return
        target = self._reference_index + delta
        if not 0 <= target < len(self._reference_images):
            return
        self._sync_draft_from_canvas()
        self._reference_index = target
        self._display_current_reference()

    def _delete_current_reference(self) -> None:
        """删除当前显示的参考图，编辑已有布局时同步更新本机缓存。"""
        if not 0 <= self._reference_index < len(self._reference_images):
            return
        self._sync_draft_from_canvas()
        self._reference_images.pop(self._reference_index)
        self._reference_index = (
            min(self._reference_index, len(self._reference_images) - 1) if self._reference_images else -1
        )
        cfg = get_layout_config(self._editing_layout_name or "", config_store=self._config_store)
        if self._editing_layout_name and cfg and cfg[0] == self._captured_window_title:
            if self._reference_images:
                self._persist_reference_images(self._editing_layout_name)
            else:
                try:
                    delete_reference_images(self._editing_layout_name, config_store=self._config_store)
                    self._reference_warning = ""
                except (OSError, ValueError) as exc:
                    self._reference_warning = f"参考图缓存删除失败：{exc}"
        self._display_current_reference()

    def _persist_appended_reference(self, layout_name: str, image: Image.Image) -> None:
        """立即追加缓存单张参考图，失败时保留草稿并提示原因。"""
        if not self._captured_window_title:
            return
        try:
            append_reference_image(
                layout_name, self._captured_window_title, image, config_store=self._config_store,
            )
            self._reference_warning = ""
        except (OSError, ValueError) as exc:
            self._reference_warning = f"参考图缓存失败，下次可能需要重新截图：{exc}"

    def _persist_reference_images(self, layout_name: str) -> None:
        """保存当前会话全部参考图，失败时仅提示不丢草稿。"""
        if not self._reference_images or not self._captured_window_title:
            return
        try:
            save_reference_images(
                layout_name, self._captured_window_title, self._reference_images, config_store=self._config_store,
            )
            self._reference_warning = ""
        except (OSError, ValueError) as exc:
            self._reference_warning = f"参考图缓存失败，下次可能需要重新截图：{exc}"

    def _on_region_selected(self, index: int) -> None:
        """点击右侧五色块清单项时切换当前绘制牌区。"""
        if not 0 <= index < len(REGION_KEYS):
            return
        self._active_region_key = REGION_KEYS[index]
        self.canvas.set_active_key(self._active_region_key)
        self._sync_region_ui()

    def _on_canvas_rect_changed(self, _key: str) -> None:
        """画布框选更新后同步草稿与五区完成状态。"""
        self._dirty = True
        self._sync_draft_from_canvas()
        self._sync_region_ui()

    def _clear_current_region(self) -> None:
        """清除当前选中牌区的框选矩形。"""
        rects = self.canvas.get_rects()
        if self._active_region_key in rects:
            self._dirty = True
            del rects[self._active_region_key]
            self._draft_normalized.pop(self._active_region_key, None)
            self.canvas.set_rects(rects)
        self._sync_region_ui()

    def _sync_region_ui(self) -> None:
        """刷新五色块清单勾选状态、参考图按钮、提示文案与保存按钮可用性。"""
        rects = self.canvas.get_rects()
        done = sum(1 for key in REGION_KEYS if key in rects)
        self.progress_badge.set_status(
            f"{done} / {len(REGION_KEYS)}",
            "success" if done == len(REGION_KEYS) else "warning",
            self._tokens,
        )
        for key, btn in self._region_buttons.items():
            btn.set_completed(key in rects, self._tokens)

        captured = self._captured_image is not None
        matches = captured and self.combo_manual_window.currentText().strip() == self._captured_window_title
        total_refs = len(self._reference_images)
        current_no = self._reference_index + 1 if total_refs > 0 and 0 <= self._reference_index < total_refs else 0
        self.lbl_reference_counter.setText(f"参考图 {current_no} / {total_refs}")
        self.btn_prev_reference.setEnabled(bool(matches) and self._reference_index > 0)
        self.btn_next_reference.setEnabled(bool(matches) and 0 <= self._reference_index < total_refs - 1)
        self.btn_delete_reference.setEnabled(bool(matches) and 0 <= self._reference_index < total_refs)

        complete = matches and all(region in rects for region in REGION_KEYS)
        missing_names = [REGION_NAME_CN[k] for k in REGION_KEYS if k not in rects]
        if self._mode == "manual":
            # 防呆设计：保存按钮保持可点击，未就绪时点击会给出明确下一步提示。
            self.btn_save.setEnabled(not self._saving and not self._capturing)
            if not captured:
                self.btn_save.setToolTip("请先点击上方「截取画面」获取目标窗口截图")
            elif not matches:
                self.btn_save.setToolTip("目标窗口已变更，请先点击「截取画面」重新截图")
            elif missing_names:
                self.btn_save.setToolTip("还差未框选牌区：" + "、".join(missing_names))
            else:
                self.btn_save.setToolTip("全部五个牌区已就绪，点击保存布局")
        self.btn_clear_region.setEnabled(bool(matches))
        self.canvas.setEnabled(bool(matches))

        if captured and not matches:
            hint = "目标窗口已变化，请重新截取画面。"
        elif complete:
            hint = "五个牌区已就绪，点击右下角「保存布局」即可生效。"
        elif captured:
            hint = "点选尚未完成的牌区，在左侧画面上拖拽框选。"
        else:
            hint = "请先选择目标窗口并点击「截取画面」。"
        if self._reference_warning:
            hint = f"{hint}\n{self._reference_warning}"
        self.lbl_editor_status.setText(hint)

        rect = rects.get(self._active_region_key)
        active_name = REGION_NAME_CN.get(self._active_region_key, self._active_region_key)
        if not rect or not self._captured_image:
            self.lbl_coord_summary.setText(f"当前：{active_name}（未框选）")
            self.lbl_coord_summary.setToolTip("")
            return
        w, h = self.canvas.image_size
        norm = normalize_rect(rect, w, h)
        self.lbl_coord_summary.setText(f"当前：{active_name}（已框选）")
        self.lbl_coord_summary.setToolTip(
            f"像素：({rect[0]}, {rect[1]}, {rect[2]}, {rect[3]})\n"
            f"归一化：({norm[0]:.4f}, {norm[1]:.4f}, {norm[2]:.4f}, {norm[3]:.4f})"
        )

    def _fit_canvas_to_viewport(self) -> None:
        """按当前视口等比缩放画布。"""
        if self._captured_image is None:
            return
        viewport = self.canvas_scroll.viewport().size()
        self.canvas.fit_to_viewport(viewport.width(), viewport.height())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """监听画布视口尺寸变化并自动重算缩放。"""
        if watched is self.canvas_scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_timer.start(0)
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """支持 Esc 返回及手动模式下的左右方向键切换参考图。"""
        if event.key() == Qt.Key.Key_Escape:
            self.request_back()
            event.accept()
            return
        if self._mode == "manual" and not self.edit_manual_name.hasFocus():
            if event.key() == Qt.Key.Key_Left and self.btn_prev_reference.isEnabled():
                self._switch_reference_image(-1)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Right and self.btn_next_reference.isEnabled():
                self._switch_reference_image(1)
                event.accept()
                return
        super().keyPressEvent(event)

    def confirm_discard(self) -> bool:
        """有未保存修改时确认是否放弃，截图进行中禁止退出。

        Returns:
            可以安全离开当前编辑会话时为 True。
        """
        if self._capturing:
            return False
        if self.is_floating_capturing:
            self.stop_floating_capture(restore_host=True)
        if not self._dirty:
            return True
        answer = QMessageBox.question(
            self,
            "未保存修改",
            "放弃当前未保存的布局修改？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        self._dirty = False
        return True

    def request_back(self) -> None:
        """点击返回或取消时，通过未保存校验后发射 ``back_requested``。"""
        if self.confirm_discard():
            self.back_requested.emit()

    def _on_save_clicked(self) -> None:
        """按当前模式校验并保存手动布局或提交自动布局草稿。"""
        if self._mode == "manual":
            self._save_manual_layout()
        else:
            self._save_auto_layout()

    def _build_normalized_layout(self) -> tuple[dict[str, tuple[float, float, float, float]] | None, str | None]:
        """校验五区框选完整性与目标窗口一致性。"""
        if self._captured_image is None:
            return None, "请先截取画面"
        if self.combo_manual_window.currentText().strip() != self._captured_window_title:
            return None, "目标窗口已更改，请重新截取画面后保存"
        rects = self.canvas.get_rects()
        missing = [REGION_NAME_CN[k] for k in REGION_KEYS if k not in rects]
        if missing:
            return None, "缺少区域：" + "、".join(missing)
        w, h = self.canvas.image_size
        normalized = normalize_layout(rects, w, h)
        ok, msg = validate_normalized_layout(normalized)
        if not ok:
            return None, msg
        return normalized, None

    def _save_manual_layout(self) -> None:
        """原子保存手动布局与参考图缓存；缺少前置步骤时给出明确引导提示。"""
        if self._saving or self._capturing:
            return
        layout_name = self.edit_manual_name.text().strip()
        if not layout_name:
            self.edit_manual_name.setFocus()
            QMessageBox.information(self, "请先完善配置", "请先在上方填写「布局名称」。")
            return
        window_title = self.combo_manual_window.currentText().strip()
        if not window_title:
            self.combo_manual_window.setFocus()
            QMessageBox.information(
                self,
                "请先完善配置",
                "请先在上方选择「目标窗口」（如未列出请先打开游戏窗口后重新展开下拉框）。",
            )
            return
        if self._captured_image is None:
            QMessageBox.information(
                self,
                "请先截取画面",
                "当前还没有目标窗口画面。\n\n请先点击上方「截取画面」按钮获取截图，并确认右侧 5 个牌区全部框选后再保存。",
            )
            return
        if window_title != self._captured_window_title:
            QMessageBox.information(
                self,
                "请重新截取画面",
                f"目标窗口已切换为「{window_title}」。\n\n请先点击上方「截取画面」按钮重新截取该窗口画面后再保存。",
            )
            return
        rects = self.canvas.get_rects()
        missing_keys = [k for k in REGION_KEYS if k not in rects]
        if missing_keys:
            first_key = missing_keys[0]
            first_idx = REGION_KEYS.index(first_key)
            self._region_buttons[first_key].setChecked(True)
            self._on_region_selected(first_idx)
            missing_text = "、".join(REGION_NAME_CN[k] for k in missing_keys)
            QMessageBox.information(
                self,
                "牌区尚未框选完成",
                f"还差 {len(missing_keys)} 个牌区未框选：{missing_text}。\n\n"
                f"已为你自动选中「{REGION_NAME_CN[first_key]}」，请在左侧画面上拖拽框选完全部 5 个牌区后再点击保存。",
            )
            return
        normalized, error = self._build_normalized_layout()
        if error or normalized is None:
            QMessageBox.warning(self, "无法保存", error or "布局无效")
            return
        existing = self._config_store.current.window_layouts.get(layout_name)
        if existing is not None and existing.get("mode", "manual") == "auto":
            QMessageBox.warning(self, "名称已使用", "已有同名自动布局，请为手动布局换一个名称。")
            return
        if existing is not None and layout_name != self._editing_layout_name:
            answer = QMessageBox.question(
                self,
                "覆盖已有布局",
                f"布局“{layout_name}”已存在，是否覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        confirm = QMessageBox.question(
            self,
            "确认保存布局",
            "请再次确认 5 个牌区框已完整框住所有牌（包括满手牌、底牌及三家出牌最大范围）。\n\n确认无误并保存吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self._saving = True
        self.btn_save.setEnabled(False)
        try:
            save_layout(layout_name, window_title, normalized, False, config_store=self._config_store)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        finally:
            self._saving = False
            self._sync_region_ui()

        set_current = bool(self.switch_set_current.isChecked())
        self._persist_reference_images(layout_name)
        if self._reference_warning:
            QMessageBox.warning(self, "布局已保存", self._reference_warning)
        self._dirty = False
        self.manual_saved.emit(layout_name, set_current)

    def _save_auto_layout(self) -> None:
        """校验自动布局草稿；缺项时明确提示下一步操作，通过后提交后端确认落盘。"""
        if self._saving or self._capturing:
            return
        name = self.edit_auto_name.text().strip()
        if not name:
            self.edit_auto_name.setFocus()
            QMessageBox.information(self, "请先完善配置", "请先填写「布局名称」。")
            return
        title = self.combo_auto_window.currentText().strip()
        if not title:
            self.combo_auto_window.setFocus()
            QMessageBox.information(
                self,
                "请先完善配置",
                "请先选择「目标游戏窗口」（如未列出请先打开游戏窗口后重新展开下拉框）。",
            )
            return
        existing = self._config_store.current.window_layouts.get(name)
        if existing is not None and existing.get("mode", "manual") != "auto":
            QMessageBox.warning(self, "名称已使用", "已有同名手动布局，请为自动布局换一个名称。")
            return
        if existing is not None and name != self._editing_layout_name:
            answer = QMessageBox.question(
                self,
                "覆盖自动布局",
                f"已存在“{name}”，是否覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._dirty = False
        self.auto_saved.emit(name, title)
