# -*- coding: utf-8 -*-
"""现代化配置大厅、跳过大厅偏好与后台模型预加载流转回归测试。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox
import yaml

from config import settings
from config.app_config import AppConfig, PLACEHOLDER_LAYOUT_NAME
from config.store import read_config
from core.inference_process import InferenceWorker
from ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS, build_launcher_stylesheet
from ui.windows.launcher_window import LauncherWindow
from ui.windows.tracker_window import CardUI
from utils.layout_editor.coord import DEFAULT_MANUAL_LAYOUT_TEMPLATE


class LauncherTests(unittest.TestCase):
    """使用隔离 ConfigStore 验证配置大厅 UI 交互、跳过启动逻辑与悬浮窗流转。"""

    @classmethod
    def setUpClass(cls) -> None:
        """共用单个无头 QApplication 实例。"""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """创建隔离临时配置与 ConfigStore，零全局配置补丁。"""
        directory = Path(__file__).parent / ".tmp" / uuid4().hex
        directory.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, directory)
        self.config_path = directory / "config.yaml"

        sample_regions = {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()}
        layouts = {
            "JJ斗地主": {"mode": "manual", "window_title": "MuMu安卓设备", "layout": sample_regions},
            "欢乐自动": {"mode": "auto", "window_title": "欢乐斗地主", "layout": {}},
        }
        self.config_path.write_text(
            yaml.safe_dump(
                {
                    "custom_key": "kept",
                    "window_layouts": layouts,
                    "current_layout": "JJ斗地主",
                    "skip_launcher": False,
                },
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        self.store = settings.create_file_store(str(self.config_path), default_config_path=str(self.config_path))

        with patch.object(InferenceWorker, "start"):
            self.window = CardUI(auto_start_detect=False, config_store=self.store)
        self.launcher = LauncherWindow(self.window, config_store=self.store)
        self.window.attach_launcher(self.launcher)
        self.addCleanup(self._dispose)

    def _dispose(self) -> None:
        """回收窗口与延迟事件，避免污染后续用例。"""
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_should_skip_launcher_requires_both_flag_and_usable_layout(self) -> None:
        """仅当开启跳过偏好且存在有效非占位布局时才跳过配置大厅。"""
        self.assertTrue(self.store.has_usable_layout())
        self.assertFalse(self.store.should_skip_launcher())

        self.store.update_setting("skip_launcher", True)
        self.assertTrue(self.store.should_skip_launcher())

        placeholder_store = settings.create_memory_store(
            AppConfig(
                skip_launcher=True,
                current_layout=PLACEHOLDER_LAYOUT_NAME,
                window_layouts={
                    PLACEHOLDER_LAYOUT_NAME: {
                        "mode": "manual",
                        "window_title": "请在设置中选择游戏窗口",
                        "layout": {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()},
                    }
                },
            )
        )
        self.assertFalse(placeholder_store.has_usable_layout())
        self.assertFalse(placeholder_store.should_skip_launcher())

    def test_launcher_preloads_model_without_starting_timer_until_start_clicked(self) -> None:
        """大厅启动期间后台模型就绪后更新徽章但不启定时抓帧，点击开始记牌才进入悬浮条并开跑。"""
        self.window.worker._set_state("starting")
        self.assertIn("加载", self.launcher.engine_badge._label.text())
        self.window.worker._set_state("ready")
        self.assertFalse(self.window.timer.isActive())
        self.assertIn("就绪", self.launcher.engine_badge._label.text())

        self.launcher.show()
        self.launcher.btn_start_tracking.click()
        self.assertTrue(self.window._tracking_started)
        self.assertTrue(self.window.timer.isActive())
        self.assertTrue(self.window.isVisible())
        self.assertFalse(self.launcher.isVisible())
        self.assertIn("返回记牌器", self.launcher.btn_start_tracking.text())

    def test_skip_launcher_switch_syncs_footer_general_page_and_persists(self) -> None:
        """底部与常规页的「下次跳过配置大厅」开关双向同步并原子落盘。"""
        self.launcher.switch_skip_footer.setChecked(True)
        self.assertTrue(self.store.current.skip_launcher)
        self.assertTrue(self.launcher.switch_skip_general.isChecked())
        self.assertIs(read_config(str(self.config_path))["skip_launcher"], True)

        self.launcher.switch_skip_general.setChecked(False)
        self.assertFalse(self.store.current.skip_launcher)
        self.assertFalse(self.launcher.switch_skip_footer.isChecked())
        self.assertIs(read_config(str(self.config_path))["skip_launcher"], False)

    def test_placeholder_layout_shows_onboarding_and_prompts_on_start(self) -> None:
        """当前为占位布局时首页展示新手引导横幅，点击开始记牌先提示新建布局而不进入空记牌条。"""
        placeholder = {
            PLACEHOLDER_LAYOUT_NAME: {
                "mode": "manual",
                "window_title": "请在设置中选择游戏窗口",
                "layout": {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()},
            }
        }
        self.store.commit_runtime_config(
            replace(self.store.current, window_layouts=deepcopy(placeholder), current_layout=PLACEHOLDER_LAYOUT_NAME)
        )
        self.window.layout_name = PLACEHOLDER_LAYOUT_NAME
        self.launcher.refresh_from_settings()
        self.assertFalse(self.launcher.onboarding_banner.isHidden())
        with patch("ui.windows.launcher_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as ask:
            self.launcher.btn_start_tracking.click()
            ask.assert_called_once()
        self.assertFalse(self.window._tracking_started)

    def test_layout_filter_and_gear_reopen_keep_active_tracking_alive(self) -> None:
        """布局筛选正常切换卡片，从悬浮条点齿轮打开大厅后再关闭只隐藏大厅不退出记牌器。"""
        self.launcher.seg_layout_filter.button(1).click()  # 仅手动
        self.assertEqual(self.launcher.layout_cards_layout.count(), 1)
        self.launcher.seg_layout_filter.button(2).click()  # 仅自动
        self.assertEqual(self.launcher.layout_cards_layout.count(), 1)
        self.launcher.seg_layout_filter.button(0).click()  # 全部
        self.assertEqual(self.launcher.layout_cards_layout.count(), 2)

        for idx in range(5):
            self.launcher._nav_buttons[idx].click()
            self.assertEqual(self.launcher.page_stack.currentIndex(), idx)
        self.assertIn("#LauncherWindow", build_launcher_stylesheet(LIGHT_TOKENS))
        self.assertIn("#LauncherWindow", build_launcher_stylesheet(DARK_TOKENS))

        self.window.enter_tracking_mode()
        self.window.on_settings_clicked()
        self.assertTrue(self.launcher.isVisible())
        self.launcher.close()
        self.assertFalse(self.launcher.isVisible())
        self.assertFalse(self.window._closing)


    def test_sidebar_status_card_only_shows_status_badge_and_current_model(self) -> None:
        """左下角引擎状态卡片精简为模型状态徽章与当前模型名称，不含冗余标题与引导文案。"""
        from PySide6.QtWidgets import QLabel

        labels = [lbl.text() for lbl in self.launcher.sidebar_status_card.findChildren(QLabel)]
        self.assertNotIn("识别引擎状态", labels)
        self.assertFalse(any("即刻记牌" in text or "秒开" in text for text in labels))

        model_name = self.store.current.yolo_model_name or "未选择"
        self.window.worker._set_state("starting")
        self.assertEqual(self.launcher.lbl_engine_hint.text(), f"当前模型：{model_name}")
        self.window.worker._set_state("ready")
        self.assertEqual(self.launcher.lbl_engine_hint.text(), f"当前模型：{model_name}")
        self.window.worker._set_state("failed")
        self.assertEqual(self.launcher.lbl_engine_hint.text(), f"当前模型：{model_name}")
        self.assertFalse(self.launcher.btn_restart_worker.isHidden())

    def test_can_switch_layout_while_worker_is_starting_and_sync_after_ack(self) -> None:
        """模型加载未就绪期间点击切换布局应立即刷新选中卡片并排队提交，就绪回执后落盘、失败回滚。"""
        from ui.widgets.fluent_controls import LayoutPresetCard

        def _selected_cards() -> list[str]:
            selected: list[str] = []
            for idx in range(self.launcher.layout_cards_layout.count()):
                widget = self.launcher.layout_cards_layout.itemAt(idx).widget()
                if isinstance(widget, LayoutPresetCard) and widget.property("selected") == "true":
                    selected.append(widget.layout_name)
            return selected

        self.window.worker._set_state("starting")
        with patch.object(self.window.worker, "switch_layout", side_effect=[101, 102]) as switch:
            # 从手动「JJ斗地主」切换到自动「欢乐自动」
            self.launcher._on_layout_card_selected("欢乐自动")
            self.assertEqual(switch.call_count, 1)
            self.assertEqual(self.window.displayed_layout_name, "欢乐自动")
            self.assertEqual(_selected_cards(), ["欢乐自动"])
            self.assertFalse(self.launcher.seg_home_inference.isEnabled())

            # 期间触发其他纯 UI 设置刷新时，不能冲掉待确认布局选择
            self.launcher.switch_skip_footer.setChecked(True)
            self.assertEqual(_selected_cards(), ["欢乐自动"])

            # 模型仍未就绪时再切回原布局「JJ斗地主」，不得被旧的 confirmed layout_name 误拦截
            self.launcher._on_layout_card_selected("JJ斗地主")
            self.assertEqual(switch.call_count, 2)
            self.assertEqual(self.window.displayed_layout_name, "JJ斗地主")
            self.assertEqual(_selected_cards(), ["JJ斗地主"])
            self.assertTrue(self.launcher.seg_home_inference.isEnabled())

            # 较早请求 101 先回执时，因 102 仍在途，界面不得闪回「欢乐自动」
            self.window.worker.command_completed.emit(101, "switch_layout", True, "")
            self.assertEqual(_selected_cards(), ["JJ斗地主"])

            # 最终请求 102 回执成功后落盘确认
            self.window.worker.command_completed.emit(102, "switch_layout", True, "")
            self.assertEqual(self.window.layout_name, "JJ斗地主")
            self.assertEqual(read_config(str(self.config_path))["current_layout"], "JJ斗地主")

        # 若在途切换被后端拒绝，则回退到已确认布局
        with patch.object(self.window.worker, "switch_layout", return_value=103), patch(
            "ui.windows.tracker_window.QMessageBox.warning",
        ):
            self.launcher._on_layout_card_selected("欢乐自动")
            self.assertEqual(_selected_cards(), ["欢乐自动"])
            self.window.worker.command_completed.emit(103, "switch_layout", False, "backend rejected")
            self.assertEqual(_selected_cards(), ["JJ斗地主"])
            self.assertEqual(self.window.layout_name, "JJ斗地主")


    def test_layout_cards_sort_manual_before_auto_preserving_order_within_group(self) -> None:
        """布局卡片列表始终将全部手动框选排在自动布局上方，同类型内部保持原有顺序。"""
        from ui.widgets.fluent_controls import LayoutPresetCard

        sample_regions = {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()}
        mixed_layouts = {
            "自动1": {"mode": "auto", "window_title": "Game A1", "layout": {}},
            "手动1": {"mode": "manual", "window_title": "Game M1", "layout": sample_regions},
            "自动2": {"mode": "auto", "window_title": "Game A2", "layout": {}},
            "手动2": {"mode": "manual", "window_title": "Game M2", "layout": sample_regions},
        }
        self.store.commit_runtime_config(
            replace(self.store.current, window_layouts=deepcopy(mixed_layouts), current_layout="自动1")
        )
        self.window.layout_name = "自动1"
        self.launcher.refresh_layout_list()

        card_names = [
            self.launcher.layout_cards_layout.itemAt(idx).widget().layout_name
            for idx in range(self.launcher.layout_cards_layout.count())
            if isinstance(self.launcher.layout_cards_layout.itemAt(idx).widget(), LayoutPresetCard)
        ]
        self.assertEqual(card_names, ["手动1", "手动2", "自动1", "自动2"])


    def test_yolo_preview_waits_for_start_tracking_and_follows_always_on_top(self) -> None:
        """未开始记牌时开启 YOLO 实时预览不弹窗，点击开始记牌后再出现并跟随窗口置顶偏好。"""
        from PySide6.QtCore import Qt

        # 1) 开启窗口置顶 + 开启 YOLO 实时预览，开始记牌前不弹窗
        self.store.update_setting("always_on_top", True)
        self.launcher.switch_preview.setChecked(True)
        self.assertTrue(self.store.current.show_current_screenshot)
        self.assertIsNone(self.window._screenshot_preview)
        # 即使收到迟到截图帧，未开始记牌前也不弹窗
        self.window.on_screenshot_ready(b"frame", {})
        self.assertIsNone(self.window._screenshot_preview)

        # 点击开始记牌后才显示预览窗，且跟随 always_on_top=True 置顶
        self.launcher.btn_start_tracking.click()
        preview = self.window._screenshot_preview
        self.assertIsNotNone(preview)
        assert preview is not None
        self.assertTrue(preview.isVisible())
        self.assertTrue(bool(preview.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))

        # 2) 验证 always_on_top=False 时，开始记牌后出现的预览窗不置顶
        with patch.object(InferenceWorker, "start"):
            win2 = CardUI(auto_start_detect=False, config_store=self.store)
        launcher2 = LauncherWindow(win2, config_store=self.store)
        win2.attach_launcher(launcher2)
        self.addCleanup(win2.close)
        self.store.update_setting("always_on_top", False)
        launcher2.switch_preview.setChecked(True)
        self.assertIsNone(win2._screenshot_preview)
        launcher2.btn_start_tracking.click()
        preview2 = win2._screenshot_preview
        self.assertIsNotNone(preview2)
        assert preview2 is not None
        self.assertTrue(preview2.isVisible())
        self.assertFalse(bool(preview2.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))

    def test_embedded_layout_workspace_handles_manual_auto_and_dirty_guard(self) -> None:
        """新建/编辑手动与自动布局均在配置中心页内完成：自动页名称在窗口上方，且支持保存与未保存拦截。"""
        from PIL import Image

        # 仅首页显示页头「+ 新建布局」主按钮
        self.launcher.show()
        self.assertFalse(self.launcher.btn_new_layout.isHidden())
        self.launcher._nav_buttons[1].click()
        self.assertTrue(self.launcher.btn_new_layout.isHidden())
        self.launcher._nav_buttons[0].click()
        self.assertFalse(self.launcher.btn_new_layout.isHidden())

        ws = self.launcher.layout_workspace
        with patch.object(ws, "_window_titles_provider", return_value=["欢乐斗地主", "JJ斗地主"]):
            # 点击「+ 新建布局」直接切入页内工作台（不弹窗），默认手动框选
            self.launcher.btn_new_layout.click()
            self.assertTrue(self.launcher.is_editing_layout)
            self.assertEqual(ws.current_mode, "manual")
            self.assertFalse(ws.seg_editor_mode.isHidden())
            self.assertTrue(ws.mode_badge.isHidden())

            # 切换到「自动布局」并验证「布局名称」在「目标游戏窗口」上方
            ws.seg_editor_mode.button(1).click()
            self.assertEqual(ws.current_mode, "auto")
            self.app.processEvents()
            name_top = ws.edit_auto_name.mapTo(ws, ws.edit_auto_name.rect().topLeft()).y()
            win_top = ws.combo_auto_window.mapTo(ws, ws.combo_auto_window.rect().topLeft()).y()
            self.assertLess(name_top, win_top)

            # 填写并提交自动布局：返回首页并通过后端回执后落盘
            ws.edit_auto_name.setText("页内新自动布局")
            ws.edit_auto_name.setModified(True)
            ws.combo_auto_window.setCurrentText("欢乐斗地主")
            self.window.worker.state = "ready"
            with patch.object(self.window.worker, "switch_layout", return_value=201) as switch:
                ws.btn_save.click()
                self.assertFalse(self.launcher.is_editing_layout)
                switch.assert_called_once_with(
                    "页内新自动布局",
                    {"window_title": "欢乐斗地主", "layout": {}, "mode": "auto"},
                )
                self.window.worker.command_completed.emit(201, "switch_layout", True, "")
            self.assertIn("页内新自动布局", self.store.current.window_layouts)
            self.assertEqual(self.window.layout_name, "页内新自动布局")

            # 页内编辑已有手动布局：固定模式徽章、未保存拦截、截图并保存成功
            self.launcher._on_layout_card_edit("JJ斗地主")
            self.assertTrue(self.launcher.is_editing_layout)
            self.assertEqual(ws.current_mode, "manual")
            self.assertTrue(ws.seg_editor_mode.isHidden())
            self.assertFalse(ws.mode_badge.isHidden())
            ws.edit_manual_name.setText("JJ斗地主改名")
            ws.edit_manual_name.textEdited.emit("JJ斗地主改名")
            self.assertTrue(ws.is_dirty)

            # 用户拒绝放弃未保存修改时，返回与关闭窗口均被拦截
            with patch("ui.widgets.layout_workspace.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                ws.btn_back.click()
                self.assertTrue(self.launcher.is_editing_layout)
                self.assertFalse(self.launcher.confirm_close_active_editor())

            # 模拟截图后预置五区：二次确认点「否」应留在编辑页，点「是」才保存成功
            with patch(
                "ui.widgets.layout_workspace.capture_window_by_title",
                return_value=Image.new("RGB", (960, 540), "green"),
            ), patch.object(self.window.worker, "switch_layout", return_value=202):
                ws.combo_manual_window.setCurrentText("MuMu安卓设备")
                ws._capture_window()
                with patch(
                    "ui.widgets.layout_workspace.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.No,
                ) as ask_cancel:
                    ws.btn_save.click()
                    ask_cancel.assert_called_once()
                    self.assertIn("确认", ask_cancel.call_args.args[1])
                self.assertTrue(self.launcher.is_editing_layout)
                self.assertNotIn("JJ斗地主改名", self.store.current.window_layouts)

                with patch(
                    "ui.widgets.layout_workspace.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ) as ask_ok:
                    ws.btn_save.click()
                    ask_ok.assert_called_once()
                self.assertFalse(self.launcher.is_editing_layout)
                self.window.worker.command_completed.emit(202, "switch_layout", True, "")
            self.assertIn("JJ斗地主改名", self.store.current.window_layouts)
            self.assertEqual(self.window.layout_name, "JJ斗地主改名")

    def test_manual_workspace_recapture_after_switching_window_and_foolproof_save_hints(self) -> None:
        """新建手动布局切换目标窗口后可正常反复截取画面；未截图或牌区未选齐时点击保存会给出明确引导。"""
        from PIL import Image

        ws = self.launcher.layout_workspace
        with patch.object(ws, "_window_titles_provider", return_value=["窗口甲", "窗口乙"]):
            self.launcher.btn_new_layout.click()
            self.assertTrue(ws.btn_save.isEnabled())
            # 新建时不默认选中目标窗口，且「边玩边采图」高亮、「截取画面」不高亮、无冗余刷新按钮
            self.assertEqual(ws.combo_manual_window.currentIndex(), -1)
            self.assertEqual(ws.combo_manual_window.currentText(), "")
            self.assertEqual(ws.combo_auto_window.currentIndex(), -1)
            self.assertEqual(ws.combo_auto_window.currentText(), "")
            self.assertEqual(ws.btn_capture.objectName(), "SecondaryButton")
            self.assertEqual(ws.btn_floating_capture.objectName(), "GhostButton")
            self.assertFalse(hasattr(ws, "btn_refresh_manual"))
            self.assertFalse(hasattr(ws, "btn_refresh_auto"))

            # 0) 未选择目标窗口时直接点「截取画面」或「边玩边采图」均提示截图失败
            with patch("ui.widgets.layout_workspace.QMessageBox.warning") as warn:
                ws.btn_capture.click()
                ws.btn_floating_capture.click()
                self.assertEqual(warn.call_count, 2)
                self.assertIn("截图失败", warn.call_args_list[0].args[2])
                self.assertIn("截图失败", warn.call_args_list[1].args[2])

            # 点开下拉框时自动实时扫描新打开的窗口，且未选择时仍保持留空
            with patch.object(ws, "_window_titles_provider", return_value=["窗口甲", "窗口乙", "新开斗地主"]):
                ws.combo_manual_window.showPopup()
                ws.combo_manual_window.hidePopup()
            self.assertEqual(
                [ws.combo_manual_window.itemText(i) for i in range(ws.combo_manual_window.count())],
                ["窗口甲", "窗口乙", "新开斗地主"],
            )
            self.assertEqual(ws.combo_manual_window.currentIndex(), -1)

            # 1) 选中目标窗口但尚未截图时点击保存：弹出明确提示「请先截取画面」
            ws.combo_manual_window.setCurrentText("窗口甲")
            with patch("ui.widgets.layout_workspace.QMessageBox.information") as info:
                ws.btn_save.click()
                info.assert_called_once()
                self.assertIn("截取画面", info.call_args.args[2])
            self.assertTrue(self.launcher.is_editing_layout)

            # 2) 用户在下拉框选定窗口甲时自动先截一张图；再切到窗口乙点击截取画面也能正常刷新
            img_a = Image.new("RGB", (800, 450), "blue")
            img_b = Image.new("RGB", (1024, 576), "green")
            with patch(
                "ui.widgets.layout_workspace.capture_window_by_title",
                side_effect=[img_a, img_b],
            ) as capture_mock:
                ws.combo_manual_window.setCurrentIndex(0)
                ws.combo_manual_window.activated.emit(0)
                self.assertEqual(capture_mock.call_count, 1)
                self.assertEqual(ws._captured_window_title, "窗口甲")
                self.assertEqual(ws.canvas.image_size, (800, 450))

                # 切换到窗口乙但尚未重新截图时点击保存：提示重新截取
                ws.combo_manual_window.setCurrentText("窗口乙")
                with patch("ui.widgets.layout_workspace.QMessageBox.information") as info:
                    ws.btn_save.click()
                    info.assert_called_once()
                    self.assertIn("重新截取", info.call_args.args[2])

                # 点击截取画面：应正常截取窗口乙并刷新画布
                ws.btn_capture.click()
                self.assertEqual(capture_mock.call_count, 2)
                self.assertEqual(ws._captured_window_title, "窗口乙")
                self.assertEqual(ws.canvas.image_size, (1024, 576))

            # 3) 清除一个牌区后点击保存：提示缺少的具体牌区并自动定位到该牌区
            ws._on_region_selected(4)  # landlord_cards
            ws._clear_current_region()
            ws._on_region_selected(0)  # 先切到别的牌区，验证保存提示会自动跳回缺失牌区
            with patch("ui.widgets.layout_workspace.QMessageBox.information") as info:
                ws.btn_save.click()
                info.assert_called_once()
                self.assertIn("地主底牌", info.call_args.args[2])
            self.assertEqual(ws._active_region_key, "landlord_cards")
            self.assertTrue(ws._region_buttons["landlord_cards"].isChecked())
            self.assertTrue(self.launcher.is_editing_layout)

            # 4) 确认画布底部已删除快捷键文字提示，且放弃未保存修改后正常返回首页
            from PySide6.QtWidgets import QLabel
            ws_labels = [lbl.text() for lbl in ws.findChildren(QLabel)]
            self.assertFalse(any("切换参考图" in text for text in ws_labels))
            with patch("ui.widgets.layout_workspace.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                ws.btn_back.click()
            self.assertFalse(self.launcher.is_editing_layout)

    def test_floating_capture_bar_collects_fifo_references_and_returns_to_editor(self) -> None:
        """边玩边采图隐藏大厅并弹出置顶悬浮条，支持无弹窗连续采图、满上限 FIFO 覆盖及完成返回。"""
        from PIL import Image
        from PySide6.QtCore import Qt

        self.store.update_setting("layout_reference_limit", 5)
        self.launcher.show()
        ws = self.launcher.layout_workspace

        with patch.object(ws, "_window_titles_provider", return_value=["欢乐斗地主"]):
            self.launcher.btn_new_layout.click()
            ws.combo_manual_window.setCurrentText("欢乐斗地主")
            ws.btn_floating_capture.click()

            self.assertTrue(ws.is_floating_capturing)
            self.assertTrue(self.launcher.isHidden())
            bar = ws._floating_bar
            self.assertIsNotNone(bar)
            assert bar is not None
            self.assertTrue(bar.isVisible())
            self.assertTrue(bool(bar.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))

            # 模拟连续采 6 张（上限 5 张）+ 1 次窗口不可见失败，验证 FIFO 覆盖与零弹窗提示
            imgs = [Image.new("RGB", (640 + i * 10, 360), "green") for i in range(6)]
            with patch("ui.controllers.capture_hide.AppWindowCaptureHider.wait_for_desktop_to_settle"), patch(
                "ui.widgets.layout_workspace.capture_window_by_title",
                side_effect=[*imgs, None],
            ), patch("ui.widgets.layout_workspace.QMessageBox.warning") as warn:
                for _ in range(5):
                    bar.btn_snap.click()
                self.assertEqual(len(ws._reference_images), 5)
                self.assertIn("已截", bar.btn_snap.text())

                # 第 6 张触发 FIFO 覆盖最早一张（640 宽被淘汰，保留 650..690）
                bar.btn_snap.click()
                self.assertEqual(len(ws._reference_images), 5)
                self.assertEqual([im.width for im in ws._reference_images], [650, 660, 670, 680, 690])
                self.assertIn("已覆盖旧图", bar.btn_snap.text())

                # 第 7 次窗口不可见：仅在悬浮条内红字提示，不弹阻塞弹窗
                bar.btn_snap.click()
                warn.assert_not_called()
                self.assertIn("未找到窗口", bar.btn_snap.text())

            # 点击「完成返回」：悬浮条关闭，配置中心回到手动框选页且 5 张图均已载入画布
            bar.btn_done.click()
            self.assertFalse(ws.is_floating_capturing)
            self.assertTrue(self.launcher.isVisible())
            self.assertTrue(self.launcher.is_editing_layout)
            self.assertEqual(ws.lbl_reference_counter.text(), "参考图 5 / 5")
            self.assertEqual(ws.canvas.image_size, (690, 360))

            with patch("ui.widgets.layout_workspace.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                ws.btn_back.click()

    def test_floating_capture_hides_tracker_window_and_blocks_close_while_busy(self) -> None:
        """进入边玩边采图时一并隐藏悬浮记牌器，采图执行中拦截关闭，完成后原样恢复。"""
        self.window.enter_tracking_mode()
        self.window.on_settings_clicked()
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.launcher.isVisible())
        ws = self.launcher.layout_workspace

        with patch.object(ws, "_window_titles_provider", return_value=["欢乐斗地主"]):
            self.launcher.btn_new_layout.click()
            ws.combo_manual_window.setCurrentText("欢乐斗地主")
            ws.btn_floating_capture.click()

            self.assertTrue(self.window.isHidden())
            self.assertTrue(self.launcher.isHidden())
            bar = ws._floating_bar
            assert bar is not None
            self.assertTrue(bar.isVisible())

            # 采图避让执行期间拦截关闭/Esc，防止宿主抢先弹出挡住画面
            bar.set_busy(True)
            self.assertFalse(bar.close())
            self.assertTrue(ws.is_floating_capturing)
            bar.set_busy(False)

            bar.btn_done.click()
            self.assertFalse(ws.is_floating_capturing)
            self.assertTrue(self.window.isVisible())
            self.assertTrue(self.launcher.isVisible())

    def test_layout_cards_skip_rebuild_when_unrelated_setting_changes(self) -> None:
        """切换与布局无关的开关时，首页布局卡片实例被复用而不销毁重建。"""
        first_card = self.launcher.layout_cards_layout.itemAt(0).widget()
        self.launcher.switch_timing.setChecked(not self.store.current.show_timing)
        self.assertIs(self.launcher.layout_cards_layout.itemAt(0).widget(), first_card)


if __name__ == "__main__":
    unittest.main()
