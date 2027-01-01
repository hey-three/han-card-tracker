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


if __name__ == "__main__":
    unittest.main()
