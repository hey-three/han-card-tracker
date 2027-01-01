# -*- coding: utf-8 -*-
"""配置大厅与布局编辑子对话框生命周期编排器。

管理手动布局编辑器、自动布局对话框的打开、隐藏母窗口、关闭恢复及主程序
退出拦截，使主悬浮窗口聚焦牌局展示与后端推理调度。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QMessageBox, QWidget
import shiboken6

from utils.layout_editor.service import list_visible_window_titles

if TYPE_CHECKING:
    from ui.dialogs.auto_layout_dialog import AutoLayoutDialog
    from ui.dialogs.layout_editor_dialog import LayoutEditorDialog
    from ui.windows.tracker_window import CardUI


def is_widget_alive(widget: QWidget | None) -> bool:
    """判断 Qt 控件对象是否仍然有效。

    Args:
        widget: 待检查的控件。

    Returns:
        非空且底层 C++ 对象未被销毁时为 True。
    """
    return widget is not None and shiboken6.isValid(widget)


class DialogCoordinator:
    """管理手动布局编辑器与自动布局对话框的联动生命周期。

    Attributes:
        active_layout_editor: 当前打开的手动布局编辑器实例。
        active_auto_layout_dialog: 当前打开的自动布局对话框实例。
        is_settings_open: 配置大厅是否处于打开状态（期间主窗暂停置顶）。
    """

    def __init__(
        self,
        owner: CardUI,
        layout_editor_factory: Callable[..., LayoutEditorDialog],
        auto_layout_factory: Callable[..., AutoLayoutDialog],
        window_titles_provider: Callable[[], list[str]] | None = None,
    ) -> None:
        """初始化对话框编排器。

        Args:
            owner: 所属主记牌器窗口实例。
            layout_editor_factory: 构造手动布局编辑器的工厂（便于单测替换）。
            auto_layout_factory: 构造自动布局对话框的工厂。
            window_titles_provider: 可选的窗口标题列表获取器。
        """
        self._owner = owner
        self._layout_editor_factory = layout_editor_factory
        self._auto_layout_factory = auto_layout_factory
        self._window_titles_provider = window_titles_provider or list_visible_window_titles
        self.active_layout_editor: LayoutEditorDialog | None = None
        self.active_auto_layout_dialog: AutoLayoutDialog | None = None
        self.is_settings_open: bool = False

    def activate_active_editor(self) -> bool:
        """若已有子编辑器处于打开状态，直接激活置前并返回 True。

        Returns:
            已有活跃编辑器被激活时返回 True，否则 False。
        """
        for active in (self.active_layout_editor, self.active_auto_layout_dialog):
            if is_widget_alive(active):
                assert active is not None
                active.show()
                active.raise_()
                active.activateWindow()
                return True
        return False

    def open_layout_editor(self, host_window: QWidget, layout_name: str | None = None) -> None:
        """非模态打开手动布局编辑器，期间临时隐藏宿主窗口，关闭后恢复。

        Args:
            host_window: 发起编辑的宿主窗口（通常为 ``LauncherWindow``）。
            layout_name: 点击编辑的手动布局名称；``None`` 为新建。
        """
        if is_widget_alive(self.active_layout_editor):
            assert self.active_layout_editor is not None
            self.active_layout_editor.show()
            self.active_layout_editor.raise_()
            self.active_layout_editor.activateWindow()
            return
        editor = self._layout_editor_factory(
            None,
            initial_layout_name=layout_name,
            on_restore_topmost=lambda: self._owner._reapply_topmost_if_enabled(host_window),
            stay_on_top=False,
            config_store=self._owner.config_store,
        )
        self.active_layout_editor = editor
        if is_widget_alive(host_window):
            host_window.hide()
        editor.finished.connect(
            lambda result, dlg=editor, parent_dlg=host_window: self._on_layout_editor_finished(
                dlg, parent_dlg, result,
            )
        )
        editor.show()
        editor.raise_()
        editor.activateWindow()

    def _on_layout_editor_finished(
        self,
        editor: LayoutEditorDialog,
        host_window: QWidget,
        result: int,
    ) -> None:
        """布局编辑器关闭后同步列表、提交活动配置并恢复宿主窗口显示。

        Args:
            editor: 已结束的布局编辑器。
            host_window: 打开编辑器时的宿主窗口。
            result: 对话框结果码。
        """
        if self.active_layout_editor is editor:
            self.active_layout_editor = None
        owner = self._owner
        saved_name = editor.saved_layout_name if result == editor.DialogCode.Accepted else None
        apply_saved = bool(saved_name) and (editor.saved_set_current or saved_name == owner.layout_name)
        if is_widget_alive(editor):
            editor.deleteLater()
        if saved_name and is_widget_alive(host_window) and hasattr(host_window, "refresh_layout_list"):
            host_window.refresh_layout_list(selected_name=saved_name if apply_saved else owner.displayed_layout_name)
        if saved_name and apply_saved and not owner._closing:
            owner.on_layout_changed(saved_name)
        if not owner._closing and is_widget_alive(host_window):
            host_window.show()
            host_window.raise_()
            host_window.activateWindow()

    def open_auto_layout(self, host_window: QWidget, layout_name: str | None = None) -> None:
        """非模态创建或编辑自动布局，期间临时隐藏宿主窗口，后端确认后保存。

        Args:
            host_window: 发起编辑的宿主窗口。
            layout_name: 已有自动布局名称，``None`` 为新建。
        """
        if is_widget_alive(self.active_auto_layout_dialog):
            assert self.active_auto_layout_dialog is not None
            self.active_auto_layout_dialog.show()
            self.active_auto_layout_dialog.raise_()
            self.active_auto_layout_dialog.activateWindow()
            return
        try:
            titles = [
                title for title in self._window_titles_provider()
                if not title.startswith("Han记牌器") and title != host_window.windowTitle()
            ]
            if not titles and layout_name is None:
                QMessageBox.information(host_window, "自动布局", "请先打开游戏窗口，再选择自动布局。")
                return
            editor = self._auto_layout_factory(
                titles, None, initial_layout_name=layout_name, config_store=self._owner.config_store,
            )
            self.active_auto_layout_dialog = editor
            if is_widget_alive(host_window):
                host_window.hide()
            editor.finished.connect(
                lambda result, dlg=editor, parent_dlg=host_window: self._on_auto_layout_finished(
                    dlg, parent_dlg, result,
                )
            )
            editor.show()
            editor.raise_()
            editor.activateWindow()
        except Exception as exc:
            self._owner._on_settings_error(f"无法创建自动布局: {exc}")

    def _on_auto_layout_finished(
        self,
        editor: AutoLayoutDialog,
        host_window: QWidget,
        result: int,
    ) -> None:
        """自动布局对话框关闭后恢复宿主窗口并提交有效切换。

        Args:
            editor: 已结束的自动布局对话框。
            host_window: 打开编辑器时的宿主窗口。
            result: 对话框结果码。
        """
        if self.active_auto_layout_dialog is editor:
            self.active_auto_layout_dialog = None
        owner = self._owner
        accepted = result == editor.DialogCode.Accepted
        name = editor.layout_name if accepted else ""
        title = editor.window_title if accepted else ""
        if is_widget_alive(editor):
            editor.deleteLater()
        if not owner._closing and is_widget_alive(host_window):
            host_window.show()
            host_window.raise_()
            host_window.activateWindow()
        if not accepted or owner._closing:
            return
        try:
            store = owner.config_store
            config = store.validate_layout({"window_title": title, "mode": "auto", "layout": {}})
            applied = owner.settings_controller.apply(
                save=lambda: store.save_window_layout(name, title, {}, mode="auto"),
                request=lambda: owner.worker.switch_layout(name, config),
                after=lambda: owner._apply_layout_selection(name),
                setting=("current_layout", name),
            )
            if applied and owner.worker.state in ("starting", "ready"):
                owner._refresh_open_settings()
        except Exception as exc:
            owner._on_settings_error(f"无法创建自动布局: {exc}")

    def close_dialogs_for_exit(self) -> bool:
        """主窗口关闭前协调关闭编辑器；用户取消未保存草稿关闭时返回 False。

        Returns:
            允许主窗口继续关闭时为 True，被编辑器未保存草稿拦截时为 False。
        """
        if is_widget_alive(self.active_layout_editor):
            assert self.active_layout_editor is not None
            if not self.active_layout_editor.close():
                return False
        if is_widget_alive(self.active_auto_layout_dialog):
            assert self.active_auto_layout_dialog is not None
            self.active_auto_layout_dialog.close()
        return True
