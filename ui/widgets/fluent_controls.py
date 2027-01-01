# -*- coding: utf-8 -*-
"""现代化桌面控制中心复用的纯控件集合。

包含品牌徽标、状态胶囊、分段选择器、设置卡片、侧边导航按钮、
布局预设卡片、自绘箭头下拉框以及无原生贴图依赖的浮点步进控件。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme.icons import line_icon
from ui.theme.tokens import ThemeTokens, resolve_theme_tokens


class BrandMarkWidget(QWidget):
    """矢量绘制的应用品牌徽章，在任意 DPI 下保持清晰锐利。"""

    def __init__(self, accent_color: str = "#2563EB", parent: QWidget | None = None) -> None:
        """创建 34×34 逻辑像素的品牌圆角徽标。

        Args:
            accent_color: 主强调色十六进制字符串。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self._accent = QColor(accent_color)
        self.setFixedSize(34, 34)

    def set_accent(self, accent_color: str) -> None:
        """切换主题强调色并重绘。

        Args:
            accent_color: 新的强调色十六进制字符串。
        """
        self._accent = QColor(accent_color)
        self.update()

    def paintEvent(self, _event) -> None:
        """绘制带轻微渐变底色与简洁牌面几何轮廓的徽标。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0.0, self._accent.lighter(115))
        grad.setColorAt(1.0, self._accent.darker(115))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawRoundedRect(rect, 9, 9)

        # 绘制两张交叠的极简扑克牌剪影
        painter.setPen(QPen(QColor(255, 255, 255, 165), 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(8, 8, 12, 16), 2.5, 2.5)
        painter.setPen(QPen(QColor(255, 255, 255, 245), 1.6))
        painter.setBrush(QColor(255, 255, 255, 36))
        painter.drawRoundedRect(QRectF(13, 10, 12.5, 16.5), 2.5, 2.5)
        painter.end()


class StatusBadge(QFrame):
    """带彩色圆点的现代胶囊状态徽章。"""

    def __init__(self, text: str, tone: str = "neutral", parent: QWidget | None = None) -> None:
        """创建状态胶囊。

        Args:
            text: 展示文案。
            tone: ``neutral`` / ``info`` / ``success`` / ``warning`` / ``danger`` / ``purple``。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self._tone = tone
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 9, 2)
        layout.setSpacing(5)
        self._dot = QFrame(self)
        self._dot.setFixedSize(7, 7)
        self._label = QLabel(text, self)
        self._label.setStyleSheet("font-size: 11px; font-weight: 600; background: transparent; border: none;")
        layout.addWidget(self._dot)
        layout.addWidget(self._label)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.apply_theme(resolve_theme_tokens(self))

    def set_status(self, text: str, tone: str, tokens: ThemeTokens | None = None) -> None:
        """更新徽章文字与语义色调。

        Args:
            text: 新文案。
            tone: 语义色调键。
            tokens: 可选当前主题令牌。
        """
        self._tone = tone
        self._label.setText(text)
        self.apply_theme(tokens or resolve_theme_tokens(self))

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """按主题令牌刷新胶囊配色。

        Args:
            tokens: 当前明暗主题配色令牌。
        """
        mapping = {
            "success": (tokens.success_dot, tokens.success_bg, tokens.success_text),
            "warning": (tokens.warning_dot, tokens.warning_bg, tokens.warning_text),
            "danger": (tokens.danger_dot, tokens.danger_bg, tokens.danger_text),
            "info": (tokens.accent, tokens.accent_soft_bg, tokens.accent_soft_text),
            "purple": (tokens.purple_text, tokens.purple_bg, tokens.purple_text),
            "neutral": (tokens.text_muted, tokens.subtle_bg, tokens.text_secondary),
        }
        dot, bg, fg = mapping.get(self._tone, mapping["neutral"])
        self.setStyleSheet(f"StatusBadge {{ background-color: {bg}; border-radius: 10px; border: none; }}")
        self._dot.setStyleSheet(f"background-color: {dot}; border-radius: 3px; border: none;")
        self._label.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {fg}; background: transparent; border: none;"
        )


class SegmentedControl(QFrame):
    """现代胶囊分段选择器，用于高频二选一或三选一配置。"""

    index_changed = Signal(int)

    def __init__(self, labels: Sequence[str], parent: QWidget | None = None) -> None:
        """按文案序列构造分段按钮组。

        Args:
            labels: 选项显示文案序列（至少 1 项）。
            parent: 可选父控件。

        Raises:
            ValueError: ``labels`` 为空。
        """
        if not labels:
            raise ValueError("SegmentedControl 至少需要一个选项")
        super().__init__(parent)
        self.setObjectName("SegmentedTrack")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[QPushButton] = []
        for idx, text in enumerate(labels):
            btn = QPushButton(text, self)
            btn.setObjectName("SegmentButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(btn, idx)
            layout.addWidget(btn)
            self._buttons.append(btn)
        self._buttons[0].setChecked(True)
        self._group.idClicked.connect(self._on_clicked)
        self._current_index = 0
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _on_clicked(self, index: int) -> None:
        """点击切换不同分段时发射 ``index_changed`` 信号。

        Args:
            index: 被点击的分段下标。
        """
        if index != self._current_index:
            self._current_index = index
            self.index_changed.emit(index)

    @property
    def current_index(self) -> int:
        """返回当前选中的分段下标。"""
        return self._current_index

    @property
    def labels(self) -> list[str]:
        """返回所有分段选项文案。"""
        return [btn.text() for btn in self._buttons]

    def set_current_index_silently(self, index: int) -> None:
        """静默回显分段索引，不触发变更信号。

        Args:
            index: 目标下标；越界时忽略。
        """
        if not 0 <= index < len(self._buttons):
            return
        self._current_index = index
        self._group.blockSignals(True)
        self._buttons[index].setChecked(True)
        self._group.blockSignals(False)

    def button(self, index: int) -> QPushButton:
        """返回指定下标的分段按钮（便于单测触发点击）。

        Args:
            index: 分段下标。

        Returns:
            对应的 ``QPushButton``。
        """
        return self._buttons[index]


class SettingsCard(QFrame):
    """带柔和圆角、细边框与内部分隔线的设置分组卡片。"""

    def __init__(self, title: str = "", parent: QWidget | None = None) -> None:
        """初始化卡片容器。

        Args:
            title: 可选分组标题，为空时不占位。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self.setObjectName("FluentCard")
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(18, 14, 18, 14)
        self._outer.setSpacing(0)
        self._row_count = 0
        if title:
            title_lbl = QLabel(title, self)
            title_lbl.setObjectName("CardSectionTitle")
            self._outer.addWidget(title_lbl)
            self._outer.addSpacing(8)

    def add_setting_row(
        self,
        title: str,
        description: str,
        control: QWidget,
    ) -> QWidget:
        """添加一行紧凑的单行设置项：左侧标题 + 悬停问号提示，右侧对齐交互控件。

        Args:
            title: 设置项主名称。
            description: 鼠标悬停到问号徽章或标题上显示的详细说明。
            control: 放置在右侧的交互控件。

        Returns:
            构建好的行容器控件。
        """
        if self._row_count > 0:
            divider = QFrame(self)
            divider.setObjectName("CardDivider")
            self._outer.addWidget(divider)
        row_widget = QWidget(self)
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 9, 0, 9)
        row_layout.setSpacing(8)

        lbl_title = QLabel(title, row_widget)
        lbl_title.setObjectName("SettingRowTitle")
        row_layout.addWidget(lbl_title)
        if description:
            lbl_title.setToolTip(description)
            help_badge = QLabel("?", row_widget)
            help_badge.setObjectName("SettingHelpBadge")
            help_badge.setFixedSize(17, 17)
            help_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            help_badge.setToolTip(description)
            help_badge.setCursor(Qt.CursorShape.WhatsThisCursor)
            row_layout.addWidget(help_badge)

        row_layout.addStretch(1)
        row_layout.addWidget(control, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._outer.addWidget(row_widget)
        self._row_count += 1
        return row_widget

    def add_body_widget(self, widget: QWidget) -> None:
        """向卡片内追加自定义内容控件。

        Args:
            widget: 任意子控件。
        """
        self._outer.addWidget(widget)


class SidebarNavButton(QPushButton):
    """左侧栏带图标与左侧激活指示条的导航按钮。"""

    def __init__(self, text: str, icon_name: str, parent: QWidget | None = None) -> None:
        """创建侧边导航项。

        Args:
            text: 导航名称。
            icon_name: ``ui.theme.icons.line_icon`` 支持的图标名。
            parent: 可选父控件。
        """
        super().__init__(f"  {text}", parent)
        self._icon_name = icon_name
        self._accent = QColor("#2563EB")
        self.setObjectName("SidebarNavButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(16, 16))
        self.setMinimumHeight(38)

    def refresh_icon(self, tokens: ThemeTokens) -> None:
        """根据当前选中状态与明暗主题刷新矢量图标与激活条颜色。

        Args:
            tokens: 当前主题配色令牌。
        """
        self._accent = QColor(tokens.accent)
        color = QColor(tokens.accent if self.isChecked() else tokens.text_secondary)
        self.setIcon(line_icon(self._icon_name, color))
        self.update()

    def paintEvent(self, event) -> None:
        """绘制默认样式并在选中时叠画左侧 3px 圆角激活指示条。"""
        super().paintEvent(event)
        if self.isChecked():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._accent)
            bar_h = max(14, self.height() - 18)
            y = (self.height() - bar_h) / 2.0
            painter.drawRoundedRect(QRectF(2.5, y, 3.0, bar_h), 1.5, 1.5)
            painter.end()


class _RadioIndicator(QWidget):
    """卡片左侧的圆形选中勾选指示器。"""

    def __init__(self, selected: bool, accent: str, border: str, parent: QWidget | None = None) -> None:
        """初始化选中圆环。

        Args:
            selected: 当前是否选中。
            accent: 强调色。
            border: 未选中描边色。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self._selected = selected
        self._accent = QColor(accent)
        self._border = QColor(border)
        self.setFixedSize(20, 20)

    def paintEvent(self, _event) -> None:
        """绘制实心蓝底白勾或空心圆环。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._accent)
            painter.drawEllipse(QRectF(1.5, 1.5, 17, 17))
            pen = QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(6, 10, 9, 13)
            painter.drawLine(9, 13, 14, 7)
        else:
            painter.setPen(QPen(self._border, 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(2, 2, 16, 16))
        painter.end()


class LayoutPresetCard(QFrame):
    """用于大厅首页的可点击布局预设卡片，内置编辑与删除图标按钮。"""

    selected = Signal(str)
    edit_clicked = Signal(str)
    delete_clicked = Signal(str)

    def __init__(
        self,
        name: str,
        mode: str,
        window_title: str,
        is_selected: bool,
        tokens: ThemeTokens,
        *,
        is_placeholder: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        """构造单个布局卡片。

        Args:
            name: 布局名称。
            mode: ``manual`` 或 ``auto``。
            window_title: 目标游戏窗口标题。
            is_selected: 是否为当前活动布局。
            tokens: 当前明暗主题配色令牌。
            is_placeholder: 是否为未配置占位项。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self.layout_name = name
        self.setObjectName("LayoutPresetCard")
        self.setProperty("selected", "true" if is_selected else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 12, 12)
        row.setSpacing(12)

        row.addWidget(_RadioIndicator(is_selected, tokens.accent, tokens.border_strong, self))

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(4)

        top_line = QHBoxLayout()
        top_line.setContentsMargins(0, 0, 0, 0)
        top_line.setSpacing(8)
        lbl_name = QLabel(name, self)
        lbl_name.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {tokens.text_primary}; background: transparent;"
        )
        top_line.addWidget(lbl_name)

        mode_badge = StatusBadge(
            "待新建" if is_placeholder else ("自动布局" if mode == "auto" else "手动框选"),
            "warning" if is_placeholder else ("purple" if mode == "auto" else "info"),
            self,
        )
        mode_badge.apply_theme(tokens)
        top_line.addWidget(mode_badge)
        top_line.addStretch(1)
        info_col.addLayout(top_line)

        subtitle_text = (
            "尚未绑定真实游戏窗口，请点击上方「新建手动布局」或「新建自动布局」"
            if is_placeholder
            else f"目标窗口：{window_title or '未设置'}"
        )
        lbl_win = QLabel(subtitle_text, self)
        lbl_win.setStyleSheet(f"font-size: 12px; color: {tokens.text_muted}; background: transparent;")
        lbl_win.setWordWrap(False)
        info_col.addWidget(lbl_win)

        row.addLayout(info_col, 1)

        icon_color = QColor(tokens.text_secondary)
        self.btn_edit = QToolButton(self)
        self.btn_edit.setObjectName("CardIconAction")
        self.btn_edit.setIcon(line_icon("edit", icon_color))
        self.btn_edit.setIconSize(QSize(16, 16))
        self.btn_edit.setToolTip("编辑此布局")
        self.btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit.clicked.connect(lambda: self.edit_clicked.emit(self.layout_name))
        row.addWidget(self.btn_edit)

        self.btn_delete = QToolButton(self)
        self.btn_delete.setObjectName("CardIconAction")
        self.btn_delete.setIcon(line_icon("delete", icon_color))
        self.btn_delete.setIconSize(QSize(16, 16))
        self.btn_delete.setToolTip("删除此布局")
        self.btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete.clicked.connect(lambda: self.delete_clicked.emit(self.layout_name))
        row.addWidget(self.btn_delete)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """点击卡片主体区域时选中该布局。

        Args:
            event: 鼠标按下事件。
        """
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.layout_name)
        super().mousePressEvent(event)


class FluentComboBox(QComboBox):
    """自绘矢量下拉箭头的现代下拉框，避免不同 Windows 主题丢失默认下拉箭头。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        on_before_popup: Callable[[], None] | None = None,
    ) -> None:
        """初始化下拉框并设置统一对象名。

        Args:
            parent: 可选父控件。
            on_before_popup: 可选回调，每次展开下拉列表前自动触发（如实时刷新窗口列表）。
        """
        super().__init__(parent)
        self._on_before_popup = on_before_popup
        self.setObjectName("FluentCombo")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def showPopup(self) -> None:
        """展开下拉框前按需触发刷新回调，确保列表始终反映最新状态。"""
        if self._on_before_popup is not None:
            self._on_before_popup()
        super().showPopup()

    def paintEvent(self, event) -> None:
        """先绘制标准样式，再在右侧自绘清晰抗锯齿下拉箭头。

        Args:
            event: Qt 绘制事件。
        """
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tokens = resolve_theme_tokens(self)
        color = QColor(tokens.text_secondary if self.isEnabled() else tokens.text_muted)
        pen = QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx = self.width() - 13.0
        cy = self.height() / 2.0
        painter.drawLine(int(cx - 3.5), int(cy - 1.5), int(cx), int(cy + 2.0))
        painter.drawLine(int(cx), int(cy + 2.0), int(cx + 3.5), int(cy - 1.5))
        painter.end()


class FluentDoubleStepper(QFrame):
    """自带清晰减/加按钮的现代浮点步进控件，不依赖 Windows 原生 SpinBox 箭头贴图。

    Attributes:
        editingFinished: 手动输入完成或点击减/加按钮后发射。
    """

    editingFinished = Signal()

    def __init__(
        self,
        *,
        minimum: float = 0.1,
        maximum: float = 1024.0,
        decimals: int = 2,
        step: float = 0.5,
        suffix: str = "",
        parent: QWidget | None = None,
    ) -> None:
        """构造无原生箭头依赖的复合步进输入控件。

        Args:
            minimum: 允许最小值。
            maximum: 允许最大值。
            decimals: 小数位数。
            step: 每次点击减/加按钮的步进值。
            suffix: 数值后缀（如 ``" GiB"``）。
            parent: 可选父控件。
        """
        super().__init__(parent)
        self.setObjectName("FluentStepper")
        self.setFixedHeight(32)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)

        self.btn_minus = QToolButton(self)
        self.btn_minus.setObjectName("FluentStepperBtn")
        self.btn_minus.setText("−")
        self.btn_minus.setFixedSize(26, 24)
        self.btn_minus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_minus.setToolTip("减小")
        self.btn_minus.clicked.connect(self._step_down)

        self.spin = QDoubleSpinBox(self)
        self.spin.setObjectName("FluentStepperSpin")
        self.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setRange(minimum, maximum)
        self.spin.setDecimals(decimals)
        self.spin.setSingleStep(step)
        self.spin.setSuffix(suffix)
        self.spin.setKeyboardTracking(False)
        self.spin.setMinimumWidth(82)
        self.spin.editingFinished.connect(self.editingFinished.emit)

        self.btn_plus = QToolButton(self)
        self.btn_plus.setObjectName("FluentStepperBtn")
        self.btn_plus.setText("+")
        self.btn_plus.setFixedSize(26, 24)
        self.btn_plus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_plus.setToolTip("增大")
        self.btn_plus.clicked.connect(self._step_up)

        layout.addWidget(self.btn_minus)
        layout.addWidget(self.spin, 1)
        layout.addWidget(self.btn_plus)

    def _step_down(self) -> None:
        """减小一个步长并立即提交。"""
        self.spin.stepDown()
        self.editingFinished.emit()

    def _step_up(self) -> None:
        """增大一个步长并立即提交。"""
        self.spin.stepUp()
        self.editingFinished.emit()

    def value(self) -> float:
        """返回当前浮点数值。"""
        return float(self.spin.value())

    def setValue(self, value: float) -> None:
        """设置当前浮点数值。

        Args:
            value: 目标数值。
        """
        self.spin.setValue(value)

    def set_value_silently(self, value: float) -> None:
        """静默回显数值，不触发提交信号。

        Args:
            value: 目标数值。
        """
        self.spin.blockSignals(True)
        self.spin.setValue(value)
        self.spin.blockSignals(False)
