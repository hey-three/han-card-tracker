# -*- coding: utf-8 -*-
"""截图窗口避让器模块。

在手动布局编辑器截取目标游戏窗口画面前，统一使用 Qt 逻辑坐标将本应用
可见顶层窗口临时移出屏幕并等待 DWM 合成稳定，截图完成或异常后原样恢复。
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QApplication, QWidget
import shiboken6

_SKIP_WINDOW_TYPES = (
    Qt.WindowType.ToolTip,
    Qt.WindowType.Popup,
    Qt.WindowType.SplashScreen,
)


class AppWindowCaptureHider:
    """管理截图期间本应用顶层窗口的移出与恢复状态。

    Attributes:
        pushed_back: 当前是否已将应用窗口移出屏幕。
        restore_states: 待恢复的 ``(窗口, 逻辑位置, 逻辑尺寸, 窗口状态)`` 列表。
    """

    def __init__(self, anchor_widget: QWidget) -> None:
        """绑定用于查询虚拟屏幕边界和截图后重新激活的锚点窗口。

        Args:
            anchor_widget: 发起截图的编辑器窗口。
        """
        self._anchor = anchor_widget
        self.pushed_back: bool = False
        self.restore_states: list[tuple[QWidget, QPoint, QSize, Qt.WindowState]] = []

    @staticmethod
    def move_window(
        widget: QWidget,
        x: int,
        y: int,
        width: int = 0,
        height: int = 0,
        *,
        resize: bool = False,
    ) -> None:
        """统一使用 Qt 逻辑坐标移动窗口，避免高 DPI 下混入原生像素。

        Args:
            widget: 需要移动的窗口。
            x: Qt 窗口位置横坐标。
            y: Qt 窗口位置纵坐标。
            width: 恢复时的客户区宽度（不含窗口边框）。
            height: 恢复时的客户区高度（不含窗口边框）。
            resize: 是否同时恢复客户区尺寸。
        """
        widget.move(x, y)
        if resize:
            widget.resize(width, height)

    @staticmethod
    def wait_for_desktop_to_settle() -> None:
        """等待 Qt 事件循环与 Windows DWM 桌面合成刷新，确保避让已生效。"""
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.dwmapi.DwmFlush()
            except Exception:
                pass
        try:
            time.sleep(0.25)
        except Exception:
            pass
        if app is not None:
            app.processEvents()

    def hide_for_capture(
        self,
        *,
        wait_fn: Callable[[], None] | None = None,
    ) -> None:
        """将当前应用的全部可见顶层窗口临时移出虚拟屏幕，防止遮挡目标窗口。

        Args:
            wait_fn: 可选的桌面稳定等待回调，缺省调用 ``wait_for_desktop_to_settle``。
        """
        if self.pushed_back:
            return
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return

        screen = self._anchor.screen() or app.primaryScreen()
        if screen is not None:
            virtual_geometry = screen.virtualGeometry()
            offscreen_x = virtual_geometry.left() - 10000
            offscreen_y = virtual_geometry.top() - 10000
        else:
            offscreen_x = -10000
            offscreen_y = -10000

        windows = [
            w for w in app.topLevelWidgets()
            if w is not None and shiboken6.isValid(w) and w.isVisible() and w.windowType() not in _SKIP_WINDOW_TYPES
        ]
        self.restore_states = [(w, w.pos(), w.size(), w.windowState()) for w in windows]
        self.pushed_back = True
        for index, window in enumerate(windows):
            try:
                self.move_window(window, offscreen_x + index * 20, offscreen_y + index * 20)
            except Exception:
                pass

        app.processEvents()
        (wait_fn or self.wait_for_desktop_to_settle)()

    def restore(self) -> None:
        """按避让前记录的 Qt 逻辑位置、尺寸与最大化状态恢复全部应用窗口，并重新激活锚点窗口。"""
        if not self.pushed_back:
            return
        app = QApplication.instance()
        restore_states = self.restore_states
        self.pushed_back = False
        self.restore_states = []
        for window, position, size, state in restore_states:
            try:
                if window is not None and shiboken6.isValid(window):
                    is_max_or_full = bool(
                        state & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen)
                    )
                    if is_max_or_full:
                        window.setWindowState(state)
                    else:
                        self.move_window(
                            window,
                            position.x(),
                            position.y(),
                            size.width(),
                            size.height(),
                            resize=True,
                        )
            except Exception:
                pass
        try:
            if shiboken6.isValid(self._anchor):
                self._anchor.raise_()
                self._anchor.activateWindow()
        except Exception:
            pass
        if app is not None:
            app.processEvents()
