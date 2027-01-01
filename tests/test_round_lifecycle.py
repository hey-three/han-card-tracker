"""底牌门禁、V3 非空稳定手牌、保留历史和实际 YOLO 输入预览集成测试。"""

from collections.abc import Sequence
from copy import deepcopy
from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from config import settings
from config.app_config import AppConfig
from config.packing_profile import PACKED_INPUT_SIZE, stage_regions
from core.game_controller import GameController
from core.games.doudizhu import DoudizhuTracker
from core.layout.auto_layout import CardBox
from core.layout.layout_analyzer import LayoutAnalyzer
from core.packing.square_packing import make_rect_plan
from core.types import Detection
from test_auto_layout import opening, row
from test_packed_pipeline import raw_result


class RoundLifecycleTests(unittest.TestCase):
    """使用真实控制器、分区与跟踪器，仅替换窗口和模型边界。"""

    def setUp(self) -> None:
        """通过纯内存 ConfigStore 建立一张底牌与十七张手牌开局，零全局配置补丁。"""
        layout_cfg = settings.validate_layout({"window_title": "Game", "mode": "auto", "layout": {}})
        self.store = settings.create_memory_store(
            AppConfig(
                frame_length=3,
                show_current_screenshot=False,
                debug_mode=False,
                packed_inference=True,
                reset_time=3.0,
                opening_trigger="bottom_only",
                current_layout="Auto",
                window_layouts={"Auto": layout_cfg},
            )
        )
        with patch.object(GameController, "_create_inferencer", return_value=Mock()), patch("core.game_controller.ScreenCapture"):
            self.controller = GameController("Auto", config_store=self.store)
        self.hand = opening()[:-3]
        self.bottom = row(["A"], .43, .1, .035, .035)
        self.image = Image.new("RGB", (1000, 800), (20, 60, 80))
        self.manual_plan = None
        self.now = 0.
        self.enterContext(patch("core.games.doudizhu.monotonic", side_effect=lambda: self.now))
        self.feed(self.hand, 4)

    @property
    def tracker(self) -> DoudizhuTracker:
        """返回真实斗地主跟踪器。"""
        assert isinstance(self.controller.tracker, DoudizhuTracker)
        return self.controller.tracker

    def feed(self, cards: Sequence[CardBox], count: int = 3, captured: bool = True,
             result: bool = True, step: float = 1.5,
             bottom: Sequence[CardBox] | None = None, packed_bottom: bool = True) -> None:
        """把原图坐标的模拟 YOLO 输出交给完整流水线。

        Args:
            cards: 本轮检测框，空序列代表成功识别后无牌。
            count: 连续帧数。
            captured: False 模拟截图失败。
            result: False 模拟模型没有返回结果，不等同有效空检测。
            step: 相邻截图的单调时钟间隔，无需实际等待。
        """
        cards = list(cards) + list(self.bottom if bottom is None else bottom)
        width, height = self.image.size
        detections = [Detection(c.name, (c.bbox[0]*width, c.bbox[1]*height,
                                        c.bbox[2]*width, c.bbox[3]*height)) for c in cards]
        raw = raw_result(detections)
        self.controller.yolo_inferencer.detect.return_value = (raw if result else None, 1.)
        self.controller.screen_capture.capture_window.return_value = self.image if captured else None
        for _ in range(count):
            if self.manual_plan is not None:
                recording = self.tracker.state == settings.STARTED_RECORD_CARD
                hand_only = self.controller.config.opening_trigger == "hand_only"
                names, regions, _ = stage_regions(
                    self.controller.layout_config['layout'], recording, hand_only=hand_only,
                )
                scales = self.controller.packed_pipeline.scale_weights(self.image.size, self.controller.layout_config['layout'], names)
                key = (recording, hand_only, tuple(scales))
                if key not in self.manual_plans:
                    self.manual_plans[key] = make_rect_plan(self.image.size, regions, scales, PACKED_INPUT_SIZE)
                plan = self.manual_plans[key]
                self.manual_plans[(recording, hand_only)] = plan
                projected = []
                for tile in plan.tiles:
                    a, b, c, d = tile.source
                    for card in detections:
                        if not packed_bottom and card.bbox[1] < self.image.height*.25:
                            continue
                        x1, y1, x2, y2 = card.bbox
                        crop = (max(a, x1), max(b, y1), min(c, x2), min(d, y2))
                        if crop[0] < crop[2] and crop[1] < crop[3]:
                            projected.append(Detection(card.name, tile.project(crop)))
                self.controller.yolo_inferencer.detect_packed.return_value = (raw_result(projected) if result else None, 1.)
                self.controller.yolo_inferencer.restore_result.side_effect = lambda raw, image, cards: raw_result(list(cards))
            self.now += step
            self.controller.detect()

    def use_manual_layout(self) -> None:
        """切换为真实五区手动分析，模拟模型同时支持拼图与整图复查。"""
        config = settings.validate_layout({"window_title": "Game", "mode": "manual", "layout": {
            "player_hand": [.04, .7, .96, .86], "player_played": [.04, .46, .96, .66],
            "opponent_left": [.08, .25, .48, .45], "opponent_right": [.5, .25, .94, .45],
            "landlord_cards": [.35, 0., .6, .2],
        }})
        self.controller.layout_config = config
        self.controller.layout_analyzer = LayoutAnalyzer(config)
        self.controller.reset()
        self.manual_plan = True
        self.manual_plans = {}
        for recording in (False, True):
            for hand_only in (False, True):
                _, regions, scales = stage_regions(config["layout"], recording, hand_only=hand_only)
                self.manual_plans[(recording, hand_only)] = make_rect_plan(
                    self.image.size, regions, scales, PACKED_INPUT_SIZE,
                )
        self.feed(self.hand, 4)

    def test_diagnostic_folders_follow_real_round_start_and_first_frame(self) -> None:
        """真实Tracker结束再开局后换文件夹，等待帧及开局首帧不串局。"""
        import json
        import tempfile
        from pathlib import Path
        from core.diagnostics import DiagnosticRecorder
        with tempfile.TemporaryDirectory(dir='tests/.tmp') as directory:
            recorder = DiagnosticRecorder(directory)
            self.controller.reset()
            try:
                self.store.apply_runtime_updates({"FULL_DIAGNOSTICS": True})
                self.controller.attach_diagnostics(recorder)
                self.feed(self.hand, 1, bottom=[])
                recorder._queue.join()
                for _ in range(4):
                    self.feed(self.hand, 1)
                    recorder._queue.join()
                self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
                for _ in range(4):
                    self.feed([], 1, bottom=[])
                    recorder._queue.join()
                self.assertTrue(self.tracker.awaiting_next_round)
                for _ in range(4):
                    self.feed(self.hand, 1)
                    recorder._queue.join()
                self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
                self.assertTrue(recorder.stop(3))
                session = next(Path(directory).glob('diagnostics/session_*'))
                self.assertTrue((session/'waiting').exists())
                for number in (1, 2):
                    group = session/f'game_{number:04d}'
                    self.assertTrue(group.is_dir())
                    frames = sorted(group.glob('frames/*/frame.json'))
                    data = json.loads(frames[0].read_text(encoding='utf-8'))
                    self.assertEqual(data['before']['state'], settings.WAIT_BEGIN)
                    self.assertNotEqual(data['after']['state'], settings.WAIT_BEGIN)
                    self.assertEqual(data['round_id'], number)
            finally:
                recorder.close()

    def test_complete_diagnostics_records_real_controller_state_and_request(self) -> None:
        """真实流水线输出可序列化的前后状态、模型调用和请求标识。"""
        import json
        import tempfile
        from pathlib import Path
        from core.diagnostics import DiagnosticRecorder
        directory = tempfile.TemporaryDirectory(dir='tests/.tmp')
        self.addCleanup(directory.cleanup)
        recorder = DiagnosticRecorder(directory.name)
        self.addCleanup(recorder.close)
        from dataclasses import replace
        self.store.commit_runtime_config(replace(self.store.current, full_diagnostics=True, yolo_model_path='missing-model.pt'))
        self.controller.reset()
        self.controller.attach_diagnostics(recorder)
        self.controller.request_context = (42, 4)
        self.feed(self.hand, count=4)
        self.assertTrue(recorder.stop(3))
        self.assertEqual(recorder.status()['saved_frames'], 4)
        frames = sorted(Path(directory.name).glob('diagnostics/session_*/**/frames/*/frame.json'))
        data = [json.loads(p.read_text(encoding='utf-8')) for p in frames]
        data.sort(key=lambda item: item['frame_id'])
        self.assertEqual(data[0]['context']['request_id'], 42)
        self.assertEqual(data[0]['context']['generation'], 4)
        self.assertTrue(all(p['before'] and p['after'] and p['calls'] and p['region_boxes'] for p in data))
        self.assertTrue(any(r['code']=='initial_hand_deducted' for p in data for r in p['reasons']))
        self.assertEqual(data[-1]['after']['remain_cards'], self.controller.tracker.remain_cards)

    def test_diagnostics_preserves_raw_conflicts_and_records_filtered_result(self) -> None:
        """原始调用保留异类重叠框，业务与最终证据只使用统一过滤后的结果。"""
        import json
        import tempfile
        from pathlib import Path
        from core.diagnostics import DiagnosticRecorder
        with tempfile.TemporaryDirectory(dir='tests/.tmp') as directory:
            recorder = DiagnosticRecorder(directory)
            try:
                from dataclasses import replace
                self.store.commit_runtime_config(replace(self.store.current, full_diagnostics=True, yolo_model_path='missing-model.pt'))
                self.controller.reset()
                self.controller.attach_diagnostics(recorder)
                self.controller.yolo_inferencer.restore_result.side_effect = lambda raw, image, cards: raw_result(list(cards))
                bad_name = 'K' if self.hand[0].name != 'K' else 'Q'
                self.feed([*self.hand, CardBox(bad_name, self.hand[0].bbox)], count=4)
                self.assertTrue(recorder.stop(3))
                frames = list(Path(directory).glob('diagnostics/session_*/**/frames/*/frame.json'))
                self.assertEqual(len(frames), 4)
                for path in frames:
                    frame = json.loads(path.read_text(encoding='utf-8'))
                    self.assertEqual(len(frame['calls'][0]['boxes']), len(frame['final_boxes'])+1)
                    self.assertEqual(frame['visual_filter']['code'], 'duplicate_detections_resolved')
                    self.assertEqual(frame['visual_filter']['removed'][0]['name'], bad_name)
                self.assertEqual(len(self.tracker._initial_hand), len(self.hand))
            finally:
                recorder.close()

    def test_two_bottom_frames_start_before_hand_confirmation(self) -> None:
        """底牌按 FRAME_LENGTH 连续确认开局，空手牌不首扣，手牌稳定满 FRAME_LENGTH 帧才首扣。"""
        for manual in (False, True):
            with self.subTest(manual=manual):
                if manual:
                    self.use_manual_layout()
                self.controller.reset()
                self.feed([], 2)
                self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
                self.feed([], 1)
                self.assertEqual(self.tracker.state, settings.HAS_STARTED)
                self.feed([], 3)
                self.assertEqual(self.tracker.state, settings.HAS_STARTED)
                self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
                self.feed(self.hand[:1], 2)
                self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
                self.feed(self.hand[:1], 1)
                self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
                self.assertEqual(sum(self.tracker.remain_cards.values()), 53)

    def test_any_nonempty_stable_hand_count_is_accepted_once(self) -> None:
        """五、十六、十七、二十张均可首次扣牌，之后少于四张的新增或出牌减少不重扣或补扣。"""
        for manual in (False, True):
            if manual:
                self.use_manual_layout()
            for count in (5, 16, 17, 20):
                with self.subTest(manual=manual, count=count):
                    self.controller.reset()
                    pool = row(["three"]*4+["four"]*4+["five"]*4+["six"]*4+["seven"]*4, .1, .76)
                    cards = pool[:count]
                    self.feed(cards, 4)
                    self.assertEqual(sum(self.tracker.remain_cards.values()), 54-count)
                    # 新增不超过 3 张或手牌减少均不触发补扣或换局重开
                    minor_change = pool[:min(20, count + 3)] if count < 20 else pool[:17]
                    self.feed(minor_change, 6)
                    self.assertEqual(sum(self.tracker.remain_cards.values()), 54-count)

    def test_hand_only_pipeline_starts_without_bottom_and_expands_superset_hand(self) -> None:
        """仅手牌模式下自动与手动布局均无需底牌直接开局扣牌，手牌超集扩充补扣差集且自动布局同步扩展横向参照。"""
        self.controller.update_settings({"OPENING_TRIGGER": "hand_only"})
        for manual in (False, True):
            with self.subTest(manual=manual):
                if manual:
                    self.use_manual_layout()
                self.controller.reset()
                partial = row(["three", "four", "five"], .42, .76)
                self.feed(partial, 3, bottom=[])
                self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
                self.assertEqual(sum(self.tracker.remain_cards.values()), 51)
                expanded = row(["three", "four", "five", "six", "seven", "eight", "nine", "ten"], .10, .76, .095, .04)
                self.feed(expanded, 3, bottom=[])
                self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 8)
                # 验证窄手牌扩展为宽手牌后，左右对手出牌在自动与手动布局下均能准确归属扣牌
                self.feed(expanded + row(["A", "K", "Q", "J", "ten"], .14, .37), 3, bottom=[])
                self.assertEqual(self.tracker.show_cards["left"], [["A", "K", "Q", "J", "10"]])
                self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 8 - 5)

    def test_bottom_count_or_class_changes_do_not_require_three_identical_cards(self) -> None:
        """底牌的一、二、三张及类别变化都只按存在性判断。"""
        for manual in (False, True):
            if manual:
                self.use_manual_layout()
            self.controller.reset()
            for names in (["A"], ["K", "Q"], ["J", "ten", "nine"], ["A"]):
                self.feed(self.hand, 1, bottom=row(names, .43, .1, .035, .035))
            self.assertEqual(sum(self.tracker.remain_cards.values()), 37)

    def test_bottom_absence_with_cards_in_hand_keeps_recording(self) -> None:
        """底牌消失但本家仍有手牌时不结束，仍继续记录出牌。"""
        for manual in (False, True):
            if manual:
                self.use_manual_layout()
            self.feed([], 1, bottom=[])
            self.feed(self.hand + row(["K"], .22, .37), 3, bottom=[], step=1.5)
            self.assertFalse(self.tracker.awaiting_next_round)
            self.assertEqual(self.tracker.show_cards["left"], [["K"]])
            self.assertEqual(self.tracker.remain_cards["K"], 3)

    def test_both_bottom_and_hand_empty_end_and_reset_immediately(self) -> None:
        """记牌阶段手牌清空达到帧数和时长门槛后立即结束并重置记牌器，不保留上一局旧记录。"""
        for manual in (False, True):
            if manual:
                self.use_manual_layout()
            self.feed(self.hand + row(["K"], .22, .37))
            self.assertEqual(self.tracker.show_cards["left"], [["K"]])
            self.feed([], 2, bottom=[], step=1.5)
            self.assertFalse(self.tracker.awaiting_next_round)
            self.feed([], 1, bottom=[], step=1.5)
            self.assertTrue(self.tracker.awaiting_next_round)
            # 结束立即重置余牌和历史
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
            self.assertTrue(all(not cards for cards in self.tracker.show_cards.values()))
            self.feed([], 1, bottom=[])
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
            self.feed([], 2)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.feed([], 1)
            self.assertEqual(self.tracker.state, settings.HAS_STARTED)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
            self.assertTrue(all(not cards for cards in self.tracker.show_cards.values()))

    def test_short_missing_bottom_does_not_end_while_hand_remains(self) -> None:
        """底牌消失但手牌仍在时继续记牌，恢复后不重复扣牌。"""
        old = deepcopy(self.tracker.remain_cards)
        self.feed(self.hand + row(["K"], .22, .37), 3, bottom=[])
        self.assertEqual(self.tracker.show_cards["left"], [["K"]])
        self.assertEqual(self.tracker.remain_cards["K"], old["K"]-1)
        self.assertFalse(self.tracker.awaiting_next_round)
        remaining = dict(self.tracker.remain_cards)
        self.feed(self.hand + row(["K"], .22, .37), 3)
        self.assertEqual(self.tracker.remain_cards, remaining)

    def test_unknown_frames_and_pause_interrupt_end_timer(self) -> None:
        """失败帧和暂停不当双区域空帧，也不能累计到结束时长。"""
        for kwargs in ({"captured": False}, {"result": False}):
            self.feed([], 2, bottom=[])
            self.feed([], 10, bottom=[], **kwargs)
            self.feed([], 2, bottom=[])
            self.assertFalse(self.tracker.awaiting_next_round)
            self.controller.touch_time()
            self.now += 100
            self.feed([], 1, bottom=[])
            self.assertFalse(self.tracker.awaiting_next_round)
            self.feed(self.hand, 1)

    def test_bottom_end_requires_duration_and_configured_frame_count(self) -> None:
        """双区域高速空序列仍需持续时长，配置六帧不能只用三帧结束。"""
        self.feed([], 20, bottom=[], step=.1)
        self.assertFalse(self.tracker.awaiting_next_round)
        self.feed([], 1, bottom=[], step=1.2)
        self.assertTrue(self.tracker.awaiting_next_round)
        self.feed(self.hand)
        self.controller.update_settings({"FRAME_LENGTH": 6})
        self.feed([], 5, bottom=[])
        self.assertFalse(self.tracker.awaiting_next_round)
        self.feed([], 1, bottom=[])
        self.assertTrue(self.tracker.awaiting_next_round)

    def test_end_applies_even_before_hand_has_been_confirmed(self) -> None:
        """已经看到底牌开局且底牌、手牌均空时仍能进入等待。"""
        self.controller.reset()
        self.feed([], 3)
        self.assertEqual(self.tracker.state, settings.HAS_STARTED)
        self.feed([], 3, bottom=[])
        self.assertTrue(self.tracker.awaiting_next_round)

    def test_manual_missing_packed_bottom_stays_packed_without_recheck(self) -> None:
        """拼图底牌区无牌但手牌仍有牌时保持纯拼图不复查原图，且不会误结束。"""
        self.use_manual_layout()
        self.feed(self.hand + row(["K"], .22, .37), 4, packed_bottom=False)
        self.assertFalse(self.tracker.awaiting_next_round)
        self.assertEqual(self.controller.packed_pipeline.timings["model_calls"], 1.)
        self.assertIn("拼图", self.controller.packed_pipeline.route)
        self.feed(self.hand, 2, bottom=[])
        self.assertEqual(self.tracker._empty_frames, 0)
        self.assertFalse(self.tracker.awaiting_next_round)

    def test_explicit_reset_clears_immediately(self) -> None:
        """显式重置与自动等待不同，立即清除旧历史。"""
        self.feed(self.hand + row(["K"], .22, .37))
        self.controller.reset()
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
        self.assertTrue(all(not cards for cards in self.tracker.show_cards.values()))

    def test_preview_shows_last_actual_input_for_full_and_packed(self) -> None:
        """JPEG保持原始输入，标注元数据随原图/拼图切换，拼图漏底牌也不回退原图。"""
        self.controller.update_settings({"SHOW_CURRENT_SCREENSHOT": True})
        self.feed(self.hand, 1)
        self.assertEqual(Image.open(BytesIO(self.controller.last_screenshot_jpeg)).size, self.image.size)
        self.assertIn('player_hand', self.controller.last_screenshot_regions)
        self.assertIn('landlord_cards', self.controller.last_screenshot_regions)
        self.use_manual_layout()
        self.assertEqual(Image.open(BytesIO(self.controller.last_screenshot_jpeg)).size, PACKED_INPUT_SIZE)
        self.assertTrue(self.controller.last_screenshot_regions)
        self.assertTrue(all(key.startswith('packed:') for key in self.controller.last_screenshot_regions))
        # 进入记牌后 4 区拼图不含 landlord_cards，回到开局等待阶段 2 区才包含 landlord_cards
        self.assertFalse(any('landlord_cards' in key for key in self.controller.last_screenshot_regions))
        self.controller.reset()
        self.feed([], 1)
        self.assertTrue(any('landlord_cards' in key for key in self.controller.last_screenshot_regions))
        self.feed(self.hand, 3)
        self.feed(self.hand, 1, packed_bottom=False)
        self.assertEqual(Image.open(BytesIO(self.controller.last_screenshot_jpeg)).size, PACKED_INPUT_SIZE)
        self.assertEqual(self.controller.packed_pipeline.timings["model_calls"], 1.)
        self.assertTrue(all(key.startswith('packed:') for key in self.controller.last_screenshot_regions))
        self.controller.update_settings({"SHOW_CURRENT_SCREENSHOT": False})
        self.feed(self.hand, 1)
        self.assertIsNone(self.controller.last_screenshot_jpeg)
        self.assertEqual(self.controller.last_screenshot_regions, {})

    def test_manual_original_preview_uses_all_five_saved_regions(self) -> None:
        """手动原图显示保存的五框，不仅显示当前参与业务的两区或四区。"""
        self.use_manual_layout()
        self.controller.update_settings({"SHOW_CURRENT_SCREENSHOT": True, "PACKED_INFERENCE": False})
        self.feed(self.hand, 1)
        self.assertEqual(self.controller.last_screenshot_regions,
                         {key: tuple(bounds) for key, bounds in self.controller.layout_config['layout'].items()})
        self.assertIsNone(self.controller.packed_pipeline.last_input_plan)

    def test_invalid_capture_does_not_publish_previous_input_as_new_preview(self) -> None:
        """截图失败时不能重发上一帧的输入图。"""
        self.controller.update_settings({"SHOW_CURRENT_SCREENSHOT": True})
        self.feed(self.hand, 1)
        self.assertIsNotNone(self.controller.last_screenshot_jpeg)
        self.feed([], 1, captured=False)
        self.assertIsNone(self.controller.last_screenshot_jpeg)

    def test_auto_remains_full_regardless_of_legacy_preference(self) -> None:
        """本次业务变更不改变自动布局始终整图的路线。"""
        self.controller.update_settings({"PACKED_INFERENCE": True})
        self.feed(self.hand, 4)
        self.controller.yolo_inferencer.detect_packed.assert_not_called()

    def test_before_bottom_appears_only_opening_tiles_are_inferred(self) -> None:
        """仅底牌模式无底牌时保持二区等待；仅手牌模式开局前单手牌1区确认后立即切四区记牌，均不回退整图。"""
        self.use_manual_layout()
        self.controller.update_settings({"SHOW_CURRENT_SCREENSHOT": True, "OPENING_TRIGGER": "bottom_only"})
        self.controller.reset()
        self.controller.yolo_inferencer.reset_mock()
        self.feed(self.hand, 5, bottom=[])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.controller.yolo_inferencer.detect.assert_not_called()
        self.assertEqual(self.controller.last_performance['region_count'], 2.)
        self.controller.update_settings({"OPENING_TRIGGER": "hand_only"})
        self.controller.reset()
        self.controller.yolo_inferencer.reset_mock()
        self.feed(self.hand, 2, bottom=[])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.assertEqual(self.controller.last_performance['region_count'], 1.)
        self.feed(self.hand, 1, bottom=[])
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.feed(self.hand, 1, bottom=[])
        self.controller.yolo_inferencer.detect.assert_not_called()
        self.assertEqual(self.controller.yolo_inferencer.detect_packed.call_count, 4)
        self.assertEqual(self.controller.last_performance['region_count'], 4.)
        self.assertEqual(Image.open(BytesIO(self.controller.last_screenshot_jpeg)).size, PACKED_INPUT_SIZE)

    def test_empty_and_unknown_opening_results_never_infer_full_frame(self) -> None:
        """两区全空可继续等待，结果未知也不能以整图推理代替开局输入。"""
        self.use_manual_layout()
        self.controller.reset()
        self.controller.yolo_inferencer.reset_mock()
        self.feed([], 4, bottom=[])
        self.feed([], 1, bottom=[], result=False)
        self.controller.yolo_inferencer.detect.assert_not_called()
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)

    def test_manual_original_mode_and_hot_switch_preserve_accounting(self) -> None:
        """改为原图后只调用原图模型，不重置牌局或再次扣手牌。"""
        self.use_manual_layout()
        before = deepcopy(self.tracker.remain_cards)
        self.controller.update_settings({'PACKED_INFERENCE': False})
        self.controller.yolo_inferencer.reset_mock()
        self.feed(self.hand, 2)
        self.controller.yolo_inferencer.detect_packed.assert_not_called()
        self.assertEqual(self.controller.yolo_inferencer.detect.call_count, 2)
        self.assertEqual(self.tracker.remain_cards, before)
        self.assertEqual(self.controller.packed_pipeline.route, '手动布局原图')

    def test_manual_switches_two_to_four_regions_after_initial_deduction(self) -> None:
        """有底牌开局但手牌未稳定仍用二区；扣牌后切四区（不再拼底牌）继续检测手牌和三家出牌。"""
        self.use_manual_layout()
        self.controller.reset()
        self.feed([], 2)
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.feed([], 1)
        self.assertEqual(self.tracker.state, settings.HAS_STARTED)
        self.assertIn("2 区", self.controller.packed_pipeline.route)
        self.feed(self.hand, 3)
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.feed(self.hand, 1)
        self.assertIn("4 区", self.controller.packed_pipeline.route)
        plan = self.controller.packed_pipeline._plan
        self.assertTrue(any(t.source[3] >= self.image.height*.7 for t in plan.tiles))
        self.assertEqual(self.tracker.frame_caches["player_hand"][-1], [settings.YOLO_TO_CARD_MAPPING[c.name]
                                                                      for c in self.hand])
        self.feed([], 3, bottom=[])
        self.assertTrue(self.tracker.awaiting_next_round)
        self.feed(self.hand, 1, bottom=[])
        self.assertEqual(self.controller.packed_pipeline.timings["tile_count"],
                         float(len(self.manual_plans[(False, False)].tiles)))


if __name__ == "__main__":
    unittest.main()
