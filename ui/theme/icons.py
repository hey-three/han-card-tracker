# -*- coding: utf-8 -*-
"""适配明暗主题的统一细线操作图标，不使用带颜色或实心系统贴图。"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


_ICON_CACHE: dict[tuple[str, int], QIcon] = {}

_SUPPORTED_ICONS = frozenset((
    'settings', 'pause', 'play', 'reset', 'edit', 'delete',
    'home', 'sliders', 'tune', 'heart', 'info', 'plus', 'copy', 'window', 'check', 'sparkle',
    'back', 'camera',
))


def line_icon(name: str, color: QColor) -> QIcon:
    """绘制24逻辑像素、双倍分辨率的无填充细线图标。

    Args:
        name: 支持的图标名称，含标题栏操作图标与配置大厅导航/卡片图标。
        color: 当前主题的前景颜色。

    Returns:
        含正常与禁用状态的Qt图标。

    Raises:
        TypeError: 参数类型错误。
        ValueError: 图标名不支持。
    """
    if not isinstance(name, str) or not isinstance(color, QColor):
        raise TypeError('图标名称和颜色类型错误')
    if name not in _SUPPORTED_ICONS:
        raise ValueError(f'不支持的图标：{name}')
    cache_key = (name, color.rgba())
    if cache_key in _ICON_CACHE:
        return QIcon(_ICON_CACHE[cache_key])
    icon = QIcon()
    for mode, opacity in ((QIcon.Mode.Normal, 1.), (QIcon.Mode.Disabled, .35)):
        pixmap = QPixmap(48, 48)
        pixmap.setDevicePixelRatio(2.)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(opacity)
        pen = QPen(color, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        if name == 'settings':
            for tooth in range(8):
                for segment, (offset, radius) in enumerate(((-.38, 7.), (-.21, 7.), (-.15, 9.), (.15, 9.), (.21, 7.), (.38, 7.))):
                    angle = tooth * math.pi / 4 + offset * math.pi / 4
                    point = QPointF(12 + radius * math.cos(angle), 12 + radius * math.sin(angle))
                    if tooth == 0 and segment == 0:
                        path.moveTo(point)
                    else:
                        path.lineTo(point)
            path.closeSubpath()
            painter.drawEllipse(QRectF(9., 9., 6., 6.))
        elif name == 'pause':
            path.moveTo(9, 5)
            path.lineTo(9, 19)
            path.moveTo(15, 5)
            path.lineTo(15, 19)
        elif name == 'play':
            path.moveTo(8, 5)
            path.lineTo(19, 12)
            path.lineTo(8, 19)
            path.closeSubpath()
        elif name == 'reset':
            painter.drawArc(QRectF(4., 4., 16., 16.), 40 * 16, 300 * 16)
            path.moveTo(18, 3)
            path.lineTo(18, 7)
            path.lineTo(14, 7)
        elif name == 'edit':
            path.moveTo(5, 15)
            path.lineTo(15, 5)
            path.lineTo(19, 9)
            path.lineTo(9, 19)
            path.lineTo(4, 20)
            path.closeSubpath()
            path.moveTo(13, 7)
            path.lineTo(17, 11)
        elif name == 'delete':
            path.moveTo(4, 7)
            path.lineTo(20, 7)
            path.moveTo(9, 4)
            path.lineTo(15, 4)
            path.moveTo(6, 7)
            path.lineTo(7, 20)
            path.lineTo(17, 20)
            path.lineTo(18, 7)
            path.moveTo(10, 10)
            path.lineTo(10, 17)
            path.moveTo(14, 10)
            path.lineTo(14, 17)
        elif name == 'home':
            path.moveTo(4, 10.5)
            path.lineTo(12, 4)
            path.lineTo(20, 10.5)
            path.moveTo(6.5, 9)
            path.lineTo(6.5, 19.5)
            path.lineTo(17.5, 19.5)
            path.lineTo(17.5, 9)
            path.moveTo(10, 19.5)
            path.lineTo(10, 14)
            path.lineTo(14, 14)
            path.lineTo(14, 19.5)
        elif name == 'sliders':
            path.moveTo(4, 7)
            path.lineTo(9, 7)
            path.moveTo(13, 7)
            path.lineTo(20, 7)
            painter.drawEllipse(QRectF(9, 5, 4, 4))
            path.moveTo(4, 17)
            path.lineTo(11, 17)
            path.moveTo(15, 17)
            path.lineTo(20, 17)
            painter.drawEllipse(QRectF(11, 15, 4, 4))
            path.moveTo(4, 12)
            path.lineTo(6, 12)
            path.moveTo(10, 12)
            path.lineTo(20, 12)
            painter.drawEllipse(QRectF(6, 10, 4, 4))
        elif name == 'tune':
            painter.drawRoundedRect(QRectF(4, 5, 16, 14), 2.5, 2.5)
            path.moveTo(8, 15)
            path.lineTo(10.5, 11)
            path.lineTo(13, 13.5)
            path.lineTo(16, 9)
        elif name == 'heart':
            path.moveTo(12, 19.2)
            path.cubicTo(5, 14.2, 4, 9.5, 6.8, 6.8)
            path.cubicTo(8.8, 5, 11.2, 6, 12, 8)
            path.cubicTo(12.8, 6, 15.2, 5, 17.2, 6.8)
            path.cubicTo(20, 9.5, 19, 14.2, 12, 19.2)
        elif name == 'info':
            painter.drawEllipse(QRectF(4, 4, 16, 16))
            path.moveTo(12, 11)
            path.lineTo(12, 16.5)
            painter.drawPoint(QPointF(12, 8))
        elif name == 'plus':
            path.moveTo(12, 5)
            path.lineTo(12, 19)
            path.moveTo(5, 12)
            path.lineTo(19, 12)
        elif name == 'copy':
            painter.drawRoundedRect(QRectF(8.5, 8.5, 10.5, 10.5), 2, 2)
            path.moveTo(6.5, 15.5)
            path.lineTo(6, 15.5)
            path.cubicTo(5, 15.5, 4.5, 15, 4.5, 14)
            path.lineTo(4.5, 6)
            path.cubicTo(4.5, 5, 5, 4.5, 6, 4.5)
            path.lineTo(14, 4.5)
            path.cubicTo(15, 4.5, 15.5, 5, 15.5, 6)
            path.lineTo(15.5, 6.5)
        elif name == 'window':
            painter.drawRoundedRect(QRectF(3.5, 5, 17, 14), 2.2, 2.2)
            path.moveTo(3.5, 9)
            path.lineTo(20.5, 9)
        elif name == 'check':
            path.moveTo(5.5, 12.5)
            path.lineTo(10, 17)
            path.lineTo(18.5, 7.5)
        elif name == 'sparkle':
            path.moveTo(12, 3.5)
            path.quadTo(12, 12, 20.5, 12)
            path.quadTo(12, 12, 12, 20.5)
            path.quadTo(12, 12, 3.5, 12)
            path.quadTo(12, 12, 12, 3.5)
        elif name == 'back':
            path.moveTo(14.5, 6)
            path.lineTo(8.5, 12)
            path.lineTo(14.5, 18)
        elif name == 'camera':
            painter.drawRoundedRect(QRectF(3.5, 7, 17, 12), 2.5, 2.5)
            path.moveTo(8, 7)
            path.lineTo(9.5, 4.5)
            path.lineTo(14.5, 4.5)
            path.lineTo(16, 7)
            painter.drawEllipse(QRectF(9, 10, 6, 6))
        painter.drawPath(path)
        painter.end()
        icon.addPixmap(pixmap, mode)
    if len(_ICON_CACHE) >= 128:
        _ICON_CACHE.clear()
    _ICON_CACHE[cache_key] = icon
    return icon
