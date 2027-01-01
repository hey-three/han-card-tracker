"""仅底牌（bottom_only）与仅手牌（hand_only）开局门禁及手牌真子集超集增量补扣回归测试。"""

import unittest
from unittest.mock import patch

from config import settings
from config.app_config import AppConfig
from config.options import RESET_TIME_OPTIONS
from core.games.doudizhu import DoudizhuTracker
from core.games.doudizhu_rules import (
    compute_hand_superset_diff,
    count_new_cards,
    is_hand_round_anomaly,
)


def make_cards(counts: dict[str, int]) -> list[str]:
    """按给定牌点与张数构造业务牌列表。

    Args:
        counts: 牌点到张数的映射。

    Returns:
        展开的牌点列表。
    """
    result: list[str] = []
    for card, count in counts.items():
        result.extend([card] * count)
    return result


HAND_17 = make_cards({"3": 4, "4": 4, "5": 4, "6": 4, "7": 1})
HAND_20 = make_cards({"3": 4, "4": 4, "5": 4, "6": 4, "7": 3, "大": 1})


class BottomStartGateTests(unittest.TestCase):
    """验证仅底牌与仅手牌两种触发机制及手牌真子集增量补扣契约。"""

    def setUp(self) -> None:
        """通过依赖注入构造隔离的斗地主跟踪器，不依赖全局状态。"""
        self.tracker = DoudizhuTracker(
            config=AppConfig(frame_length=3, debug_mode=False, opening_trigger="bottom_only", reset_time=3.0)
        )

    def feed(
        self, bottom: list[str] | None, hand: list[str] | None, *,
        self_play: list[str] | None = None,
        left_play: list[str] | None = None,
        right_play: list[str] | None = None,
    ) -> None:
        """提交一张截图的识别结果，None 表示对应区域未知。

        Args:
            bottom: 当前底牌，None 为未知、空列表为已知为空。
            hand: 当前本家手牌，None 为未知、空列表为已知为空。
            self_play: 本家出牌区牌点；None 表示已知为空。
            left_play: 上家出牌区牌点；None 表示已知为空。
            right_play: 下家出牌区牌点；None 表示已知为空。
        """
        frame: dict[str, list[str]] = {
            "player_played": list(self_play or []),
            "opponent_left": list(left_play or []),
            "opponent_right": list(right_play or []),
        }
        if hand is not None:
            frame["player_hand"] = list(hand)
        if bottom is not None:
            frame["landlord_cards"] = list(bottom)
        self.tracker.get_cards_number(frame, 1.0)

    def test_bottom_gate_follows_configured_frame_length(self) -> None:
        """仅底牌开局门槛统一跟随设置的 FRAME_LENGTH（1、3、5 帧）。"""
        for required in (1, 3, 5):
            with self.subTest(required=required):
                self.tracker = DoudizhuTracker(
                    config=AppConfig(frame_length=required, debug_mode=False, opening_trigger="bottom_only")
                )
                for index in range(required - 1):
                    self.feed(["3"], ["A", "K"])
                    self.assertEqual(self.tracker.state, settings.WAIT_BEGIN, index)
                self.feed(["9", "10"], ["K", "A"])
                self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
                self.assertEqual(self.tracker.remain_cards["A"], 3)
                self.assertEqual(self.tracker.remain_cards["K"], 3)

    def test_empty_unknown_and_pause_break_bottom_opening_sequence(self) -> None:
        """仅底牌模式下，空底牌、未知帧或暂停中断后底牌计数归零，须重新连续满 FRAME_LENGTH 帧。"""
        for missing in ([], None):
            with self.subTest(missing=missing):
                self.tracker.reset()
                self.feed(["A"], ["K"])
                self.feed(["2"], ["K"])
                self.feed(missing, ["K"])
                self.assertEqual(self.tracker._bottom_start_frames, 0)
                self.feed(["Q"], [])
                self.feed(["J"], [])
                self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
                self.tracker.interrupt_observation()
                self.feed(["3"], [])
                self.feed(["4"], [])
                self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
                self.feed(["5"], [])
                self.assertEqual(self.tracker.state, settings.HAS_STARTED)

    def test_round_end_resets_immediately_and_next_round_starts_after_frame_length(self) -> None:
        """局间结束立即重置记牌器余牌与出牌历史，新局满 FRAME_LENGTH 帧确认开局再扣新牌。"""
        for _ in range(3):
            self.feed(["3"], ["A"])
        self.assertEqual(self.tracker.remain_cards["A"], 3)
        self.feed(["3"], ["A"], left_play=["2"])
        self.feed(["3"], ["A"], left_play=["2"])
        self.feed(["3"], ["A"], left_play=["2"])
        self.assertEqual(self.tracker.show_cards["left"], [["2"]])
        self.tracker._empty_frames = 3
        self.tracker.begin_waiting("test")
        # 结束即刻重置余牌与历史，不再保留上一局显示
        self.assertEqual(self.tracker.remain_cards["A"], 4)
        self.assertEqual(self.tracker.remain_cards["2"], 4)
        self.assertEqual(self.tracker.show_cards["left"], [])
        self.assertTrue(self.tracker.awaiting_next_round)
        for _ in range(2):
            self.feed(["K"], ["Q"])
            self.assertEqual(self.tracker.remain_cards["Q"], 4)
            self.assertTrue(self.tracker.awaiting_next_round)
        self.feed(["J"], ["Q"])
        self.assertEqual(self.tracker.remain_cards["A"], 4)
        self.assertEqual(self.tracker.remain_cards["Q"], 3)
        self.assertFalse(self.tracker.awaiting_next_round)

    def test_bottom_only_accumulates_hand_during_opening_for_same_frame_or_next_frame_deduction(self) -> None:
        """仅底牌模式下底牌计数期间同步记录手牌滑窗：三帧手牌一致则第3帧同步扣牌，第2~4帧一致则第4帧扣牌。"""
        # 场景一：第 1~3 帧底牌都在且手牌连续一致，第 3 帧底牌确认开局的同时直接首扣手牌
        cfg = AppConfig(frame_length=3, debug_mode=False, opening_trigger="bottom_only")
        self.tracker = DoudizhuTracker(config=cfg)
        self.feed(["3"], ["A", "K", "Q"])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.feed(["4"], ["A", "K", "Q"])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.feed(["5"], ["A", "K", "Q"])
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.assertEqual(self.tracker.remain_cards["A"], 3)
        self.assertEqual(self.tracker.remain_cards["K"], 3)
        self.assertEqual(self.tracker.remain_cards["Q"], 3)

        # 场景二：第 1 帧手牌不稳，第 2、3 帧手牌稳定且底牌在第 3 帧完成开局 -> 第 3 帧进 HAS_STARTED，第 4 帧滑窗凑满 3 帧立刻首扣
        self.tracker = DoudizhuTracker(config=cfg)
        self.feed(["3"], ["3", "4"])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.feed(["4"], ["A", "K", "Q"])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.feed(["5"], ["A", "K", "Q"])
        self.assertEqual(self.tracker.state, settings.HAS_STARTED)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
        self.feed(["5"], ["A", "K", "Q"])
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.assertEqual(self.tracker.remain_cards["A"], 3)
        self.assertEqual(self.tracker.remain_cards["K"], 3)
        self.assertEqual(self.tracker.remain_cards["Q"], 3)

    def test_bottom_only_mode_never_starts_without_bottom_cards(self) -> None:
        """默认仅底牌模式下，无底牌时即使手牌满 17/20 张或配对手出牌也不开局。"""
        self.tracker = DoudizhuTracker(
            config=AppConfig(frame_length=3, debug_mode=False, opening_trigger="bottom_only")
        )
        for _ in range(4):
            self.feed([], HAND_20)
        for _ in range(4):
            self.feed([], HAND_17, left_play=["A", "A"])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
        for _ in range(3):
            self.feed(["3"], HAND_20)
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 34)

    def test_hand_only_starts_immediately_on_any_valid_hand_without_17_or_20_limit(self) -> None:
        """仅手牌模式下无需底牌、亦无需17/20张门槛，任意合法非空手牌稳定即直接开局扣牌。"""
        self.tracker = DoudizhuTracker(
            config=AppConfig(frame_length=3, debug_mode=False, opening_trigger="hand_only")
        )
        # 即使底牌区持续有杂讯而手牌为空，也绝不提前开局
        for _ in range(5):
            self.feed(["A", "K", "Q"], [])
        self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54)

        # 仅有 3 张手牌 ['3', '4', '5'] 且底牌缺失/为空，满 FRAME_LENGTH 帧即直接开局并扣除
        for _ in range(2):
            self.feed(None, ["3", "4", "5"])
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
        self.feed(None, ["3", "4", "5"])
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 51)
        for rank in ("3", "4", "5"):
            self.assertEqual(self.tracker.remain_cards[rank], 3)

    def test_hand_only_proper_subset_to_superset_deducts_only_difference(self) -> None:
        """仅手牌模式下 345 → 345678910 → 17张 → 20张逐步超集补全时，不重复扣旧牌、仅扣新增差集。"""
        self.tracker = DoudizhuTracker(
            config=AppConfig(frame_length=1, debug_mode=False, opening_trigger="hand_only")
        )
        # 第一阶段：仅识别到 ['3', '4', '5']，直接扣掉这 3 张
        self.feed([], ["3", "4", "5"])
        self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 51)
        for rank in ("3", "4", "5"):
            self.assertEqual(self.tracker.remain_cards[rank], 3)

        # 第二阶段：识别到 ['3', '4', '5', '6', '7', '8', '9', '10']（原 345 为真子集），只扣 6~10
        expanded = ["3", "4", "5", "6", "7", "8", "9", "10"]
        self.feed([], expanded)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 8)
        for rank in expanded:
            self.assertEqual(self.tracker.remain_cards[rank], 3)
        self.assertEqual(self.tracker._initial_hand, expanded)

        # 中途局部遮挡或闪烁变回真子集 ['3', '4']，绝不重扣也不回退已记手牌基线
        self.feed([], ["3", "4"])
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 8)
        self.assertEqual(self.tracker._initial_hand, expanded)

        # 第三阶段：叫地主补齐至包含上述 8 张的 17 张手牌（含多张同点），仅补扣新增 9 张
        bidding_17 = ["3", "3", "4", "5", "6", "7", "8", "9", "10", "J", "J", "Q", "Q", "K", "A", "2", "小"]
        self.feed([], bidding_17)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 17)
        self.assertEqual(self.tracker.remain_cards["3"], 2)
        self.assertEqual(self.tracker.remain_cards["J"], 2)
        self.assertEqual(self.tracker.remain_cards["小"], 0)

        # 第四阶段：抢到地主补入 3 张底牌 ['K', '2', '大'] 变为 20 张超集，自动补扣 3 张底牌
        landlord_20 = [*bidding_17, "K", "2", "大"]
        self.feed([], landlord_20)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 34)
        self.assertEqual(self.tracker.remain_cards["K"], 2)
        self.assertEqual(self.tracker.remain_cards["2"], 2)
        self.assertEqual(self.tracker.remain_cards["大"], 0)

        # 第五阶段：开始出牌后手牌减少（非超集），甚至出现单张误检替换，也绝不误触发补扣
        after_play = [c for c in landlord_20 if c != "大"]
        self.feed([], after_play, self_play=["大"])
        self.assertEqual(sum(self.tracker.remain_cards.values()), 34)
        self.assertEqual(self.tracker.show_cards["self"], [["大"]])
        non_superset_glitch = ["4" if idx == 0 else c for idx, c in enumerate(after_play)]
        self.feed([], non_superset_glitch)
        self.assertEqual(sum(self.tracker.remain_cards.values()), 34)

    def test_hand_only_round_ends_by_empty_hand_even_if_bottom_stays_nonempty(self) -> None:
        """仅手牌模式下，即便顶部底牌常驻或有杂讯，手牌清空满帧数和时长也能正常结束并开启下局。"""
        now = 0.0
        with patch("core.games.doudizhu.monotonic", side_effect=lambda: now):
            self.tracker = DoudizhuTracker(
                config=AppConfig(frame_length=3, debug_mode=False, opening_trigger="hand_only", reset_time=3.0)
            )
            for _ in range(3):
                now += 0.5
                self.feed(["2"], ["3", "3", "3"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 51)

            # 本家打出最后一手合法牌 ['3', '3', '3'] 后手牌变空，底牌区仍有 ['2']
            for _ in range(2):
                now += 1.5
                self.feed(["2"], [], self_play=["3", "3", "3"])
                self.assertFalse(self.tracker.awaiting_next_round)
            now += 1.5
            self.feed(["2"], [], self_play=["3", "3", "3"])
            self.assertTrue(self.tracker.awaiting_next_round)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            # 结束立即重置记牌器，不保留上一局出牌与余牌
            self.assertEqual(self.tracker.show_cards["self"], [])
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)

            # 下一局发牌稳定后立即开局并扣新牌
            for _ in range(3):
                now += 0.5
                self.feed(["2"], ["A", "K"])
            self.assertFalse(self.tracker.awaiting_next_round)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(self.tracker.show_cards["self"], [])
            self.assertEqual(sum(self.tracker.remain_cards.values()), 52)
            self.assertEqual(self.tracker.remain_cards["A"], 3)
            self.assertEqual(self.tracker.remain_cards["K"], 3)

    def test_bottom_only_recording_ends_purely_on_empty_hand_ignoring_bottom(self) -> None:
        """仅底牌模式下进入记牌阶段后不再依赖底牌，即使底牌仍存在，手牌清空满帧与时长即结束并重置。"""
        now = 0.0
        with patch("core.games.doudizhu.monotonic", side_effect=lambda: now):
            self.tracker = DoudizhuTracker(
                config=AppConfig(frame_length=3, debug_mode=False, opening_trigger="bottom_only", reset_time=3.0)
            )
            for _ in range(3):
                now += 0.5
                self.feed(["2"], ["A", "K"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 52)
            for _ in range(2):
                now += 1.5
                self.feed(["2"], [])
                self.assertFalse(self.tracker.awaiting_next_round)
            now += 1.5
            self.feed(["2"], [])
            self.assertTrue(self.tracker.awaiting_next_round)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)

    def test_compute_hand_superset_diff_handles_duplicates_and_rejects_non_supersets(self) -> None:
        """纯函数校验多重集真子集超集差集提取，保留阅读顺序并拒绝等集、子集与交叉集。"""
        self.assertEqual(
            compute_hand_superset_diff(["3", "4", "5"], ["3", "4", "5", "6", "7", "8", "9", "10"]),
            ["6", "7", "8", "9", "10"],
        )
        self.assertEqual(
            compute_hand_superset_diff(["3", "5"], ["2", "3", "3", "4", "5"]),
            ["2", "3", "4"],
        )
        self.assertEqual(compute_hand_superset_diff(["3", "4", "5"], ["5", "4", "3"]), [])
        self.assertEqual(compute_hand_superset_diff(["3", "4", "5"], ["3", "4"]), [])
        self.assertEqual(compute_hand_superset_diff(["3", "4", "5"], ["3", "4", "6", "7"]), [])
        self.assertEqual(compute_hand_superset_diff([], ["3", "4"]), [])

    def test_empty_end_follows_frame_length_without_hardcoded_three_floor(self) -> None:
        """空手牌结束帧数直接遵循 FRAME_LENGTH，不再与 3 取最大值。"""
        now = 0.0
        with patch("core.games.doudizhu.monotonic", side_effect=lambda: now):
            self.tracker = DoudizhuTracker(
                config=AppConfig(frame_length=2, debug_mode=False, opening_trigger="hand_only", reset_time=2.0)
            )
            for _ in range(2):
                now += 0.5
                self.feed([], ["3", "4", "5", "6", "7"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)

            # 第 1 帧空牌启动计时，第 2 帧已满 FRAME_LENGTH=2 且时长 >= 2.0s 即刻结束
            now += 0.5
            self.feed([], [])
            self.assertFalse(self.tracker.awaiting_next_round)
            now += 2.0
            self.feed([], [])
            self.assertTrue(self.tracker.awaiting_next_round)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)

    def test_occlusion_recovery_within_reset_time_never_restarts_round(self) -> None:
        """局部遮挡与短暂全遮挡在 RESET_TIME 内恢复手牌时，不触发新一局重开。"""
        now = 0.0
        with patch("core.games.doudizhu.monotonic", side_effect=lambda: now):
            self.tracker = DoudizhuTracker(
                config=AppConfig(frame_length=2, debug_mode=False, opening_trigger="hand_only", reset_time=4.0)
            )
            full_hand = ["3", "4", "5", "6", "7", "8", "9"]
            for _ in range(2):
                now += 0.3
                self.feed([], full_hand)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            # 对手先出一张 K，确保不误清空已有牌局历史
            for _ in range(2):
                now += 0.3
                self.feed([], full_hand, left_play=["K"])
            self.assertEqual(self.tracker.show_cards["left"], [["K"]])

            # 1) 局部遮挡：7 张挡成 3 张（少 4 张），2 秒后恢复为原 7 张（相对上一帧 +4 张，但属于时间窗子集）
            for _ in range(2):
                now += 0.5
                self.feed([], ["3", "6", "7"])
            for _ in range(2):
                now += 0.5
                self.feed([], full_hand)
            self.assertFalse(self.tracker.round_rolled_over)
            self.assertEqual(self.tracker.show_cards["left"], [["K"]])
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - len(full_hand) - 1)

            # 2) 全遮挡 2.5 秒（< RESET_TIME=4.0）后恢复，同样保持原牌局
            now += 0.5
            self.feed([], [])
            now += 2.0
            self.feed([], [])
            self.assertFalse(self.tracker.awaiting_next_round)
            for _ in range(2):
                now += 0.3
                self.feed([], full_hand)
            self.assertFalse(self.tracker.round_rolled_over)
            self.assertEqual(self.tracker.show_cards["left"], [["K"]])

    def test_hand_only_hand_anomaly_rolls_over_and_deducts_immediately(self) -> None:
        """仅手牌模式下牌面换血 ≥4 张或残局跳新局，直接热切换重开并当帧扣除新手牌。"""
        now = 0.0
        with patch("core.games.doudizhu.monotonic", side_effect=lambda: now):
            self.tracker = DoudizhuTracker(
                config=AppConfig(frame_length=2, debug_mode=False, opening_trigger="hand_only", reset_time=3.0)
            )
            # 场景一：3 4 5 6 7 8（6 张）→ 10 10 Q K（4 张，总张数变少但新增 4 张异牌）
            for _ in range(2):
                now += 0.3
                self.feed([], ["3", "4", "5", "6", "7", "8"], left_play=["2"])
            self.assertEqual(self.tracker.show_cards["left"], [["2"]])
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 6 - 1)

            now += 0.5
            self.feed([], ["10", "10", "Q", "K"])
            # 仅 1 帧未满 FRAME_LENGTH=2，不提前重开
            self.assertFalse(self.tracker.round_rolled_over)
            now += 0.5
            self.feed([], ["10", "10", "Q", "K"])
            self.assertTrue(self.tracker.round_rolled_over)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(self.tracker.show_cards["left"], [])
            self.assertEqual(sum(self.tracker.remain_cards.values()), 50)
            self.assertEqual(self.tracker.remain_cards["10"], 2)
            self.assertEqual(self.tracker.remain_cards["Q"], 3)
            self.assertEqual(self.tracker.remain_cards["K"], 3)
            self.assertEqual(self.tracker.remain_cards["3"], 4)

            # 场景二：17 张打到残局只剩 ['3', '7']（超 RESET_TIME），再快速开新一局 17 张（恰好含 3 和 7）
            self.tracker.reset()
            for _ in range(2):
                now += 0.3
                self.feed([], HAND_17)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 37)
            now += 4.0
            for _ in range(2):
                now += 0.3
                self.feed([], ["3", "7"])
            new_round_hand = ["3", "7", "8", "8", "9", "9", "10", "10", "J", "J", "Q", "Q", "K", "K", "A", "A", "2"]
            for _ in range(2):
                now += 0.3
                self.feed([], new_round_hand)
            self.assertTrue(self.tracker.round_rolled_over)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 37)
            self.assertEqual(self.tracker.remain_cards["4"], 4)
            self.assertEqual(self.tracker.remain_cards["A"], 2)

    def test_bottom_only_hand_anomaly_resets_to_wait_for_bottom_cards(self) -> None:
        """仅底牌模式下手牌突变 ≥4 张先重置回 WAIT_BEGIN，必须重新等到新局底牌出现才开局扣牌。"""
        now = 0.0
        with patch("core.games.doudizhu.monotonic", side_effect=lambda: now):
            self.tracker = DoudizhuTracker(
                config=AppConfig(frame_length=2, debug_mode=False, opening_trigger="bottom_only", reset_time=3.0)
            )
            for _ in range(2):
                now += 0.3
                self.feed(["A"], ["3", "4", "5", "6", "7", "8"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            for _ in range(2):
                now += 0.3
                self.feed([], ["3", "4", "5", "6", "7", "8"], left_play=["2"])
            self.assertEqual(self.tracker.show_cards["left"], [["2"]])

            # 新一局发牌变为 10 10 Q K（此时底牌区为空）
            for _ in range(2):
                now += 0.3
                self.feed([], ["10", "10", "Q", "K"])
            self.assertTrue(self.tracker.awaiting_next_round)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
            self.assertEqual(self.tracker.show_cards["left"], [])

            # 无底牌时绝不直接扣牌
            for _ in range(3):
                now += 0.3
                self.feed([], ["10", "10", "Q", "K"])
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)

            # 底牌出现连续满 FRAME_LENGTH 帧后重新开局并扣除新手牌
            for _ in range(2):
                now += 0.3
                self.feed(["K"], ["10", "10", "Q", "K"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 50)
            self.assertEqual(self.tracker.remain_cards["10"], 2)

    def test_hand_anomaly_rules_and_reset_time_options_range(self) -> None:
        """校验纯函数边界与设置页结束等待时长范围（2.0 秒～8.0 秒）。"""
        self.assertEqual(count_new_cards(["3", "4", "5", "6", "7", "8"], ["10", "10", "Q", "K"]), 4)
        self.assertFalse(is_hand_round_anomaly(["3", "4", "5"], [], ["3", "4", "5", "6", "7", "8"]))
        self.assertTrue(is_hand_round_anomaly(["3", "4", "5"], [], ["3", "4", "5", "6", "7", "8", "9"]))
        self.assertEqual(RESET_TIME_OPTIONS[0], 2.0)
        self.assertEqual(RESET_TIME_OPTIONS[-1], 8.0)


if __name__ == "__main__":
    unittest.main()
