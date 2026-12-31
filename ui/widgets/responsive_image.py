# -*- coding: utf-8 -*-
"""高 DPI 等比例自适应高清图片标签控件。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPixmap, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget


class ResponsiveImageLabel(QLabel):
    """在可用区域内按物理像素等比例高清缩放并居中显示图片。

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
        """首次展示或切回页面时按当前屏幕缩放倍率刷新高清图。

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
