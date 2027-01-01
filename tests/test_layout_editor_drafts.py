# -*- coding: utf-8 -*-
"""页内布局编辑工作台（手动框选与自动布局）草稿校验、参考图管理与目标一致性回归。"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
import yaml

from config import settings
from config.app_config import AppConfig
from config.store import read_config
from ui.widgets.layout_workspace import LayoutEditorWorkspace
from utils.layout_editor.coord import REGION_KEYS, sanitize_pixel_rect


class LayoutWorkspaceDraftTests(unittest.TestCase):
    """使用隔离配置和合成图片验证页内布局编辑工作台的手动与自动草稿行为。"""

    @classmethod
    def setUpClass(cls) -> None:
        """保留 Qt 应用实例。"""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """构造甲为当前、乙为编辑目标的隔离 ConfigStore 与工作台实例。"""
        directory = self.enterContext(tempfile.TemporaryDirectory(dir="tests/.tmp"))
        self.path = Path(directory) / "config.yaml"
        regions = {key: [0.1, 0.1, 0.4, 0.3] for key in REGION_KEYS}
        layouts = {
            name: {"mode": "manual", "window_title": "Game", "layout": deepcopy(regions)}
            for name in ("甲", "乙")
        }
        self.path.write_text(yaml.safe_dump({"window_layouts": layouts, "current_layout": "甲"}), encoding="utf-8")
        self.store = settings.create_file_store(str(self.path), default_config_path=str(self.path))
        self.workspace = LayoutEditorWorkspace(
            config_store=self.store,
            window_titles_provider=lambda: ["Game", "Other"],
        )
        self.workspace.open_session("manual", "乙")
        self.enterContext(patch("ui.controllers.capture_hide.AppWindowCaptureHider.hide_for_capture"))
        self.enterContext(patch("ui.controllers.capture_hide.AppWindowCaptureHider.restore"))

    def tearDown(self) -> None:
        """销毁工作台及子定时器。"""
        self.dispose_workspace(self.workspace)

    def dispose_workspace(self, workspace: LayoutEditorWorkspace) -> None:
        """销毁指定工作台及延迟事件。

        Args:
            workspace: 当前测试创建的工作台控件。
        """
        workspace._dirty = False
        workspace.close()
        workspace.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def capture(self, size: tuple[int, int] = (1000, 600)) -> None:
        """使用合成截图走实际工作台接收流程。

        Args:
            size: 原图尺寸。
        """
        with patch("ui.widgets.layout_workspace.capture_window_by_title", return_value=Image.new("RGB", size)):
            self.workspace._capture_window()

    def change_hand(self) -> None:
        """模拟框选改变本家手牌，其他牌区保持不变。"""
        rects = self.workspace.canvas.get_rects()
        rects["player_hand"] = (50, 60, 400, 180)
        self.workspace.canvas.set_rects(rects)
        self.workspace._on_canvas_rect_changed("player_hand")

    def test_same_name_edit_overwrites_only_that_layout_and_keeps_current_until_ack(self) -> None:
        """乙同名保存直接确认覆盖磁盘和内存（不弹覆盖同名警告），甲及当前布局不被提前修改。"""
        self.capture()
        self.change_hand()
        saved_events: list[tuple[str, bool]] = []
        self.workspace.manual_saved.connect(lambda n, c: saved_events.append((n, c)))
        with patch(
            "ui.widgets.layout_workspace.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as question:
            self.workspace._save_manual_layout()
        # 仅弹出一次五区完整性二次确认，不弹「覆盖已有布局」警告
        question.assert_called_once()
        self.assertEqual(question.call_args.args[1], "确认保存布局")
        config = read_config(str(self.path))
        self.assertEqual(config["window_layouts"]["乙"]["layout"]["player_hand"], [0.05, 0.1, 0.4, 0.3])
        self.assertEqual(config["window_layouts"]["甲"]["layout"]["player_hand"], [0.1, 0.1, 0.4, 0.3])
        self.assertEqual(config["current_layout"], "甲")
        self.assertEqual(saved_events, [("乙", True)])

    def test_recapture_rescales_unsaved_draft_instead_of_reloading_saved_rects(self) -> None:
        """截图尺寸翻倍时草稿框跟随翻倍，不恢复成旧配置。"""
        self.capture()
        self.change_hand()
        self.capture((2000, 1200))
        self.assertEqual(self.workspace.canvas.get_rects()["player_hand"], (100, 120, 800, 360))
        self.assertTrue(self.workspace._dirty)

    def test_reopening_loads_saved_reference_and_all_regions_without_capturing(self) -> None:
        """保存后重新编辑直接读取本机截图和五区，不调用实时截图接口。"""
        self.capture()
        self.change_hand()
        with patch(
            "ui.widgets.layout_workspace.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.workspace._save_manual_layout()
        with patch("ui.widgets.layout_workspace.capture_window_by_title") as capture:
            reopened = LayoutEditorWorkspace(
                config_store=self.store,
                window_titles_provider=lambda: ["Game", "Other"],
            )
            reopened.open_session("manual", "乙")
            self.addCleanup(self.dispose_workspace, reopened)
            capture.assert_not_called()
        self.assertEqual(reopened.canvas.image_size, (1000, 600))
        self.assertEqual(set(reopened.canvas.get_rects()), set(REGION_KEYS))
        self.assertEqual(reopened.canvas.get_rects()["player_hand"], (50, 60, 400, 180))
        self.assertFalse(reopened._dirty)

    def test_capture_and_recapture_do_not_resize_or_move_editor(self) -> None:
        """大图在当前视口内缩放，初次/再次截图均保留外窗尺寸和位置。"""
        self.workspace.resize(920, 620)
        self.workspace.show()
        self.app.processEvents()
        geometry = self.workspace.geometry()
        self.capture((4000, 2400))
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(self.workspace.geometry(), geometry)
        self.workspace.resize(1024, 700)
        self.app.processEvents()
        geometry = self.workspace.geometry()
        self.capture((1600, 900))
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(self.workspace.geometry(), geometry)
        self.assertLessEqual(self.workspace.canvas.width(), self.workspace.canvas_scroll.viewport().width())
        self.assertLessEqual(self.workspace.canvas.height(), self.workspace.canvas_scroll.viewport().height())

    def test_changed_target_requires_fresh_capture_and_does_not_reuse_other_windows_boxes(self) -> None:
        """切换窗口后禁止保存旧图，成功截取新窗口时从空牌区开始。"""
        self.capture()
        self.workspace.combo_manual_window.setCurrentText("Other")
        layout, error = self.workspace._build_normalized_layout()
        self.assertIsNone(layout)
        self.assertIn("目标窗口", error or "")
        self.capture()
        self.assertEqual(self.workspace._captured_window_title, "Other")
        self.assertEqual(self.workspace.canvas.get_rects(), {})

    def test_capture_failure_keeps_existing_unsaved_boxes(self) -> None:
        """截图报错保留已有图和草稿，恢复截图按钮并显示原因。"""
        self.capture()
        self.change_hand()
        before = self.workspace.canvas.get_rects()
        with patch("ui.widgets.layout_workspace.capture_window_by_title", side_effect=OSError("capture failed")), \
                patch("ui.widgets.layout_workspace.QMessageBox.warning") as warning:
            self.workspace._capture_window()
        self.assertEqual(self.workspace.canvas.get_rects(), before)
        self.assertFalse(self.workspace._capturing)
        self.assertTrue(self.workspace.btn_capture.isEnabled())
        warning.assert_called_once()

    def test_reverse_drag_can_cover_the_complete_right_and_bottom_edges(self) -> None:
        """从右下向左上框选可以完整覆盖全图，不丢失最右列或最下行。"""
        self.assertEqual(sanitize_pixel_rect((1200, 800, -10, -20), 1000, 600), (0, 0, 1000, 600))

    def test_direct_save_still_rejects_incomplete_regions(self) -> None:
        """直接保存阻止缺少任何牌区的配置写盘并给出明确引导提示。"""
        self.capture()
        rects = self.workspace.canvas.get_rects()
        del rects["landlord_cards"]
        self.workspace.canvas.set_rects(rects)
        saved_events: list[tuple[str, bool]] = []
        self.workspace.manual_saved.connect(lambda n, c: saved_events.append((n, c)))
        with patch("ui.widgets.layout_workspace.save_layout") as save, \
                patch("ui.widgets.layout_workspace.QMessageBox.information") as info:
            self.workspace._save_manual_layout()
        save.assert_not_called()
        info.assert_called_once()
        self.assertEqual(saved_events, [])

    def test_manual_editor_refuses_to_overwrite_auto_layout_with_same_name(self) -> None:
        """手动布局保存时禁止跨模式覆盖已存在的同名自动布局。"""
        self.store.save_window_layout("自动甲", "Game", {}, set_current=False, mode="auto")
        self.capture()
        self.workspace.edit_manual_name.setText("自动甲")
        with patch("ui.widgets.layout_workspace.save_layout") as save, \
                patch("ui.widgets.layout_workspace.QMessageBox.warning") as warning:
            self.workspace._save_manual_layout()
        save.assert_not_called()
        warning.assert_called_once()
        self.assertEqual(self.store.current.window_layouts["自动甲"]["mode"], "auto")

    def test_multiple_captures_keep_fifo_and_preserve_boxes_when_switching(self) -> None:
        """同窗多次截图保留最新上限张数，左右切换参考图时框选完整保留并叠加显示。"""
        self.store.update_setting("layout_reference_limit", 5)
        colors = [(10, 0, 0), (20, 0, 0), (30, 0, 0), (40, 0, 0), (50, 0, 0), (60, 0, 0)]
        for idx, color in enumerate(colors):
            with patch(
                "ui.widgets.layout_workspace.capture_window_by_title",
                return_value=Image.new("RGB", (1000, 600), color),
            ):
                self.workspace._capture_window()
            if idx == 0:
                self.change_hand()

        self.assertEqual(len(self.workspace._reference_images), 5)
        self.assertEqual(self.workspace.lbl_reference_counter.text(), "参考图 5 / 5")
        self.assertFalse(self.workspace.btn_next_reference.isEnabled())
        self.assertTrue(self.workspace.btn_prev_reference.isEnabled())
        assert self.workspace._captured_image is not None
        self.assertEqual(self.workspace._captured_image.getpixel((0, 0)), (60, 0, 0))
        self.assertEqual(self.workspace.canvas.get_rects()["player_hand"], (50, 60, 400, 180))

        for _ in range(4):
            self.workspace.btn_prev_reference.click()
        self.assertEqual(self.workspace.lbl_reference_counter.text(), "参考图 1 / 5")
        self.assertFalse(self.workspace.btn_prev_reference.isEnabled())
        self.assertTrue(self.workspace.btn_next_reference.isEnabled())
        self.assertEqual(self.workspace._captured_image.getpixel((0, 0)), (20, 0, 0))
        self.assertEqual(self.workspace.canvas.get_rects()["player_hand"], (50, 60, 400, 180))

        with patch(
            "ui.widgets.layout_workspace.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.workspace._save_manual_layout()
        with patch("ui.widgets.layout_workspace.capture_window_by_title") as capture:
            reopened = LayoutEditorWorkspace(
                config_store=self.store,
                window_titles_provider=lambda: ["Game", "Other"],
            )
            reopened.open_session("manual", "乙")
            self.addCleanup(self.dispose_workspace, reopened)
            capture.assert_not_called()
        self.assertEqual(len(reopened._reference_images), 5)
        self.assertEqual(reopened.lbl_reference_counter.text(), "参考图 5 / 5")
        reopened.btn_prev_reference.click()
        self.assertEqual(reopened.lbl_reference_counter.text(), "参考图 4 / 5")
        self.assertEqual(reopened.canvas.get_rects()["player_hand"], (50, 60, 400, 180))

    def test_delete_current_reference_updates_navigation_cache_and_preserves_rects(self) -> None:
        """删除当前参考图保留已框选区域并同步磁盘缓存，删空后复位画布。"""
        from utils.layout_editor.reference_store import load_reference_images

        colors = [(10, 0, 0), (20, 0, 0), (30, 0, 0)]
        for color in colors:
            with patch(
                "ui.widgets.layout_workspace.capture_window_by_title",
                return_value=Image.new("RGB", (1000, 600), color),
            ):
                self.workspace._capture_window()
        self.change_hand()
        self.assertEqual(self.workspace.lbl_reference_counter.text(), "参考图 3 / 3")
        self.assertTrue(self.workspace.btn_delete_reference.isEnabled())

        self.workspace.btn_prev_reference.click()
        assert self.workspace._captured_image is not None
        self.assertEqual(self.workspace._captured_image.getpixel((0, 0)), (20, 0, 0))
        self.workspace.btn_delete_reference.click()
        self.assertEqual(len(self.workspace._reference_images), 2)
        self.assertEqual(self.workspace.lbl_reference_counter.text(), "参考图 2 / 2")
        self.assertEqual(self.workspace._captured_image.getpixel((0, 0)), (30, 0, 0))
        self.assertEqual(self.workspace.canvas.get_rects()["player_hand"], (50, 60, 400, 180))
        self.assertEqual(len(load_reference_images("乙", "Game", config_store=self.store)), 2)

        self.workspace.btn_delete_reference.click()
        self.assertEqual(self.workspace.lbl_reference_counter.text(), "参考图 1 / 1")
        self.workspace.btn_delete_reference.click()
        self.assertEqual(self.workspace.lbl_reference_counter.text(), "参考图 0 / 0")
        self.assertIsNone(self.workspace._captured_image)
        self.assertFalse(self.workspace.btn_delete_reference.isEnabled())
        layout, error = self.workspace._build_normalized_layout()
        self.assertIsNone(layout)
        self.assertIsNotNone(error)
        self.assertEqual(load_reference_images("乙", "Game", config_store=self.store), [])

        # 删空后对同一窗口再次截屏，刚才未保存的手牌框草稿应完整保留
        self.capture((1000, 600))
        self.assertEqual(self.workspace.canvas.get_rects()["player_hand"], (50, 60, 400, 180))

    def test_new_layout_auto_captures_on_window_pick_and_prefills_default_regions(self) -> None:
        """新建布局选定窗口后自动截屏并预置默认五区，可直接微调保存。"""
        ws = LayoutEditorWorkspace(
            config_store=self.store,
            window_titles_provider=lambda: ["Game", "Other"],
        )
        ws.open_session("manual", None)
        self.addCleanup(self.dispose_workspace, ws)
        self.assertIsNone(ws._captured_image)
        with patch(
            "ui.widgets.layout_workspace.capture_window_by_title",
            return_value=Image.new("RGB", (1000, 600), (40, 80, 120)),
        ) as capture:
            ws.combo_manual_window.setCurrentIndex(0)
            ws.combo_manual_window.activated.emit(0)
        capture.assert_called_once_with("Game")
        self.assertIsNotNone(ws._captured_image)
        self.assertEqual(len(ws.canvas.get_rects()), 5)

    def test_auto_mode_long_title_preserves_full_saved_target(self) -> None:
        """自动布局长窗口标题提交后仍保留完整原始标题，不截断。"""
        title = "很长的游戏窗口标题-" * 70
        ws = LayoutEditorWorkspace(config_store=self.store, window_titles_provider=lambda: [title])
        ws.open_session("auto", None)
        self.addCleanup(self.dispose_workspace, ws)
        ws.combo_auto_window.setCurrentIndex(0)
        ws.edit_auto_name.setText("我的自动布局")
        submitted: list[tuple[str, str]] = []
        ws.auto_saved.connect(lambda n, t: submitted.append((n, t)))
        ws.btn_save.click()
        self.assertEqual(submitted, [("我的自动布局", title)])

    def test_auto_mode_user_name_survives_target_change(self) -> None:
        """自动布局用户主动命名后切换目标不会被默认名称覆盖。"""
        ws = LayoutEditorWorkspace(config_store=self.store, window_titles_provider=lambda: ["A", "B"])
        ws.open_session("auto", None)
        self.addCleanup(self.dispose_workspace, ws)
        ws.combo_auto_window.setCurrentIndex(0)
        ws.edit_auto_name.selectAll()
        QTest.keyClicks(ws.edit_auto_name, "Saved game")
        ws.combo_auto_window.setCurrentIndex(1)
        self.assertEqual(ws.edit_auto_name.text(), "Saved game")
        self.assertEqual(ws.combo_auto_window.toolTip(), "B")

    def test_auto_mode_existing_preset_reopens_target_even_when_window_is_not_running(self) -> None:
        """编辑已保存自动布局可恢复名称与暂未运行的窗口，取消不写盘。"""
        store = settings.create_memory_store(
            AppConfig(window_layouts={"已保存": {"window_title": "Not running", "mode": "auto", "layout": {}}})
        )
        ws = LayoutEditorWorkspace(config_store=store, window_titles_provider=lambda: ["Other"])
        ws.open_session("auto", "已保存")
        self.addCleanup(self.dispose_workspace, ws)
        self.assertEqual(ws.edit_auto_name.text(), "已保存")
        self.assertEqual(ws.combo_auto_window.currentText(), "Not running")
        with patch.object(store, "save_window_layout") as save:
            ws.btn_cancel.click()
            save.assert_not_called()

    def test_auto_mode_validation_collision_and_overwrite_decline_keep_draft(self) -> None:
        """自动布局空名、手动同名、拒绝覆盖均不提交，确认自动覆盖后才发射提交信号。"""
        store = settings.create_memory_store(
            AppConfig(window_layouts={
                "Manual": {"window_title": "M", "layout": {}},
                "Auto": {"window_title": "A", "mode": "auto", "layout": {}},
            })
        )
        ws = LayoutEditorWorkspace(config_store=store, window_titles_provider=lambda: ["Game"])
        ws.open_session("auto", None)
        self.addCleanup(self.dispose_workspace, ws)
        ws.combo_auto_window.setCurrentIndex(0)
        submitted: list[tuple[str, str]] = []
        ws.auto_saved.connect(lambda n, t: submitted.append((n, t)))

        ws.edit_auto_name.setText(" ")
        with patch("ui.widgets.layout_workspace.QMessageBox.information") as info:
            ws.btn_save.click()
            info.assert_called_once()
        self.assertEqual(submitted, [])

        ws.edit_auto_name.setText("Manual")
        with patch("ui.widgets.layout_workspace.QMessageBox.warning") as warning:
            ws.btn_save.click()
            warning.assert_called_once()
        self.assertEqual(submitted, [])

        ws.edit_auto_name.setText("Auto")
        with patch("ui.widgets.layout_workspace.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            ws.btn_save.click()
        self.assertEqual(submitted, [])

        with patch("ui.widgets.layout_workspace.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            ws.btn_save.click()
        self.assertEqual(submitted, [("Auto", "Game")])


if __name__ == "__main__":
    unittest.main()
