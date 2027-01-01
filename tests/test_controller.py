# -*- coding: utf-8 -*-
"""验证子进程组件切换的完整参数、依赖注入配置快照与失败回退。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from config import settings
from config.app_config import AppConfig
from core.diagnostics import DiagnosticLimits, DiagnosticRecorder
from core.game_controller import GameController
from core.games.doudizhu import DoudizhuTracker
from core.layout.auto_layout import AutoLayoutAnalyzer
from core.layout.layout_analyzer import LayoutAnalyzer
from core.packing.packed_pipeline import PackedPipeline


class ControllerTests(unittest.TestCase):
    """使用纯内存 ConfigStore，不加载实际模型，直接验证组件替换边界。"""

    def setUp(self) -> None:
        """准备隔离内存配置管家与旧组件。"""
        self.store = settings.create_memory_store(AppConfig(opening_trigger="bottom_only"))
        self.controller = GameController.__new__(GameController)
        self.controller._config_store = self.store
        self.controller.game_name = "doudizhu"
        self.controller.layout_name = "old"
        self.controller.layout_config = deepcopy(next(iter(self.store.current.window_layouts.values())))
        self.controller.tracker = Mock()
        self.controller.screen_capture = Mock()
        self.controller.layout_analyzer = Mock()
        self.controller.yolo_inferencer = Mock()
        self.controller.packed_pipeline = PackedPipeline()

    def test_preview_updates_never_toggle_diagnostics(self) -> None:
        """预览开关只影响传图，诊断无论已开或已关都不被联动。"""
        recorder = Mock()
        self.controller.diagnostics = recorder
        for diagnostics in (False, True):
            self.store.apply_runtime_updates({"FULL_DIAGNOSTICS": diagnostics})
            for preview in (True, False):
                self.controller.update_settings({'SHOW_CURRENT_SCREENSHOT': preview})
                self.assertEqual(self.controller.config.full_diagnostics, diagnostics)
                self.assertEqual(self.controller.config.show_current_screenshot, preview)
        recorder.set_enabled.assert_not_called()

    def test_model_shape_is_forwarded_to_manual_packing(self) -> None:
        """控制器使用所选模型的实际像素画布，而不是硬编码 768×480。"""
        self.store.apply_runtime_updates({"PACKED_INFERENCE": True, "SHOW_CURRENT_SCREENSHOT": False})
        self.controller.tracker.state = settings.WAIT_BEGIN
        self.controller.screen_capture.capture_window.return_value = Image.new('RGB', (1200, 800))
        self.controller.tracker.get_cards_number.return_value = ({}, {}, 0.)
        self.controller.layout_config = {'window_title': 'test', 'mode': 'manual', 'layout': {
            'landlord_cards': [.35, .02, .65, .12], 'player_hand': [.05, .7, .95, .95],
            'player_played': [.3, .4, .7, .6], 'opponent_left': [.05, .2, .3, .4],
            'opponent_right': [.7, .2, .95, .4]}}
        self.controller.packed_pipeline = Mock()
        self.controller.packed_pipeline.timings = {}
        self.controller.packed_pipeline.detect.return_value = (None, 0.)
        for size in ((960, 608), (960, 960)):
            self.controller.yolo_inferencer.input_canvas_size = size
            self.controller._detect_frame()
            self.assertEqual(self.controller.packed_pipeline.detect.call_args.kwargs['canvas_size'], size)
            self.assertEqual(len(self.controller.packed_pipeline.detect.call_args.args[2]), 2)
        self.store.apply_runtime_updates({"OPENING_TRIGGER": "hand_only"})
        self.controller.tracker.state = settings.WAIT_BEGIN
        self.controller._detect_frame()
        self.assertEqual(len(self.controller.packed_pipeline.detect.call_args.args[2]), 1)
        self.controller.tracker.state = settings.STARTED_RECORD_CARD
        self.controller._detect_frame()
        self.assertEqual(len(self.controller.packed_pipeline.detect.call_args.args[2]), 4)

    def test_failed_enable_rolls_back_quota_and_settings_together(self) -> None:
        """同批修改额度后启动线程失败，不可变配置不被提交且恢复旧额度。"""
        recorder = Mock()
        recorder.limits = DiagnosticLimits()
        recorder.set_enabled.side_effect = RuntimeError('writer failed')
        self.controller.diagnostics = recorder
        self.store.apply_runtime_updates({"FULL_DIAGNOSTICS": False, "DIAGNOSTIC_DISK_GIB": 1.0})
        with self.assertRaisesRegex(RuntimeError, 'writer failed'):
            self.controller.update_settings({'FULL_DIAGNOSTICS': True, 'DIAGNOSTIC_DISK_GIB': 5.})
        self.assertEqual(self.controller.config.diagnostic_disk_gib, 1.0)
        self.assertFalse(self.controller.config.full_diagnostics)
        self.assertEqual(recorder.set_disk_limit.call_args_list[0].args, (5 * 1024**3,))
        self.assertEqual(recorder.set_disk_limit.call_args_list[-1].args, (1024**3,))

    def test_new_layout_does_not_depend_on_child_snapshot(self) -> None:
        """子进程从未见过的布局也能立即应用。"""
        layout = deepcopy(self.controller.layout_config)
        layout["window_title"] = "New Window"
        with patch("core.game_controller.ScreenCapture") as capture:
            self.controller.switch_layout("new", layout)
        self.assertEqual(self.controller.layout_name, "new")
        self.assertEqual(self.controller.layout_config, layout)
        capture.assert_called_once_with("New Window")
        layout["layout"]["player_hand"] = [0, 0, 1, 1]
        self.assertNotEqual(self.controller.layout_config, layout)

    def test_same_name_layout_uses_updated_coordinates(self) -> None:
        """同名布局编辑后使用新坐标，而不是启动时快照。"""
        layout = deepcopy(self.controller.layout_config)
        layout["layout"]["player_hand"] = [0.1, 0.6, 0.9, 0.9]
        with patch("core.game_controller.ScreenCapture"):
            self.controller.switch_layout("old", layout)
        self.assertEqual(self.controller.layout_analyzer.layout_config, layout)

    def test_layout_construction_failure_keeps_old_components(self) -> None:
        """组件构造失败后名称、坐标和 Tracker 一起保留。"""
        previous = (self.controller.layout_name, self.controller.layout_config,
                    self.controller.tracker, self.controller.screen_capture)
        with patch("core.game_controller.ScreenCapture", side_effect=RuntimeError("failed")):
            with self.assertRaises(RuntimeError):
                self.controller.switch_layout("new", self.controller.layout_config)
        self.assertEqual(previous, (self.controller.layout_name, self.controller.layout_config,
                                    self.controller.tracker, self.controller.screen_capture))

    def test_model_failure_restores_settings_and_components(self) -> None:
        """新模型加载失败不会改变旧模型配置或 Tracker。"""
        previous = (
            self.controller.config.yolo_model_name,
            self.controller.config.yolo_model_path,
            self.controller.yolo_inferencer,
            self.controller.tracker,
        )
        with patch.object(self.controller, "_create_inferencer", side_effect=RuntimeError("bad model")):
            with self.assertRaises(RuntimeError):
                self.controller.switch_model("bad")
        self.assertEqual(previous, (
            self.controller.config.yolo_model_name,
            self.controller.config.yolo_model_path,
            self.controller.yolo_inferencer,
            self.controller.tracker,
        ))

    def test_device_failure_restores_previous_device(self) -> None:
        """设备加载失败时保留旧运行配置。"""
        previous = self.controller.config.device_choice
        with patch.object(self.controller, "_create_inferencer", side_effect=RuntimeError("device")):
            with self.assertRaises(RuntimeError):
                self.controller.switch_device("cpu")
        self.assertEqual(self.controller.config.device_choice, previous)

    def test_device_switch_resets_tracker_and_auto_layout(self) -> None:
        """切换推理设备成功后须与模型切换一致重置牌局与自动布局。"""
        old_tracker = self.controller.tracker
        analyzer = AutoLayoutAnalyzer()
        analyzer.ready = True
        self.controller.layout_analyzer = analyzer
        new_inferencer = Mock()
        with patch.object(self.controller, "_create_inferencer", return_value=new_inferencer):
            self.controller.switch_device("cpu")
        self.assertIs(self.controller.yolo_inferencer, new_inferencer)
        self.assertIsNot(self.controller.tracker, old_tracker)
        self.assertFalse(analyzer.ready)

    def test_degenerate_detection_box_does_not_abort_full_frame(self) -> None:
        """模型混入退化框或微越界置信度时应跳过无效框而非抛异常中断整帧。"""
        self.store.apply_runtime_updates({"PACKED_INFERENCE": False, "SHOW_CURRENT_SCREENSHOT": False})
        self.controller.tracker = DoudizhuTracker(config=self.controller.config)
        self.controller.layout_config = {'window_title': 'test', 'mode': 'manual', 'layout': {
            'landlord_cards': [.35, .02, .65, .20], 'player_hand': [.05, .7, .95, .95],
            'player_played': [.3, .4, .7, .6], 'opponent_left': [.05, .2, .3, .4],
            'opponent_right': [.7, .2, .95, .4]}}
        self.controller.layout_analyzer = LayoutAnalyzer(self.controller.layout_config)
        self.controller.screen_capture.capture_window.return_value = Image.new('RGB', (1000, 800))
        raw = Mock()
        raw.names = {0: 'A', 1: 'K'}
        raw.boxes.xyxy.cpu.return_value.tolist.return_value = [
            [450., 50., 490., 100.],
            [500., 50., 500., 100.],
            [120., 620., 160., 700.],
        ]
        raw.boxes.cls.cpu.return_value.tolist.return_value = [0., 1., 1.]
        raw.boxes.conf.cpu.return_value.tolist.return_value = [1.0000002, 0.8, 0.9]
        self.controller.yolo_inferencer.detect.return_value = (raw, 2.0)
        remain, _, _ = self.controller.detect()
        self.assertEqual(sum(remain.values()), 54)
        self.assertEqual(self.controller.tracker._bottom_start_frames, 1)

    def test_enabling_diagnostics_between_rounds_starts_at_waiting_round_zero(self) -> None:
        """诊断关闭期间打完旧局回到等待状态后，开启新会话不能沿用旧局号。"""
        Path('tests/.tmp').mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir='tests/.tmp')
        self.addCleanup(temp.cleanup)
        recorder = DiagnosticRecorder(Path(temp.name))
        self.addCleanup(recorder.close)
        self.store.apply_runtime_updates({"FULL_DIAGNOSTICS": False})
        self.controller.tracker = DoudizhuTracker(config=self.controller.config)
        self.controller.attach_diagnostics(recorder)
        self.controller.tracker.state = settings.STARTED_RECORD_CARD
        self.controller._sync_diagnostic_round(settings.WAIT_BEGIN)
        self.assertEqual(self.controller._diagnostic_round, 0)
        self.controller._diagnostic_round = 2
        self.controller.tracker.state = settings.WAIT_BEGIN
        self.controller.update_settings({'FULL_DIAGNOSTICS': True})
        self.assertEqual(self.controller._diagnostic_round, 0)
        recorder.stop(1)

    def test_legacy_packing_update_clears_geometry_without_resetting_round(self) -> None:
        """兼容旧命令只使已有规划失效，不清除牌局或改变布局路线。"""
        previous = self.controller.tracker
        pipeline = self.controller.packed_pipeline
        pipeline._plan = Mock()
        self.controller.update_settings({"PACKED_INFERENCE": True})
        self.assertIsNot(self.controller.packed_pipeline, pipeline)
        self.assertIsNone(self.controller.packed_pipeline._plan)
        self.assertIs(self.controller.tracker, previous)
        previous.reset.assert_not_called()

    def test_switching_to_hand_only_in_wait_begin_unlocks_hand_cleared_gate(self) -> None:
        """仅底牌手牌突变换局后立即热切为仅手牌时，应复位等待空手牌门锁并允许新局直接稳定开局。"""
        from core.games.doudizhu import DoudizhuTracker

        tracker = DoudizhuTracker(config=self.store.current)
        self.controller.tracker = tracker
        tracker.begin_waiting("anomaly")
        self.assertFalse(tracker._hand_cleared_for_next_round)

        self.controller.update_settings({"OPENING_TRIGGER": "hand_only", "FRAME_LENGTH": 1})
        self.assertTrue(tracker._hand_cleared_for_next_round)

        tracker.get_cards_number({"player_hand": ["3", "4", "5"]}, 1.0, known_regions={"player_hand"})
        self.assertEqual(tracker.state, settings.STARTED_RECORD_CARD)
        self.assertEqual(tracker.remain_cards["3"], 3)


if __name__ == "__main__":
    unittest.main()
