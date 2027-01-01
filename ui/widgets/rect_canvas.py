# -*- coding: utf-8 -*-
"""手动布局编辑器画布控件模块。

负责显示截图、按视口等比缩放以及通过鼠标拖拽绘制与调整五个牌区矩形。
"""

from __future__ import annotations

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QWidget

from utils.layout_editor.coord import REGION_KEYS, sanitize_pixel_rect

REGION_NAME_CN: dict[str, str] = {
    "player_hand": "玩家手牌",
    "player_played": "本家出牌",
    "opponent_left": "上家出牌",
    "opponent_right": "下家出牌",
    "landlord_cards": "地主底牌",
}


class RectCanvas(QLabel):
    """显示截图并支持鼠标拖拽框选牌区的画布控件。"""

    rect_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """初始化空白画布。

        Args:
            parent: 可选的 Qt 父控件。
        """
        super().__init__(parent)
        self._base_pixmap: QPixmap | None = None
        self._scaled_pixmap: QPixmap | None = None
        self._display_scale = 1.0
        self._active_key = REGION_KEYS[0]
        self._rects: dict[str, tuple[int, int, int, int]] = {}
        self._drawing = False
        self._start = QPoint()
        self._current = QPoint()
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.setMouseTracking(True)

    @property
    def image_size(self) -> tuple[int, int]:
        """返回原始截图像素尺寸。

        Returns:
            ``(宽, 高)``；未加载截图时为 ``(0, 0)``。
        """
        if not self._base_pixmap:
            return 0, 0
        return self._base_pixmap.width(), self._base_pixmap.height()

    def set_active_key(self, key: str) -> None:
        """切换当前高亮与待框选的牌区键名。

        Args:
            key: 牌区键名。
        """
        self._active_key = key
        self.update()

    def clear_image(self) -> None:
        """清空当前画布图像与框选矩形，用于删除最后一张参考图后复位画布。"""
        self._base_pixmap = None
        self._scaled_pixmap = None
        self._rects.clear()
        self._drawing = False
        self.clear()
        self.setFixedSize(0, 0)
        self.update()

    def set_pixmap_from_pil(self, pil_image: Image.Image, viewport_size: QSize | None = None) -> None:
        """载入原图并按已有视口缩放，不让大图先撑大编辑器。

        Args:
            pil_image: 原始截图，框选坐标始终以此像素尺寸为准。
            viewport_size: 当前可用视口尺寸；省略时沿用原始比例。
        """
        qimage = ImageQt(pil_image.convert("RGB"))
        self._base_pixmap = QPixmap.fromImage(qimage)
        if viewport_size is not None:
            self.fit_to_viewport(viewport_size.width(), viewport_size.height())
        else:
            self._apply_scale(1.0)
            self.update()

    def fit_to_viewport(self, viewport_width: int, viewport_height: int) -> None:
        """将当前图片按给定视口等比例缩放并重绘。

        Args:
            viewport_width: 视口逻辑宽度。
            viewport_height: 视口逻辑高度。
        """
        if not self._base_pixmap:
            return
        img_w, img_h = self.image_size
        if img_w <= 0 or img_h <= 0:
            return
        # 留出少量边界，避免因滚动条/边框计算差异导致 1px 溢出。
        view_w = max(1, int(viewport_width) - 8)
        view_h = max(1, int(viewport_height) - 8)
        scale = min(1.0, view_w / float(img_w), view_h / float(img_h))
        self._apply_scale(scale)
        self.update()

    def _apply_scale(self, scale: float) -> None:
        """按目标比例调整画布固定逻辑尺寸并缓存缩放底图，避免拖拽期重复整图缩放。

        Args:
            scale: 0.01～1.0 的缩放系数。
        """
        if not self._base_pixmap:
            self._scaled_pixmap = None
            return
        self._display_scale = max(0.01, min(1.0, float(scale)))
        target_w = max(1, int(self._base_pixmap.width() * self._display_scale))
        target_h = max(1, int(self._base_pixmap.height() * self._display_scale))
        self.setFixedSize(target_w, target_h)
        if self._display_scale < 0.999:
            self._scaled_pixmap = self._base_pixmap.scaled(
                target_w, target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            self._scaled_pixmap = self._base_pixmap

    def _widget_point_to_image_point(self, point: QPoint) -> QPoint:
        """按实际显示尺寸映射坐标，右下边界允许到 ``width/height``。

        Args:
            point: 画布控件坐标。

        Returns:
            原始截图中的框选边界像素坐标。
        """
        width, height = self.image_size
        if not self._base_pixmap or self.width() <= 0 or self.height() <= 0:
            return QPoint(point)
        return QPoint(
            max(0, min(width, round(point.x() * width / self.width()))),
            max(0, min(height, round(point.y() * height / self.height()))),
        )

    def clear_rects(self) -> None:
        """清空所有已框选区域并重绘。"""
        self._rects = {}
        self.update()

    def set_rects(self, rects: dict[str, tuple[int, int, int, int]]) -> None:
        """批量设置牌区像素矩形并重绘。

        Args:
            rects: 牌区键到 ``(x1, y1, x2, y2)`` 像素矩形的映射。
        """
        self._rects = dict(rects)
        self.update()

    def get_rects(self) -> dict[str, tuple[int, int, int, int]]:
        """返回当前已框选牌区矩形的浅拷贝。"""
        return dict(self._rects)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """左键按下开始框选当前牌区。

        Args:
            event: 鼠标按下事件。
        """
        if not self._base_pixmap or event.button() != Qt.MouseButton.LeftButton:
            return
        self._drawing = True
        self._start = self._widget_point_to_image_point(event.position().toPoint())
        self._current = self._start
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """拖拽过程中实时刷新预览框。

        Args:
            event: 鼠标移动事件。
        """
        if not self._base_pixmap or not self._drawing:
            return
        self._current = self._widget_point_to_image_point(event.position().toPoint())
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """左键松开完成框选；单击或极小拖动不覆盖原有牌区。

        Args:
            event: 鼠标松开事件。
        """
        if not self._base_pixmap or event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drawing:
            self._drawing = False
            self._current = self._widget_point_to_image_point(event.position().toPoint())
            w, h = self.image_size
            if (
                abs(self._current.x() - self._start.x()) * self._display_scale >= 3
                and abs(self._current.y() - self._start.y()) * self._display_scale >= 3
            ):
                rect = sanitize_pixel_rect((self._start.x(), self._start.y(), self._current.x(), self._current.y()), w, h)
                self._rects[self._active_key] = rect
                self.rect_changed.emit(self._active_key)
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """在缓存的缩放底图上直接叠加绘制牌区边框与拖拽预览框。

        Args:
            event: Qt 绘制事件。
        """
        if not self._base_pixmap or not self._scaled_pixmap:
            super().paintEvent(event)
            return

        pixmap = self._scaled_pixmap
        scale_x = pixmap.width() / float(self._base_pixmap.width())
        scale_y = pixmap.height() / float(self._base_pixmap.height())
        painter = QPainter(self)
        painter.drawPixmap(0, 0, pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        for key, rect in self._rects.items():
            color = Qt.GlobalColor.yellow if key == self._active_key else Qt.GlobalColor.green
            pen = QPen(color)
            pen.setWidth(2)
            painter.setPen(pen)
            x1, y1, x2, y2 = rect
            sx1 = int(round(x1 * scale_x))
            sy1 = int(round(y1 * scale_y))
            sx2 = int(round(x2 * scale_x))
            sy2 = int(round(y2 * scale_y))
            painter.drawRect(sx1, sy1, max(1, sx2 - sx1), max(1, sy2 - sy1))
            painter.drawText(sx1 + 3, max(12, sy1 - 3), REGION_NAME_CN.get(key, key))

        if self._drawing:
            pen = QPen(Qt.GlobalColor.red)
            pen.setWidth(2)
            painter.setPen(pen)
            w, h = self.image_size
            x1, y1, x2, y2 = sanitize_pixel_rect(
                (self._start.x(), self._start.y(), self._current.x(), self._current.y()),
                w,
                h,
            )
            sx1 = int(round(x1 * scale_x))
            sy1 = int(round(y1 * scale_y))
            sx2 = int(round(x2 * scale_x))
            sy2 = int(round(y2 * scale_y))
            painter.drawRect(sx1, sy1, max(1, sx2 - sx1), max(1, sy2 - sy1))

        painter.end()
