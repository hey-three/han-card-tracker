# -*- coding: utf-8 -*-
"""设置弹窗与布局编辑器生命周期编排器。

将 ``CardUI`` 中非模态设置窗口、手动布局编辑器、自动布局对话框的
打开/隐藏/恢复、信号连接、回显刷新与退出拦截逻辑独立封装，
使主窗口聚焦壳体交互与状态展示。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget
import shiboken6

import config.settings as settings
from ui.settings_dialog import SettingsDialog
from utils.layout_editor.service import list_visible_window_titles

if TYPE_CHECKING:
    from ui.auto_layout_dialog import AutoLayoutDialog
    from ui.layout_editor_dialog import LayoutEditorDialog
    from ui.main_window import CardUI


def is_widget_alive(widget: QWidget | None) -> bool:
    """判断 Qt 控件对象是否仍然有效。

    Args:
        widget: 待检查的控件。

    Returns:
        非空且底层 C++ 对象未被销毁时为 True。
    """
    return widget is not None and shiboken6.isValid(widget)


class SettingsDialogCoordinator:
    """管理设置窗口、手动布局编辑器与自动布局对话框的联动生命周期。

    Attributes:
        settings_dialog: 当前打开的设置对话框实例，关闭后为 ``None``。
        active_layout_editor: 当前打开的手动布局编辑器实例。
        active_auto_layout_dialog: 当前打开的自动布局对话框实例。
        is_settings_open: 设置会话是否处于打开状态。
    """

    def __init__(
        self,
        owner: CardUI,
        layout_editor_factory: Callable[..., LayoutEditorDialog],
        auto_layout_factory: Callable[..., AutoLayoutDialog],
        window_titles_provider: Callable[[], list[str]] | None = None,
    ) -> None:
        """初始化设置窗口编排器。

        Args:
            owner: 所属主窗口实例。
            layout_editor_factory: 构造手动布局编辑器的工厂（便于单测替换）。
            auto_layout_factory: 构造自动布局对话框的工厂。
            window_titles_provider: 可选的窗口标题列表获取器。
        """
        self._owner = owner
        self._layout_editor_factory = layout_editor_factory
        self._auto_layout_factory = auto_layout_factory
        self._window_titles_provider = window_titles_provider or list_visible_window_titles
        self.settings_dialog: SettingsDialog | None = None
        self.active_layout_editor: LayoutEditorDialog | None = None
        self.active_auto_layout_dialog: AutoLayoutDialog | None = None
        self.is_settings_open: bool = False

    def open_settings(self) -> None:
        """非模态打开设置窗口；已有子编辑器打开时直接激活对应窗口。"""
        for active in (self.active_layout_editor, self.active_auto_layout_dialog, self.settings_dialog):
            if is_widget_alive(active):
                assert active is not None
                active.show()
                active.raise_()
                active.activateWindow()
                return

        self.is_settings_open = True
        owner = self._owner
        dialog = SettingsDialog(None)
        dialog.interval_changed.connect(owner.on_interval_changed)
        dialog.layout_changed.connect(owner.on_layout_changed)
        dialog.device_changed.connect(owner.on_device_changed)
        dialog.reset_time_changed.connect(owner.on_reset_time_changed)
        dialog.frame_length_changed.connect(owner.on_frame_length_changed)
        dialog.always_on_top_changed.connect(owner.on_always_on_top_changed)
        dialog.show_played_cards_changed.connect(owner.on_show_played_cards_changed)
        dialog.debug_mode_changed.connect(owner.on_debug_mode_changed)
        dialog.show_current_screenshot_changed.connect(owner.on_show_current_screenshot_changed)
        dialog.show_timing_changed.connect(owner.on_show_timing_changed)
        dialog.layout_editor_requested.connect(lambda: self.open_layout_editor(dialog))
        dialog.on_layout_delete_callback = owner.on_layout_delete_clicked
        dialog.model_changed.connect(owner.on_model_changed)
        dialog.confidence_changed.connect(owner.on_confidence_changed)
        dialog.manual_inference_changed.connect(owner.on_manual_inference_changed)
        dialog.layout_reference_limit_changed.connect(owner.on_layout_reference_limit_changed)
        dialog.diagnostics_changed.connect(owner.on_full_diagnostics_changed)
        dialog.diagnostic_disk_changed.connect(owner.on_diagnostic_disk_changed)
        dialog.auto_layout_requested.connect(lambda: self.open_auto_layout(dialog))
        dialog.auto_layout_edit_requested.connect(lambda name: self.open_auto_layout(dialog, name))
        dialog.layout_edit_requested.connect(lambda name: self.open_layout_editor(dialog, name))
        dialog.layout_status_changed.connect(owner.on_show_layout_status_changed)
        dialog.panel_arrangement_changed.connect(owner.on_panel_arrangement_changed)
        dialog.opening_trigger_changed.connect(owner.on_opening_trigger_changed)
        dialog.finished.connect(self._on_settings_closed)

        self.settings_dialog = dialog
        dialog.set_current_always_on_top(settings.ALWAYS_ON_TOP)
        self.refresh_open_settings()

        if bool(owner.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
            owner._apply_always_on_top_state(False)

        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_settings_closed(self, _result: int = 0) -> None:
        """设置窗口关闭后清理引用并按当前配置恢复主窗口置顶。

        Args:
            _result: 对话框结束码。
        """
        dialog = self.settings_dialog
        self.settings_dialog = None
        self.is_settings_open = False
        if is_widget_alive(dialog):
            assert dialog is not None
            dialog.deleteLater()
        if not self._owner._closing:
            self._owner._apply_always_on_top_state(settings.ALWAYS_ON_TOP)
            self._owner._start_timer_if_allowed()

    def refresh_open_settings(self) -> None:
        """将已确认的运行设置回显到当前打开的设置对话框。"""
        dialog = self.settings_dialog
        if not is_widget_alive(dialog):
            self.settings_dialog = None
            return
        assert dialog is not None
        owner = self._owner
        dialog.set_current_interval(f"{owner.detect_interval_sec}秒")
        layout_config = settings.WINDOW_LAYOUTS.get(owner.layout_name, {})
        layout_mode = "auto" if layout_config.get("mode") == "auto" else "manual"
        dialog.refresh_layout_list(selected_name=owner.layout_name)
        dialog.set_current_layout_mode(layout_mode, str(layout_config.get("window_title", "")))
        dialog.set_current_device(settings.DEVICE_CHOICE)
        dialog.set_current_reset_time(settings.RESET_TIME)
        dialog.set_current_frame_length(settings.FRAME_LENGTH)
        dialog.set_current_always_on_top(settings.ALWAYS_ON_TOP)
        dialog.set_current_show_played_cards(settings.SHOW_PLAYED_CARDS)
        dialog.set_current_panel_arrangement(settings.PANEL_ARRANGEMENT)
        dialog.set_current_opening_trigger(
            str(owner.settings_controller.value_for_display("opening_trigger", settings.OPENING_TRIGGER))
        )
        dialog.set_current_debug_mode(settings.DEBUG_MODE)
        dialog.set_current_show_current_screenshot(owner._preview_requested)
        dialog.set_current_layout_reference_limit(int(settings.LAYOUT_REFERENCE_LIMIT))
        dialog.set_current_manual_inference(settings.PACKED_INFERENCE)
        dialog.set_current_full_diagnostics(
            bool(owner.settings_controller.value_for_display("full_diagnostics", settings.FULL_DIAGNOSTICS))
        )
        dialog.set_current_diagnostic_disk(float(settings.DIAGNOSTIC_DISK_GIB))
        dialog.set_diagnostic_status(owner._diagnostic_status)
        dialog.set_current_show_layout_status(settings.SHOW_LAYOUT_STATUS)
        dialog.set_current_show_timing(settings.SHOW_TIMING)
        dialog.set_current_model(settings.YOLO_MODEL_NAME)
        dialog.set_current_confidence(settings.YOLO_CONFIDENCE_THRESHOLD)

    def open_layout_editor(self, settings_dialog: SettingsDialog, layout_name: str | None = None) -> None:
        """非模态打开手动布局编辑器，期间临时隐藏设置窗口，关闭后恢复。

        Args:
            settings_dialog: 当前设置窗口。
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
            on_restore_topmost=lambda: self._owner._reapply_topmost_if_enabled(settings_dialog),
            stay_on_top=False,
        )
        self.active_layout_editor = editor
        if is_widget_alive(settings_dialog):
            settings_dialog.hide()
        editor.finished.connect(
            lambda result, dlg=editor, parent_dlg=settings_dialog: self._on_layout_editor_finished(
                dlg, parent_dlg, result,
            )
        )
        editor.show()
        editor.raise_()
        editor.activateWindow()

    def _on_layout_editor_finished(
        self, editor: LayoutEditorDialog, settings_dialog: SettingsDialog, result: int,
    ) -> None:
        """布局编辑器关闭后同步列表、提交活动配置并恢复设置窗口显示。

        Args:
            editor: 已结束的布局编辑器。
            settings_dialog: 打开编辑器时的设置窗口。
            result: 对话框结果码。
        """
        if self.active_layout_editor is editor:
            self.active_layout_editor = None
        owner = self._owner
        saved_name = editor.saved_layout_name if result == editor.DialogCode.Accepted else None
        apply_saved = bool(saved_name) and (editor.saved_set_current or saved_name == owner.layout_name)
        if is_widget_alive(editor):
            editor.deleteLater()
        if saved_name and is_widget_alive(settings_dialog):
            settings_dialog.refresh_layout_list(selected_name=saved_name if apply_saved else owner.layout_name)
        if saved_name and apply_saved and not owner._closing:
            owner.on_layout_changed(saved_name)
        if (
            not owner._closing
            and (self.settings_dialog is settings_dialog or owner._launcher is settings_dialog)
            and is_widget_alive(settings_dialog)
        ):
            settings_dialog.show()
            settings_dialog.raise_()
            settings_dialog.activateWindow()

    def open_auto_layout(self, dialog: SettingsDialog, layout_name: str | None = None) -> None:
        """非模态创建或编辑自动布局，期间临时隐藏设置窗口，后端确认后保存。

        Args:
            dialog: 当前设置窗口。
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
                if not title.startswith("Han记牌器") and title != dialog.windowTitle()
            ]
            if not titles and layout_name is None:
                QMessageBox.information(dialog, "自动布局", "请先打开游戏窗口，再选择自动布局。")
                return
            editor = self._auto_layout_factory(titles, None, initial_layout_name=layout_name)
            self.active_auto_layout_dialog = editor
            if is_widget_alive(dialog):
                dialog.hide()
            editor.finished.connect(
                lambda result, dlg=editor, parent_dlg=dialog: self._on_auto_layout_finished(
                    dlg, parent_dlg, result,
                )
            )
            editor.show()
            editor.raise_()
            editor.activateWindow()
        except Exception as exc:
            self._owner._on_settings_error(f"无法创建自动布局: {exc}")

    def _on_auto_layout_finished(
        self, editor: AutoLayoutDialog, settings_dialog: SettingsDialog, result: int,
    ) -> None:
        """自动布局对话框关闭后恢复设置窗口并提交有效切换。

        Args:
            editor: 已结束的自动布局对话框。
            settings_dialog: 打开编辑器时的设置窗口。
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
        if (
            not owner._closing
            and (self.settings_dialog is settings_dialog or owner._launcher is settings_dialog)
            and is_widget_alive(settings_dialog)
        ):
            settings_dialog.show()
            settings_dialog.raise_()
            settings_dialog.activateWindow()
        if not accepted or owner._closing:
            return
        try:
            config = settings.validate_layout({"window_title": title, "mode": "auto", "layout": {}})
            owner.settings_controller.apply(
                save=lambda: settings.save_window_layout(name, title, {}, mode="auto"),
                request=lambda: owner.worker.switch_layout(name, config),
                after=lambda: owner._apply_layout_selection(name),
            )
        except Exception as exc:
            owner._on_settings_error(f"无法创建自动布局: {exc}")

    def close_dialogs_for_exit(self) -> bool:
        """主窗口关闭前协调关闭编辑器与设置窗口；用户取消编辑器关闭时返回 False。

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

    def close_settings_window(self) -> None:
        """主窗口正式退出时联动关闭设置窗口。"""
        if is_widget_alive(self.settings_dialog):
            assert self.settings_dialog is not None
            self.settings_dialog.close()
