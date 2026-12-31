# -*- coding: utf-8 -*-
"""设置对话框复用的通用控件模块。

包含带行内编辑/删除图标的布局下拉视图与代理（``LayoutItemDelegate``、
``LayoutComboView``），以及按设备像素比等比高清绘制的图片标签
（``ResponsiveImageLabel``）。
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QSize,
    QTimer,
    Qt,
)
from PySide6.QtGui import (
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QPixmap,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QListView,
    QSizePolicy,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QToolTip,
    QWidget,
)

import config.settings as settings
from ui.icons import line_icon


class LayoutItemDelegate(QStyledItemDelegate):
    """绘制布局名称及右侧同风格的编辑、删除图标。"""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        """给名称保留省略空间，图标颜色跟随列表选中状态。

        Args:
            painter: Qt 绘图器。
            option: 条目样式。
            index: 条目索引。
        """
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        background = QPalette.ColorRole.Highlight if selected else QPalette.ColorRole.Base
        painter.fillRect(option.rect, option.palette.brush(background))
        text_option = QStyleOptionViewItem(option)
        text_option.rect = option.rect.adjusted(0, 0, -76, 0)
        text_option.textElideMode = Qt.TextElideMode.ElideRight
        super().paint(painter, text_option, index)
        if index.data(Qt.ItemDataRole.DisplayRole) not in settings.WINDOW_LAYOUTS:
            return
        color = option.palette.color(QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text)
        for kind, rect in (
            ("edit", self.get_edit_button_rect(option.rect)),
            ("delete", self.get_delete_button_rect(option.rect)),
        ):
            line_icon(kind, color).paint(painter, rect.adjusted(4, 4, -4, -4))

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> QSize:
        """为两个图标保留足够点击高度。

        Args:
            option: 条目样式。
            index: 条目索引。

        Returns:
            至少 34 逻辑像素高的条目尺寸。
        """
        size = super().sizeHint(option, index)
        size.setHeight(max(34, size.height()))
        return size

    @staticmethod
    def get_delete_button_rect(item_rect: QRect) -> QRect:
        """计算条目右侧垃圾桶的点击区域。

        Args:
            item_rect: 条目矩形。

        Returns:
            28 像素方形区域。
        """
        return QRect(item_rect.right() - 36, item_rect.center().y() - 14, 28, 28)

    @staticmethod
    def get_edit_button_rect(item_rect: QRect) -> QRect:
        """计算垃圾桶左侧的编辑点击区域。

        Args:
            item_rect: 条目矩形。

        Returns:
            28 像素方形区域。
        """
        return LayoutItemDelegate.get_delete_button_rect(item_rect).translated(-30, 0)


class LayoutComboView(QListView):
    """布局下拉列表：图标悬停提示、点击动作与普通选项互不混淆。

    Attributes:
        _pressed_action: 鼠标按下的动作和名称，松开时核对，拖出则取消。
        _pending_action: 收起列表后等待执行的动作。
    """

    def __init__(
        self,
        combo: QComboBox,
        delete_handler: Callable[[str], None],
        parent: QWidget | None = None,
        *,
        edit_handler: Callable[[str], None] | None = None,
    ) -> None:
        """绑定动作，使用子定时器避免在弹出列表事件中直接打开模态框。

        Args:
            combo: 所属下拉控件。
            delete_handler: 删除回调。
            parent: 父控件。
            edit_handler: 编辑指定布局的回调。
        """
        super().__init__(parent)
        self._combo = combo
        self._delete_handler = delete_handler
        self._edit_handler = edit_handler
        self._delegate = LayoutItemDelegate(self)
        self.setItemDelegate(self._delegate)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._pressed_action: tuple[str, str] | None = None
        self._pending_action: tuple[str, str] | None = None
        self._action_timer = QTimer(self)
        self._action_timer.setSingleShot(True)
        self._action_timer.timeout.connect(self._run_action)

    def showEvent(self, event: QShowEvent) -> None:
        """在 Qt 弹出容器安装过滤器之后接管图标点击，防止松开事件被抢先消费。

        Args:
            event: 下拉视图显示事件。
        """
        super().showEvent(event)
        self._pressed_action = None
        self.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """优先处理图标按下及松开，普通行点击仍交给 Qt 选择逻辑。

        Args:
            watched: 事件接收对象，只有视口上的图标点击被接管。
            event: Qt 事件；拖离原图标松开仅取消动作，不切换布局。

        Returns:
            已消费图标事件为 True，其余保持父类处理结果。
        """
        if watched is self.viewport() and isinstance(event, QMouseEvent):
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
                and self._action_at(event.position().toPoint()) is not None
            ):
                self.mousePressEvent(event)
                return True
            if (
                event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and self._pressed_action is not None
            ):
                self.mouseReleaseEvent(event)
                return True
        return super().eventFilter(watched, event)

    def _action_at(self, point: QPoint) -> tuple[str, str] | None:
        """查找指针命中的动作，不把空列表占位项当作布局。

        Args:
            point: 视口坐标。

        Returns:
            动作和布局名，未命中为 None。
        """
        index = self.indexAt(point)
        name = index.data(Qt.ItemDataRole.DisplayRole)
        if not index.isValid() or name not in settings.WINDOW_LAYOUTS:
            return None
        rect = self.visualRect(index)
        if self._delegate.get_edit_button_rect(rect).contains(point) and self._edit_handler is not None:
            return "edit", str(name)
        if self._delegate.get_delete_button_rect(rect).contains(point):
            return "delete", str(name)
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """图标按下时暂存动作，避免误触布局切换。

        Args:
            event: 鼠标事件。
        """
        self._pressed_action = (
            self._action_at(event.position().toPoint())
            if event.button() == Qt.MouseButton.LeftButton
            else None
        )
        if self._pressed_action is not None:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """在同一图标松开才执行，支持拖离取消。

        Args:
            event: 鼠标事件。
        """
        action, self._pressed_action = self._pressed_action, None
        if action is not None:
            if action == self._action_at(event.position().toPoint()):
                self._pending_action = action
                self._combo.hidePopup()
                self._action_timer.start(0)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def viewportEvent(self, event: QEvent) -> bool:
        """在图标上分别显示编辑、删除提示。

        Args:
            event: 视口事件。

        Returns:
            是否处理了该事件。
        """
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            action = self._action_at(event.pos())
            if action:
                QToolTip.showText(event.globalPos(), "编辑" if action[0] == "edit" else "删除", self)
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """提供 F2 编辑和 Delete 删除的键盘入口。

        Args:
            event: 键盘事件。
        """
        name = self.currentIndex().data(Qt.ItemDataRole.DisplayRole)
        if name in settings.WINDOW_LAYOUTS and event.key() in (Qt.Key.Key_F2, Qt.Key.Key_Delete):
            self._pending_action = ("edit" if event.key() == Qt.Key.Key_F2 else "delete", str(name))
            self._combo.hidePopup()
            self._action_timer.start(0)
            event.accept()
            return
        super().keyPressEvent(event)

    def _run_action(self) -> None:
        """收起列表后运行唯一一次动作。"""
        action, self._pending_action = self._pending_action, None
        if action:
            QToolTip.hideText()
            handler = self._edit_handler if action[0] == "edit" else self._delete_handler
            if handler is not None:
                handler(action[1])


class ResponsiveImageLabel(QLabel):
    """在可用区域内等比例缩放并居中显示图片。

    Attributes:
        _source_pixmap: 保留原始分辨率、供每次尺寸变化时重新缩放的图片。
    """

    def __init__(self, pixmap: QPixmap, parent: QWidget | None = None) -> None:
        """创建自适应图片标签，按屏幕缩放倍率以物理像素高清渲染。

        Args:
            pixmap: 原始图片；允许为空以供调用方显示加载错误。
            parent: 可选的 Qt 父控件。

        Raises:
            TypeError: ``pixmap`` 不是 ``QPixmap``，或 ``parent`` 不是 ``QWidget`` 或 ``None``。
        """
        if not isinstance(pixmap, QPixmap):
            raise TypeError("pixmap必须是QPixmap")
        if parent is not None and not isinstance(parent, QWidget):
            raise TypeError("parent必须是QWidget或None")
        super().__init__(parent)
        self._source_pixmap = QPixmap(pixmap)
        self._source_pixmap.setDevicePixelRatio(1.0)
        self.setMinimumSize(1, 1)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._refresh_pixmap()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """控件尺寸变化时按物理像素等比例刷新图片尺寸。

        Args:
            event: Qt 传入的控件尺寸变化事件。
        """
        super().resizeEvent(event)
        self._refresh_pixmap()

    def showEvent(self, event: QShowEvent) -> None:
        """首次展示或切回标签页时按当前屏幕缩放倍率刷新高清图。

        Args:
            event: Qt 传入的显示事件。
        """
        super().showEvent(event)
        self._refresh_pixmap()

    def changeEvent(self, event: QEvent) -> None:
        """跨不同缩放倍率屏幕移动时同步刷新高清图。

        Args:
            event: Qt 传入的状态变更事件。
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self._refresh_pixmap()

    def paintEvent(self, event) -> None:
        """直接使用原始高分辨率图片在目标区域高质量等比绘制，避免高 DPI 二次模糊。

        Args:
            event: Qt 传入的绘制事件。
        """
        if self._source_pixmap.isNull():
            super().paintEvent(event)
            return
        rect = self.contentsRect()
        if rect.width() <= 0 or rect.height() <= 0:
            return
        fitted = self._source_pixmap.size().scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
        x = rect.x() + (rect.width() - fitted.width()) // 2
        y = rect.y() + (rect.height() - fitted.height()) // 2
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(QRect(x, y, fitted.width(), fitted.height()), self._source_pixmap)
        painter.end()

    def _refresh_pixmap(self) -> None:
        """同步逻辑尺寸缓存图并触发高清重绘。"""
        if self._source_pixmap.isNull():
            return
        target_size = self.contentsRect().size()
        if target_size.width() <= 0 or target_size.height() <= 0:
            return
        dpr = max(1.0, float(self.devicePixelRatioF()))
        physical_size = QSize(
            max(1, round(target_size.width() * dpr)),
            max(1, round(target_size.height() * dpr)),
        )
        scaled = self._source_pixmap.scaled(
            physical_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        self._hidpi_pixmap = scaled
        self.setPixmap(scaled)
        self.update()
