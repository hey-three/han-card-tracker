# -*- coding: utf-8 -*-
"""边玩边采图迷你置顶悬浮条窗口。

在手动框选布局期间隐藏配置中心大窗，仅以极小可拖动置顶胶囊悬浮于屏幕角落，
方便用户正常打牌的同时一键采集多张实战参考图，打完牌点「完成返回」再集中画框。
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme.icons import line_icon
from ui.theme.tokens import ThemeTokens, resolve_theme_tokens


class FloatingCaptureBar(QWidget):
    """置顶、可拖动的迷你采图胶囊条，零弹窗打扰牌局操作。

    Attributes:
        capture_requested: 用户点击「截一张」按钮时发射。
        finished_requested: 用户点击「完成返回」、按 Esc 或关闭窗口时发射。
    """

    capture_requested = Signal()
    finished_requested = Signal()

    def __init__(
        self,
        *,
        window_title: str,
        count: int,
        limit: int,
        tokens: ThemeTokens | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """创建迷你采图悬浮条。

        Args:
            window_title: 当前绑定的目标游戏窗口标题（用于悬停提示）。
            count: 当前已采集参考图数量。
            limit: 最大保留参考图数量（超出按 FIFO 覆盖最早一张）。
            tokens: 当前明暗主题配色令牌。
            parent: 可选父控件，默认独立顶层悬浮窗。
        """
        super().__init__(parent)
        self._window_title = window_title
        self._count = max(0, int(count))
        self._limit = max(1, int(limit))
        self._tokens = tokens or resolve_theme_tokens(self)
        self._drag_offset: QPoint | None = None
        self._first_show = True
        self._emitting_finish = False
        self._busy = False

        self.setObjectName("FloatingCaptureBar")
        self.setWindowTitle("Han记牌器 · 边玩边采图")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._reset_snap_label)

        self._build_ui()
        self.apply_theme(self._tokens)
        self.set_progress(self._count, self._limit)

    def _build_ui(self) -> None:
        """构建极简胶囊条：拖拽点 + 截一张（含计数）+ 完成返回。"""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)

        self.pill = QFrame(self)
        self.pill.setObjectName("CaptureBarPill")
        row = QHBoxLayout(self.pill)
        row.setContentsMargins(10, 6, 8, 6)
        row.setSpacing(8)

        self.lbl_grip = QLabel("⋮⋮", self.pill)
        self.lbl_grip.setObjectName("CaptureBarGrip")
        self.lbl_grip.setCursor(Qt.CursorShape.SizeAllCursor)
        self.lbl_grip.setToolTip(f"按住拖动悬浮条位置\n采图目标：{self._window_title}")
        row.addWidget(self.lbl_grip)

        self.btn_snap = QPushButton(self.pill)
        self.btn_snap.setObjectName("CaptureBarSnap")
        self.btn_snap.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_snap.setIconSize(QSize(14, 14))
        self.btn_snap.setToolTip(f"截取「{self._window_title}」当前画面（满 {self._limit} 张自动覆盖最早一张）")
        self.btn_snap.clicked.connect(self.capture_requested.emit)
        row.addWidget(self.btn_snap)

        self.btn_done = QPushButton("完成返回", self.pill)
        self.btn_done.setObjectName("CaptureBarDone")
        self.btn_done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_done.setToolTip("结束采图并返回配置中心框选五区")
        self.btn_done.clicked.connect(self._finish)
        row.addWidget(self.btn_done)

        outer.addWidget(self.pill)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """应用明暗双主题样式与细线图标。

        Args:
            tokens: 当前明暗主题配色令牌。
        """
        self._tokens = tokens
        t = tokens
        self.setStyleSheet(
            f"""
            QFrame#CaptureBarPill {{
                background-color: {t.card_bg};
                border: 1.5px solid {t.accent};
                border-radius: 19px;
            }}
            QLabel#CaptureBarGrip {{
                color: {t.text_muted};
                font-size: 13px;
                font-weight: 700;
                padding: 0 2px;
                background: transparent;
            }}
            QPushButton#CaptureBarSnap {{
                background-color: {t.accent};
                color: #FFFFFF;
                border: none;
                border-radius: 13px;
                padding: 5px 12px;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton#CaptureBarSnap:hover {{
                background-color: {t.accent_hover};
            }}
            QPushButton#CaptureBarSnap:pressed {{
                background-color: {t.accent_pressed};
            }}
            QPushButton#CaptureBarSnap:disabled {{
                background-color: {t.border_strong};
                color: {t.text_muted};
            }}
            QPushButton#CaptureBarSnap[flash="success"] {{
                background-color: {t.success_dot};
                color: #FFFFFF;
            }}
            QPushButton#CaptureBarSnap[flash="error"] {{
                background-color: {t.danger_dot};
                color: #FFFFFF;
            }}
            QPushButton#CaptureBarDone {{
                background-color: {t.subtle_bg};
                color: {t.text_primary};
                border: 1px solid {t.border_strong};
                border-radius: 13px;
                padding: 5px 11px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#CaptureBarDone:hover {{
                border-color: {t.accent};
                color: {t.accent};
            }}
            """
        )
        self.btn_snap.setIcon(line_icon("camera", QColor("#FFFFFF")))

    def _set_flash_state(self, state: str) -> None:
        """切换拍照按钮的短暂反馈配色并刷新样式。"""
        self.btn_snap.setProperty("flash", state)
        self.btn_snap.style().unpolish(self.btn_snap)
        self.btn_snap.style().polish(self.btn_snap)

    def _reset_snap_label(self) -> None:
        """恢复默认「截一张 (n/limit)」文案与配色。"""
        self._set_flash_state("")
        self.btn_snap.setText(f" 截一张 ({self._count}/{self._limit})")
        self.adjustSize()

    def set_progress(self, count: int, limit: int) -> None:
        """更新已采集参考图数量显示。

        Args:
            count: 当前已保存张数。
            limit: 最大张数上限。
        """
        self._count = max(0, int(count))
        self._limit = max(1, int(limit))
        if not self._flash_timer.isActive():
            self._reset_snap_label()

    def show_capture_success(self, count: int, limit: int, *, overwritten: bool = False) -> None:
        """短暂展示绿色成功反馈并刷新计数，不弹出模态框打扰打牌。

        Args:
            count: 采图后的当前张数。
            limit: 最大张数上限。
            overwritten: 是否触发了满上限覆盖最早一张（FIFO）。
        """
        self._count = max(0, int(count))
        self._limit = max(1, int(limit))
        prefix = " 已覆盖旧图" if overwritten else " 已截"
        self._set_flash_state("success")
        self.btn_snap.setText(f"{prefix} ({self._count}/{self._limit})")
        self.adjustSize()
        self._flash_timer.start(1100)

    def show_capture_error(self, message: str = "未找到窗口") -> None:
        """短暂展示红色失败提示，避免弹出阻塞窗口遮挡牌桌。

        Args:
            message: 简短失败提示文案。
        """
        self._set_flash_state("error")
        self.btn_snap.setText(f" {message}")
        self.adjustSize()
        self._flash_timer.start(1600)

    def set_busy(self, busy: bool) -> None:
        """采图执行期间短暂禁用按钮并拦截退出，防止避让中途弹窗遮挡画面。"""
        self._busy = bool(busy)
        self.btn_snap.setEnabled(not busy)
        self.btn_done.setEnabled(not busy)

    def _finish(self) -> None:
        """通知宿主结束采图并返回配置中心。"""
        if self._busy or self._emitting_finish:
            return
        self._emitting_finish = True
        self._flash_timer.stop()
        self.hide()
        self.finished_requested.emit()

    def showEvent(self, event) -> None:
        """首次展示时自动停靠到屏幕顶部居中，不遮挡牌桌中央。"""
        super().showEvent(event)
        self.adjustSize()
        if self._first_show:
            self._first_show = False
            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                x = avail.left() + max(0, (avail.width() - self.width()) // 2)
                y = avail.top() + 20
                self.move(x, y)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """按住胶囊条空白区或拖拽把手即可自由移动悬浮条。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """跟随鼠标拖动悬浮条位置。"""
        if self._drag_offset is not None and bool(event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """松开左键结束拖动。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """按 Esc 快捷结束采图并返回配置中心（采图执行中忽略）。"""
        if event.key() == Qt.Key.Key_Escape:
            if not self._busy:
                self._finish()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        """关闭悬浮条时确保触发返回流程，采图执行中拦截关闭防止宿主抢先弹出。"""
        if self._busy:
            event.ignore()
            return
        self._finish()
        event.accept()
