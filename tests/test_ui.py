# -*- coding: utf-8 -*-
"""真实 Qt 控件、配置大厅与推理服务之间的交互回归。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QBoxLayout, QLabel, QStatusBar, QToolButton

from config import settings
from config.store import read_config
from config.version import APP_VERSION_TAG
from core.inference_process import InferenceWorker
from core.inference_protocol import Command
from ui.dialogs.layout_editor_dialog import LayoutEditorDialog
from ui.windows.launcher_window import LauncherWindow
from ui.windows.tracker_window import CardUI
from utils.layout_editor.coord import REGION_KEYS


class UITests(unittest.TestCase):
    """使用隔离 ConfigStore 与无窗口 Qt 平台验证主窗口和配置大厅交互。"""

    @classmethod
    def setUpClass(cls) -> None:
        """保留 QApplication 实例。"""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """创建指向临时配置文件的 ConfigStore 与主窗口，零全局配置补丁。"""
        directory = Path(__file__).parent / '.tmp' / uuid4().hex
        directory.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, directory)
        self.config_path = directory / 'config.yaml'
        self.config_path.write_text('custom_key: retained\n', encoding='utf-8')
        self.store = settings.create_file_store(
            str(self.config_path), default_config_path=str(self.config_path),
        )
        with patch.object(InferenceWorker, "start"):
            self.window = CardUI(config_store=self.store)
        self.warning = patch("ui.windows.tracker_window.QMessageBox.warning")
        self.warning.start()
        self.addCleanup(self.warning.stop)
        self.addCleanup(self.dispose_window, self.window)

    def dispose_window(self, window: CardUI) -> None:
        """关闭并销毁测试窗口，避免待处理 Qt 事件进入下个测试。

        Args:
            window: 当前测试创建的主窗口。
        """
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def make_launcher(self) -> LauncherWindow:
        """创建并绑定配置大厅，测试结束后自动销毁。

        Returns:
            已绑定到 ``self.window`` 的 ``LauncherWindow`` 实例。
        """
        launcher = LauncherWindow(self.window, config_store=self.store)
        self.window.attach_launcher(launcher)
        self.addCleanup(launcher.deleteLater)
        return launcher

    def test_cpu_bundle_only_offers_cpu_device(self) -> None:
        """CPU 发布版本只展示 CPU，普通源码与 CPU/GPU 版仍保留两个选项。"""
        for cpu_only, expected in ((True, ['CPU']), (False, ['CPU', 'GPU'])):
            with self.subTest(cpu_only=cpu_only):
                store = settings.create_memory_store(cpu_only_build=cpu_only)
                launcher = LauncherWindow(self.window, config_store=store)
                self.assertEqual(launcher.seg_device.labels, expected)
                launcher.close()
                launcher.deleteLater()

    def test_loading_notice_is_topmost_visible_and_cleared_after_startup(self) -> None:
        """关闭普通布局提示也显示首次较久提示，就绪后恢复正常标题。"""
        self.store.update_setting('show_layout_status', False)
        self.window.worker._set_state('starting')
        self.assertEqual(self.window.title_bar.caption_label.text(), '正在加载模型…')
        self.assertIn('首次', self.window.title_bar.status_label.text())
        self.assertIn('转换', self.window.title_bar.status_label.toolTip())
        self.assertFalse(self.window.findChildren(QStatusBar))
        self.window.worker._set_state('ready')
        self.assertNotIn('正在加载模型', self.window.title_bar.caption_label.text())
        self.assertNotIn('首次', self.window.title_bar.status_label.text())

    def test_switch_loading_notice_does_not_release_inflight_detection(self) -> None:
        """模型切换提示只改标题，待完成检测的 busy 不受影响。"""
        self.window.worker.state = 'ready'
        self.window._busy = True
        self.window.worker._pending[123] = Command(123, 1, 'switch_model', 'next')
        self.window.worker.model_loading_changed.emit(True)
        self.assertEqual(self.window.title_bar.caption_label.text(), '正在加载模型')
        self.assertIn('首次', self.window.title_bar.status_label.text())
        self.assertTrue(self.window._busy)
        self.window.worker._pending.clear()
        self.window.worker.model_loading_changed.emit(False)
        self.assertNotIn('正在加载模型', self.window.title_bar.caption_label.text())
        self.assertTrue(self.window._busy)

    def test_overwritten_current_layout_submits_new_coordinates_even_when_name_is_unchanged(self) -> None:
        """同名当前布局编辑后必须提交完整新配置，不能因名称相同跳过。"""
        name = self.window.layout_name
        updated = deepcopy(dict(self.store.current.window_layouts[name]))
        updated['mode'] = 'manual'
        updated['layout'] = {key: [.1, .1, .4, .3] for key in REGION_KEYS}
        updated['layout']['player_hand'] = [.12, .71, .82, .94]
        self.store.set_layout_in_memory(name, self.store.validate_layout(updated))
        with patch.object(self.window.worker, 'switch_layout', return_value=93) as switch:
            self.window.worker.state = 'ready'
            self.window.on_layout_changed(name)
            switch.assert_called_once_with(name, self.store.validate_layout(updated))
            self.window.worker.command_completed.emit(93, 'switch_layout', True, '')
        self.assertEqual(self.window.layout_name, name)

    def test_edit_button_opens_the_requested_item_instead_of_the_current_layout(self) -> None:
        """编辑图标明确指定布局，打开编辑器时临时隐藏配置大厅，关闭后恢复显示。"""
        launcher = self.make_launcher()
        launcher.show()
        finished_callbacks: list[object] = []

        with patch('ui.windows.tracker_window.LayoutEditorDialog') as editor_cls:
            editor = editor_cls.return_value
            editor.DialogCode.Accepted = 1
            editor.saved_layout_name = None
            editor.saved_set_current = False
            editor.finished.connect.side_effect = finished_callbacks.append
            self.window.on_layout_editor_clicked(launcher, '要编辑的另一项')
            self.assertEqual(editor_cls.call_args.kwargs['initial_layout_name'], '要编辑的另一项')
            self.assertTrue(launcher.isHidden())
            editor.show.assert_called_once()
            self.assertEqual(len(finished_callbacks), 1)
            finished_callbacks[0](0)
            self.assertFalse(launcher.isHidden())

    def test_panel_arrangement_reuses_history_and_does_not_reset_recognition(self) -> None:
        """上下与左右切换保留牌数、历史及控件，不触发后台配置或牌局重置。"""
        self.window.on_result_ready({'K': 2}, {'left': [['8', '9', '10', 'J', 'Q']]}, 20.)
        labels = dict(self.window.played_cards_labels)
        before = {key: label.text() for key, label in labels.items()}
        with patch.object(self.window.worker, 'update_settings') as update, \
                patch.object(self.window, '_reset_ui_to_total') as reset:
            self.window.on_panel_arrangement_changed(1)
            self.assertEqual(self.window.content_layout.direction(), QBoxLayout.Direction.LeftToRight)
            self.window.on_panel_arrangement_changed(0)
            self.assertEqual(self.window.content_layout.direction(), QBoxLayout.Direction.TopToBottom)
            update.assert_not_called()
            reset.assert_not_called()
        self.assertEqual(self.window.count_labels['K'].text(), '2')
        self.assertEqual(self.window.played_cards_labels, labels)
        self.assertEqual({key: label.text() for key, label in labels.items()}, before)
        self.assertTrue(before['left'].startswith('上  '))
        self.assertTrue(before['self'].startswith('本  '))
        self.assertTrue(before['right'].startswith('下  '))

    def test_rejected_detection_does_not_latch_busy(self) -> None:
        """服务拒绝请求时 UI 不会永远 busy。"""
        with patch.object(self.window.worker, "request_detect", return_value=False):
            self.window.request_one_update()
        self.assertFalse(self.window._busy)

    def test_failure_shows_restart_and_stops_timer(self) -> None:
        """故障原因和恢复入口均在窗口上可见。"""
        self.window.timer.start()
        self.window.worker.fail("missing model")
        self.assertFalse(self.window.timer.isActive())
        self.assertFalse(self.window.btn_retry.isHidden())
        self.assertIn("missing model", self.window.title_bar.status_label.toolTip())
        with patch.object(self.window.worker, "restart") as restart:
            self.window.btn_retry.click()
        restart.assert_called_once()

    def test_ready_does_not_override_user_pause(self) -> None:
        """重启成功后尊重用户原有的暂停状态。"""
        self.window.is_paused = True
        self.window.worker._set_state("ready")
        self.assertFalse(self.window.timer.isActive())

    def test_reset_clears_played_text_while_paused(self) -> None:
        """暂停时重置也会清除已有出牌记录文本。"""
        self.window.played_cards_labels["left"].setText("old cards")
        self.window._reset_ui_to_total()
        self.assertNotIn("old cards", self.window.played_cards_labels["left"].text())

    def test_manual_route_can_select_packed_or_original(self) -> None:
        """手动布局提供拼图/原图两种检测方式，切换到自动布局时禁用手动检测方式选择。"""
        layouts = {
            "手动布局 A": {"window_title": "Game A", "layout": {}, "mode": "manual"},
            "自动布局 B": {"window_title": "Game B", "layout": {}, "mode": "auto"},
        }
        self.store.commit_runtime_config(replace(self.store.current, window_layouts=layouts, current_layout="手动布局 A"))
        self.window.layout_name = "手动布局 A"
        launcher = self.make_launcher()
        self.assertEqual(launcher.seg_home_inference.labels, ["拼图检测", "原图检测"])
        self.assertTrue(launcher.seg_home_inference.isEnabled())
        launcher.refresh_layout_list("自动布局 B")
        self.assertFalse(launcher.seg_home_inference.isEnabled())

    def test_donation_and_about_pages_render_hidpi_qr_and_guide_link(self) -> None:
        """赞赏页按设备缩放倍率高清渲染二维码，关于页提供版本标签与外链入口。"""
        launcher = self.make_launcher()
        launcher.resize(880, 620)
        launcher._nav_buttons[3].click()
        launcher.show()
        self.app.processEvents()

        image_label = launcher.findChild(QLabel, "LauncherDonationQR")
        self.assertIsNotNone(image_label)
        assert image_label is not None
        pixmap = image_label.pixmap()
        self.assertIsNotNone(pixmap)
        source = QPixmap(str(Path(settings.RESOURCE_DIR) / "images" / "QR.png"))
        expected_ratio = source.width() / source.height()
        logical_size = pixmap.deviceIndependentSize()
        self.assertGreater(logical_size.width(), 200)
        self.assertLessEqual(logical_size.width(), image_label.contentsRect().width() + 1)
        self.assertLessEqual(logical_size.height(), image_label.contentsRect().height() + 1)
        self.assertAlmostEqual(pixmap.width() / pixmap.height(), expected_ratio, delta=0.02)
        with patch.object(image_label, "devicePixelRatioF", return_value=2.0):
            image_label._refresh_pixmap()
            hidpi_pixmap = image_label._hidpi_pixmap
            self.assertEqual(hidpi_pixmap.devicePixelRatio(), 2.0)
            self.assertGreater(hidpi_pixmap.width(), pixmap.width())

        guide_label = launcher.findChild(QLabel, "AboutUsageGuideLink")
        self.assertIsNotNone(guide_label)
        assert guide_label is not None
        self.assertTrue(guide_label.openExternalLinks())
        self.assertIn(APP_VERSION_TAG, launcher.lbl_version_pill.text())

    def test_performance_tooltip_distinguishes_model_and_pipeline(self) -> None:
        """设置按钮提供分阶段指标，不把子进程耗时误称物理显示延迟。"""
        self.window.on_performance_ready({'model_ms': 20., 'pipeline_ms': 35., 'model_calls': 2.})
        text = self.window.btn_settings.toolTip()
        self.assertIn('子进程整轮：35.0 ms', text)
        self.assertIn('模型调用次数：2', text)

    def test_manual_mode_persists_after_ack_and_failed_change_rolls_back(self) -> None:
        """检测方式等后端成功才落盘，重开显示已保存值，失败恢复旧选择。"""
        self.store.apply_runtime_updates({"PACKED_INFERENCE": True, "SHOW_CURRENT_SCREENSHOT": True})
        buffer = BytesIO()
        Image.new('RGB', (960, 608)).save(buffer, format='JPEG')
        self.window._preview_requested = True
        self.window._layout_status = '手动2区拼图'
        self.window.on_screenshot_ready(buffer.getvalue(), {})
        self.assertIn('拼图', self.window._screenshot_preview.windowTitle())

        launcher = self.make_launcher()
        self.window.worker.state = 'ready'
        with patch.object(self.window.worker, 'update_settings', return_value=41) as update:
            launcher.seg_home_inference.button(1).click()
            update.assert_called_once_with({'PACKED_INFERENCE': False})
            self.assertNotIn('packed_inference', read_config(str(self.config_path)))
            self.window.worker.command_completed.emit(41, 'update_settings', True, '')
        self.assertTrue(self.window._screenshot_preview.image_label._source_pixmap.isNull())
        self.assertIn('等待新帧', self.window._screenshot_preview.windowTitle())
        self.assertFalse(read_config(str(self.config_path))['packed_inference'])

        reopened = LauncherWindow(self.window, config_store=self.store)
        self.assertEqual(reopened.seg_home_inference.current_index, 1)
        reopened.deleteLater()

        with patch.object(self.window.worker, 'update_settings', return_value=42):
            launcher.seg_home_inference.button(0).click()
            self.window.worker.command_completed.emit(42, 'update_settings', False, 'backend error')
        self.assertEqual(launcher.seg_home_inference.current_index, 1)
        self.assertFalse(read_config(str(self.config_path))['packed_inference'])

    def test_pending_topmost_selection_survives_other_setting_ack(self) -> None:
        """非模态配置大厅打开期间修改置顶立即保存，其他刷新保留新值且不强行顶起主窗口。"""
        launcher = self.make_launcher()
        self.window._is_settings_open = True
        target = not self.store.current.always_on_top
        launcher.switch_topmost.setChecked(target)
        self.window._refresh_open_settings()
        self.assertEqual(launcher.switch_topmost.isChecked(), target)
        self.assertEqual(self.store.current.always_on_top, target)
        self.window._is_settings_open = False

    def test_start_failure_during_constructor_has_recovery_controls(self) -> None:
        """构造时同步启动失败也能显示恢复按钮。"""
        with patch.object(InferenceWorker, "start", autospec=True, side_effect=lambda worker: worker.fail("startup")):
            window = CardUI(config_store=self.store)
        self.addCleanup(self.dispose_window, window)
        self.assertFalse(window.btn_retry.isHidden())
        self.assertIn("startup", window.title_bar.status_label.toolTip())

    def test_current_layout_is_not_deleted_before_switch_ack(self) -> None:
        """删除当前布局时，替代布局切换失败必须保留原配置。"""
        self.store.save_window_layout("备用布局", "Other", {}, set_current=False, mode="auto")
        launcher = self.make_launcher()
        self.window.worker.state = "ready"
        old_name = self.window.layout_name
        with patch.object(self.window.worker, "switch_layout", return_value=17), patch.object(
            self.store, "delete_window_layout",
        ) as delete:
            self.assertTrue(self.window.on_layout_delete_clicked(launcher, old_name))
            delete.assert_not_called()
            self.window.worker.command_completed.emit(17, "switch_layout", False, "failed")
            delete.assert_not_called()
        self.assertEqual(self.window.layout_name, old_name)

    def test_editor_does_not_report_success_after_save_failure(self) -> None:
        """底层保存失败时编辑器保持打开且没有成功消息。"""
        with patch("ui.dialogs.layout_editor_dialog.list_visible_window_titles", return_value=["Game"]):
            dialog = LayoutEditorDialog(self.window, initial_layout_name="new", config_store=self.store)
        with patch.object(
            dialog, "_build_normalized_layout", return_value=({}, None),
        ), patch("ui.dialogs.layout_editor_dialog.get_layout_config", return_value=None), patch(
            "ui.dialogs.layout_editor_dialog.save_layout", side_effect=PermissionError("locked"),
        ), patch("ui.dialogs.layout_editor_dialog.QMessageBox.critical") as failure, patch(
            "ui.dialogs.layout_editor_dialog.QMessageBox.information",
        ) as success:
            dialog._save_layout()
        failure.assert_called_once()
        success.assert_not_called()
        self.assertIsNone(dialog.saved_layout_name)
        dialog.close()

    def test_auto_layout_saves_only_after_backend_ack(self) -> None:
        """自动布局选择窗口后无需框选，且等待子进程成功才写配置。"""
        launcher = self.make_launcher()
        self.window.worker.state = "ready"
        with patch("ui.windows.tracker_window.list_visible_window_titles", return_value=["Game"]), patch(
            "ui.windows.tracker_window.AutoLayoutDialog",
        ) as editor, patch.object(self.window.worker, "switch_layout", return_value=51) as switch, patch.object(
            self.store, "save_window_layout",
        ) as save:
            editor.return_value.DialogCode.Accepted = 1
            editor.return_value.layout_name = '我的自动布局'
            editor.return_value.window_title = 'Game'
            callbacks: list[object] = []
            editor.return_value.finished.connect.side_effect = callbacks.append
            self.window.on_auto_layout_clicked(launcher)
            callbacks[0](1)
            save.assert_not_called()
            switch.assert_called_once_with("我的自动布局", {"window_title": "Game", "layout": {}, "mode": "auto"})
            self.window.worker.command_completed.emit(51, "switch_layout", True, "")
            save.assert_called_once_with("我的自动布局", "Game", {}, mode="auto")

    def test_auto_layout_cancel_does_not_change_configuration(self) -> None:
        """取消窗口选择不发命令也不写配置。"""
        launcher = self.make_launcher()
        with patch("ui.windows.tracker_window.list_visible_window_titles", return_value=["Game"]), patch(
            "ui.windows.tracker_window.AutoLayoutDialog",
        ) as editor, patch.object(self.window.worker, "switch_layout") as switch, patch.object(
            self.store, "save_window_layout",
        ) as save:
            editor.return_value.DialogCode.Accepted = 1
            callbacks: list[object] = []
            editor.return_value.finished.connect.side_effect = callbacks.append
            self.window.on_auto_layout_clicked(launcher)
            callbacks[0](0)
            switch.assert_not_called()
            save.assert_not_called()

    def test_named_auto_preset_persists_after_ack_and_is_reusable_without_window_picker(self) -> None:
        """命名自动布局保存完整目标，重开后直接选用而不再次枚举窗口。"""
        launcher = self.make_launcher()
        self.window.worker.state = 'ready'
        with patch('ui.windows.tracker_window.list_visible_window_titles', return_value=['Game']), \
                patch('ui.windows.tracker_window.AutoLayoutDialog') as editor, \
                patch.object(self.window.worker, 'switch_layout', return_value=71):
            editor.return_value.DialogCode.Accepted = 1
            editor.return_value.layout_name = '可复用自动布局'
            editor.return_value.window_title = 'Game'
            callbacks: list[object] = []
            editor.return_value.finished.connect.side_effect = callbacks.append
            self.window.on_auto_layout_clicked(launcher)
            callbacks[0](1)
            self.assertNotIn('可复用自动布局', self.store.current.window_layouts)
            self.window.worker.command_completed.emit(71, 'switch_layout', True, '')
        saved = read_config(str(self.config_path))
        expected = {'window_title': 'Game', 'mode': 'auto', 'layout': {}}
        self.assertEqual(saved['window_layouts']['可复用自动布局'], expected)
        self.assertEqual(saved['current_layout'], '可复用自动布局')
        with patch('ui.windows.tracker_window.list_visible_window_titles') as picker, \
                patch.object(self.window.worker, 'switch_layout', return_value=72) as switch:
            self.window.on_layout_changed('可复用自动布局')
            switch.assert_called_once_with('可复用自动布局', expected)
            picker.assert_not_called()
            self.window.worker.command_completed.emit(72, 'switch_layout', True, '')

    def test_failed_auto_preset_creation_does_not_save_or_change_current_layout(self) -> None:
        """后端拒绝新自动布局时不写入草稿，也不更改活动布局。"""
        old_name = self.window.layout_name
        launcher = self.make_launcher()
        self.window.worker.state = 'ready'
        with patch('ui.windows.tracker_window.list_visible_window_titles', return_value=['Game']), \
                patch('ui.windows.tracker_window.AutoLayoutDialog') as editor, \
                patch.object(self.window.worker, 'switch_layout', return_value=73), \
                patch.object(self.store, 'save_window_layout') as save:
            editor.return_value.DialogCode.Accepted = 1
            editor.return_value.layout_name = '未成功的自动布局'
            editor.return_value.window_title = 'Game'
            callbacks: list[object] = []
            editor.return_value.finished.connect.side_effect = callbacks.append
            self.window.on_auto_layout_clicked(launcher)
            callbacks[0](1)
            self.window.worker.command_completed.emit(73, 'switch_layout', False, '拒绝')
            save.assert_not_called()
        self.assertEqual(self.window.layout_name, old_name)

    def test_title_bar_omits_donation_button(self) -> None:
        """标题栏仅保留设置、暂停/继续、重置三个操作按钮，不含赞赏爱心入口。"""
        self.assertFalse(hasattr(self.window, 'btn_donation'))
        self.assertFalse(hasattr(self.window.title_bar, 'donation_button'))
        action_buttons = self.window.title_bar.findChildren(QToolButton, 'MainTitleBarAction')
        self.assertEqual(
            action_buttons,
            [self.window.btn_settings, self.window.btn_pause, self.window.btn_reset],
        )

    def test_opening_trigger_setting_syncs_mirror_controls_and_rolls_back_on_failure(self) -> None:
        """首页与常规页开局触发镜像同步，等后端确认才落盘、失败回滚。"""
        self.store.apply_runtime_updates({'OPENING_TRIGGER': 'bottom_only'})
        launcher = self.make_launcher()
        self.assertEqual(launcher.seg_arrangement.labels, ['上下排列', '左右排列'])
        self.assertEqual(launcher.seg_home_trigger.labels, ['仅底牌', '仅手牌'])
        self.assertEqual(launcher.seg_home_trigger.current_index, 0)
        self.assertEqual(launcher.seg_general_trigger.current_index, 0)

        self.window.worker.state = 'ready'
        with patch.object(self.window.worker, 'update_settings', return_value=77) as update_call:
            launcher.seg_home_trigger.button(1).click()
            update_call.assert_called_once_with({'OPENING_TRIGGER': 'hand_only'})
            self.assertEqual(launcher.seg_general_trigger.current_index, 1)
        self.assertEqual(self.store.current.opening_trigger, 'bottom_only')
        self.window.worker.command_completed.emit(77, 'update_settings', True, '')
        self.assertEqual(self.store.current.opening_trigger, 'hand_only')

        with patch.object(self.window.worker, 'update_settings', return_value=78):
            launcher.seg_general_trigger.button(0).click()
            self.assertEqual(launcher.seg_home_trigger.current_index, 0)
        self.window.worker.command_completed.emit(78, 'update_settings', False, 'rejected')
        self.assertEqual(self.store.current.opening_trigger, 'hand_only')
        self.assertEqual(launcher.seg_home_trigger.current_index, 1)
        self.assertEqual(launcher.seg_general_trigger.current_index, 1)

    def test_settings_keeps_detection_running_and_preserves_manual_pause(self) -> None:
        """非模态配置大厅打开期间继续检测，关闭不打断连续帧，手动暂停仍有效。"""
        for paused in (False, True):
            with self.subTest(paused=paused):
                self.window.worker.state = 'ready'
                self.window.is_paused = paused
                self.window._busy = False
                self.window.timer.stop()
                self.window._start_timer_if_allowed()

                with patch.object(self.window.worker, 'request_detect', return_value=True) as detect, \
                        patch.object(self.window, '_touch_no_target_time') as touch:
                    self.window.on_settings_clicked()
                    launcher = self.window._launcher
                    assert launcher is not None
                    self.assertTrue(launcher.isVisible())
                    self.assertEqual(self.window.timer.isActive(), not paused)
                    self.window.request_one_update()
                    launcher.close()
                    self.app.processEvents()
                    self.assertEqual(detect.call_count, int(not paused))
                    touch.assert_not_called()
                self.assertEqual(self.window.is_paused, paused)
                self.assertEqual(self.window.timer.isActive(), not paused)

    def test_settings_entry_reuses_already_attached_launcher(self) -> None:
        """重复点击设置按钮复用同一个配置大厅实例，不重复创建。"""
        launcher = self.make_launcher()
        self.window.on_settings_clicked()
        self.window.on_settings_clicked()
        self.assertIs(self.window._launcher, launcher)

    def test_layout_status_does_not_overwrite_worker_failure(self) -> None:
        """自动定位提示不能覆盖进程异常原因。"""
        self.window.worker.fail("missing model")
        before = self.window.title_bar.status_label.toolTip()
        self.window.on_layout_status_changed("自动布局：已定位")
        self.assertEqual(self.window.title_bar.status_label.toolTip(), before)

    def test_reset_time_and_confidence_display_handle_integer_and_out_of_range_values(self) -> None:
        """整数结束时长和越界置信度配置都能回显到最近有效下拉项。"""
        self.store.commit_runtime_config(replace(self.store.current, reset_time=3, yolo_confidence_threshold=0.95))
        launcher = self.make_launcher()
        self.assertEqual(launcher.combo_reset_time.currentText(), '3.0秒')
        self.assertEqual(launcher.combo_confidence.currentText(), '0.8')

    def test_qt_message_handler_tolerates_none_stderr_and_release_excludes_onnx_cache(self) -> None:
        """无控制台空标准流下 Qt 日志处理器不崩溃，打包脚本不收录机器导出的 best.onnx。"""
        import main as app_main
        from scripts import build_release
        with patch.object(sys, '__stderr__', None), patch.object(sys, 'stderr', None):
            app_main._qt_message_handler(None, None, 'Qt runtime warning')
        with tempfile.TemporaryDirectory(dir='tests/.tmp') as temp_dir:
            staging = Path(temp_dir) / 'inputs'
            recorded = build_release.prepare_inputs(staging)
            self.assertTrue(all(not str(item['file']).endswith('.onnx') for item in recorded))
            self.assertEqual(list((staging / 'yolo/weights').rglob('*.onnx')), [])
            self.assertTrue((staging / 'ui/theme/ui.qss').is_file())

    def test_advanced_confidence_steps_and_reference_limit_setting(self) -> None:
        """置信度为 0.4～0.8 步长 0.05；参考图张数支持 5～15 张（步长 2 含默认 10 张）并持久化。"""
        launcher = self.make_launcher()
        conf_items = [launcher.combo_confidence.itemText(i) for i in range(launcher.combo_confidence.count())]
        self.assertEqual(conf_items, ['0.4', '0.45', '0.5', '0.55', '0.6', '0.65', '0.7', '0.75', '0.8'])
        ref_items = [launcher.combo_ref_limit.itemText(i) for i in range(launcher.combo_ref_limit.count())]
        self.assertEqual(ref_items, ['5张', '7张', '9张', '10张', '11张', '13张', '15张'])

        self.window.on_layout_reference_limit_changed(6)
        self.assertEqual(self.store.current.layout_reference_limit, 15)
        self.assertEqual(read_config(str(self.config_path))['layout_reference_limit'], 15)

    def test_worker_finished_dispatches_immediately_when_cycle_exceeds_interval(self) -> None:
        """单轮耗时达到检测间隔时立刻异步派发下一帧；未达到间隔时仍交由定时器按原节奏触发。"""
        self.window.worker.state = "ready"
        self.window.is_paused = False
        self.window.detect_interval_sec = 0.25
        self.window.timer.start(250)
        self.window._busy = True
        with patch("ui.windows.tracker_window.time.perf_counter", return_value=10.30), \
                patch("ui.windows.tracker_window.QTimer.singleShot") as single_shot:
            self.window._last_cycle_start = 10.00  # 耗时 300ms >= 250ms
            self.window.on_worker_finished()
            self.assertFalse(self.window._busy)
            single_shot.assert_called_once_with(0, self.window.request_one_update)

        self.window._busy = True
        with patch("ui.windows.tracker_window.time.perf_counter", return_value=10.10), \
                patch("ui.windows.tracker_window.QTimer.singleShot") as single_shot:
            self.window._last_cycle_start = 10.00  # 耗时 100ms < 250ms
            self.window.on_worker_finished()
            self.assertFalse(self.window._busy)
            single_shot.assert_not_called()


if __name__ == "__main__":
    unittest.main()
