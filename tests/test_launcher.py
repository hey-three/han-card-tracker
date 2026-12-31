# -*- coding: utf-8 -*-
"""现代化配置大厅、跳过大厅偏好与后台模型预加载流转回归测试。"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from config import settings
from config.store import read_config
from core.inference_process import InferenceWorker
from ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS, build_launcher_stylesheet
from ui.windows.launcher_window import LauncherWindow
from ui.windows.tracker_window import CardUI
from utils.layout_editor.coord import DEFAULT_MANUAL_LAYOUT_TEMPLATE


class LauncherTests(unittest.TestCase):
    """验证配置大厅 UI 交互、跳过启动逻辑、卡片筛选及与悬浮记牌器的状态流转。"""

    @classmethod
    def setUpClass(cls) -> None:
        """共用单个无头 QApplication 实例。"""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """隔离配置目录并创建不自动启动真实推理子进程的 CardUI + LauncherWindow。"""
        directory = Path(__file__).parent / ".tmp" / uuid4().hex
        directory.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, directory)
        self.config_path = directory / "config.yaml"
        self.config_path.write_text("custom_key: kept\n", encoding="utf-8")

        self.addCleanup(settings.apply_runtime_settings, settings.runtime_snapshot())
        self.addCleanup(setattr, settings, "CURRENT_LAYOUT", settings.CURRENT_LAYOUT)
        self.addCleanup(setattr, settings, "WINDOW_LAYOUTS", deepcopy(settings.WINDOW_LAYOUTS))
        self.addCleanup(setattr, settings, "SKIP_LAUNCHER", settings.SKIP_LAUNCHER)
        self.addCleanup(setattr, settings, "config", deepcopy(settings.config))
        self.enterContext(patch.object(settings, "CONFIG_PATH", str(self.config_path)))

        sample_regions = {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()}
        layouts = {
            "JJ斗地主": {"mode": "manual", "window_title": "MuMu安卓设备", "layout": sample_regions},
            "欢乐自动": {"mode": "auto", "window_title": "欢乐斗地主", "layout": {}},
        }
        self.enterContext(patch.object(settings, "WINDOW_LAYOUTS", deepcopy(layouts)))
        self.enterContext(patch.object(settings, "CURRENT_LAYOUT", "JJ斗地主"))
        self.enterContext(patch.object(settings, "SKIP_LAUNCHER", False))

        with patch.object(InferenceWorker, "start"):
            self.window = CardUI(auto_start_detect=False)
        self.launcher = LauncherWindow(self.window)
        self.window.attach_launcher(self.launcher)
        self.addCleanup(self._dispose)

    def _dispose(self) -> None:
        """回收窗口与延迟事件，避免污染后续用例。"""
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_should_skip_launcher_requires_both_flag_and_usable_layout(self) -> None:
        """仅当开启跳过偏好且存在有效非占位布局时才跳过配置大厅。"""
        self.assertTrue(settings.has_usable_layout())
        self.assertFalse(settings.should_skip_launcher())

        settings.SKIP_LAUNCHER = True
        self.assertTrue(settings.should_skip_launcher())

        # 仅有占位布局时，即使开启跳过也必须进入大厅引导
        placeholder = {
            settings.PLACEHOLDER_LAYOUT_NAME: {
                "mode": "manual",
                "window_title": "请在设置中选择游戏窗口",
                "layout": {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()},
            }
        }
        with patch.object(settings, "WINDOW_LAYOUTS", placeholder), \
                patch.object(settings, "CURRENT_LAYOUT", settings.PLACEHOLDER_LAYOUT_NAME):
            self.assertFalse(settings.has_usable_layout())
            self.assertFalse(settings.should_skip_launcher())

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
        self.assertTrue(settings.SKIP_LAUNCHER)
        self.assertTrue(self.launcher.switch_skip_general.isChecked())
        self.assertIs(read_config(str(self.config_path))["skip_launcher"], True)

        self.launcher.switch_skip_general.setChecked(False)
        self.assertFalse(settings.SKIP_LAUNCHER)
        self.assertFalse(self.launcher.switch_skip_footer.isChecked())
        self.assertIs(read_config(str(self.config_path))["skip_launcher"], False)

    def test_placeholder_layout_shows_onboarding_and_prompts_on_start(self) -> None:
        """当前为占位布局时首页展示新手引导横幅，点击开始记牌先提示新建布局而不进入空记牌条。"""
        placeholder = {
            settings.PLACEHOLDER_LAYOUT_NAME: {
                "mode": "manual",
                "window_title": "请在设置中选择游戏窗口",
                "layout": {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()},
            }
        }
        with patch.object(settings, "WINDOW_LAYOUTS", placeholder), \
                patch.object(settings, "CURRENT_LAYOUT", settings.PLACEHOLDER_LAYOUT_NAME):
            self.window.layout_name = settings.PLACEHOLDER_LAYOUT_NAME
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

        # 切换到全部 5 个导航页均能正常渲染，且明暗样式表可无误生成
        for idx in range(5):
            self.launcher._nav_buttons[idx].click()
            self.assertEqual(self.launcher.page_stack.currentIndex(), idx)
        self.assertIn("#LauncherWindow", build_launcher_stylesheet(LIGHT_TOKENS))
        self.assertIn("#LauncherWindow", build_launcher_stylesheet(DARK_TOKENS))

        # 进入记牌后再点齿轮唤起大厅，点关闭大厅仅隐藏不退出程序
        self.window.enter_tracking_mode()
        self.window.on_settings_clicked()
        self.assertTrue(self.launcher.isVisible())
        self.launcher.close()
        self.assertFalse(self.launcher.isVisible())
        self.assertFalse(self.window._closing)


if __name__ == "__main__":
    unittest.main()
