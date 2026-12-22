"""统一 FRAME_LENGTH 开局门禁与无底牌守恒兜底（含地主秒出、农民跟牌）回归测试。"""

import unittest
from unittest.mock import patch

from config import settings
from core.games.doudizhu import DoudizhuTracker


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
    """验证底牌通道与无底牌兜底通道均严格遵循 settings.FRAME_LENGTH。"""

    def setUp(self) -> None:
        """隔离确认设置，不读写用户配置。"""
        self.enterContext(patch.multiple(settings, FRAME_LENGTH=3, DEBUG_MODE=False))
        self.tracker = DoudizhuTracker()

    def feed(
        self, bottom: list[str] | None, hand: list[str], *,
        self_play: list[str] | None = None,
        left_play: list[str] | None = None,
        right_play: list[str] | None = None,
    ) -> None:
        """提交一张截图的识别结果，None 底牌表示区域未知。

        Args:
            bottom: 当前底牌，None 为未知、空列表为已知为空。
            hand: 当前本家手牌。
            self_play: 本家出牌区牌点；None 表示已知为空。
            left_play: 上家出牌区牌点；None 表示已知为空。
            right_play: 下家出牌区牌点；None 表示已知为空。
        """
        frame: dict[str, list[str]] = {
            "player_hand": list(hand),
            "player_played": list(self_play or []),
            "opponent_left": list(left_play or []),
            "opponent_right": list(right_play or []),
        }
        if bottom is not None:
            frame["landlord_cards"] = list(bottom)
        self.tracker.get_cards_number(frame, 1.0)

    def test_bottom_gate_follows_configured_frame_length(self) -> None:
        """底牌开局门槛统一跟随设置的 FRAME_LENGTH（1、3、5 帧），不再写死两帧。"""
        for required in (1, 3, 5):
            with self.subTest(required=required), patch.object(settings, "FRAME_LENGTH", required):
                self.tracker = DoudizhuTracker()
                for index in range(required - 1):
                    self.feed(["3"], ["A", "K"])
                    self.assertEqual(self.tracker.state, settings.WAIT_BEGIN, index)
                self.feed(["9", "10"], ["K", "A"])
                self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
                self.assertEqual(self.tracker.remain_cards["A"], 3)
                self.assertEqual(self.tracker.remain_cards["K"], 3)

    def test_empty_unknown_and_pause_break_bottom_opening_sequence(self) -> None:
        """空底牌、未知帧或暂停中断后底牌计数归零，须重新连续满 FRAME_LENGTH 帧。"""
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

    def test_old_round_display_survives_until_frame_length_reached(self) -> None:
        """换局等待期间保留旧记录，新局满 FRAME_LENGTH 帧确认开局时才刷新。"""
        for _ in range(3):
            self.feed(["3"], ["A"])
        self.assertEqual(self.tracker.remain_cards["A"], 3)
        self.tracker._empty_frames = 3
        self.tracker.begin_waiting("test")
        for _ in range(2):
            self.feed(["K"], ["Q"])
            self.assertEqual(self.tracker.remain_cards["A"], 3)
            self.assertTrue(self.tracker.awaiting_next_round)
        self.feed(["J"], ["Q"])
        self.assertEqual(self.tracker.remain_cards["A"], 4)
        self.assertEqual(self.tracker.remain_cards["Q"], 3)
        self.assertFalse(self.tracker.awaiting_next_round)

    def test_bottom_only_mode_blocks_bottomless_opening_and_table_scan(self) -> None:
        """默认仅底牌模式下，无底牌时即使手牌满 20 张或配对手出牌也不开局、不扩为五区探测。"""
        with patch.object(settings, "OPENING_TRIGGER", "bottom_only"):
            self.tracker = DoudizhuTracker()
            for _ in range(4):
                self.feed([], HAND_20)
                self.assertFalse(self.tracker.needs_opening_table_scan)
            for _ in range(4):
                self.feed([], HAND_17, left_play=["A", "A"])
                self.assertFalse(self.tracker.needs_opening_table_scan)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
            for _ in range(3):
                self.feed(["3"], HAND_20)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 34)

    def test_bottomless_bidding_17_cards_alone_never_starts_prematurely(self) -> None:
        """底牌与手牌模式下，无底牌且无人合法出牌时叫地主17张不提前扣牌，抢地主20张正常扣20张。"""
        with patch.object(settings, "OPENING_TRIGGER", "bottom_or_hand"):
            for _ in range(4):
                self.feed([], HAND_17)
            for _ in range(4):
                self.feed([], HAND_17, left_play=["A", "K", "5"])
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54)
            for _ in range(2):
                self.feed([], HAND_20)
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.feed([], HAND_20)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 34)
            self.assertEqual(self.tracker.remain_cards["大"], 0)

    def test_bottomless_landlord_instant_play_reconstructs_full_20_cards(self) -> None:
        """底牌与手牌模式下，地主拿到 20 张后立即打出 5 张，按 15+5=20 满 FRAME_LENGTH 帧还原首扣。"""
        with patch.multiple(settings, FRAME_LENGTH=4, OPENING_TRIGGER="bottom_or_hand"):
            self.tracker = DoudizhuTracker()
            played_five = ["3", "4", "5", "6", "7"]
            remaining_fifteen = make_cards({"3": 3, "4": 3, "5": 3, "6": 3, "7": 2, "大": 1})
            for _ in range(3):
                self.feed([], remaining_fifteen, self_play=played_five)
                self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.feed([], remaining_fifteen, self_play=played_five)
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 34)
            self.assertEqual(self.tracker.show_cards["self"], [played_five])

    def test_bottomless_landlord_one_frame_20_then_fast_transient_play(self) -> None:
        """底牌与手牌模式下，20 张仅拍到 1 帧就打出 3 张且出牌闪现 1 帧，仍按子集差还原 20 张。"""
        with patch.object(settings, "OPENING_TRIGGER", "bottom_or_hand"):
            self.feed([], HAND_17)
            self.feed([], HAND_20)
            played_three = ["7", "7", "7"]
            remaining_seventeen = make_cards({"3": 4, "4": 4, "5": 4, "6": 4, "大": 1})
            self.feed([], remaining_seventeen, self_play=played_three)
            self.feed([], remaining_seventeen, self_play=[])
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.feed([], remaining_seventeen, self_play=[])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 34)
            self.assertEqual(self.tracker.remain_cards["7"], 1)
            self.assertEqual(self.tracker.show_cards["self"], [played_three])
            for _ in range(3):
                self.feed([], make_cards({"3": 3, "4": 4, "5": 4, "6": 4, "大": 1}), self_play=["3"])
            self.assertEqual(self.tracker.show_cards["self"], [played_three, ["3"]])

    def test_bottomless_farmer_17_cards_with_opponent_play_and_fast_follow(self) -> None:
        """底牌与手牌模式下，农民 17 张或秒跟后 15+2=17 配对手出牌，均按 FRAME_LENGTH 开局。"""
        with patch.object(settings, "OPENING_TRIGGER", "bottom_or_hand"):
            for _ in range(2):
                self.feed([], HAND_17, left_play=["A", "A"])
            self.assertEqual(self.tracker.state, settings.WAIT_BEGIN)
            self.feed([], HAND_17, left_play=["A", "A"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 17 - 2)
            self.assertEqual(self.tracker.show_cards["left"], [["A", "A"]])

            self.tracker.reset()
            rem_15 = make_cards({"3": 2, "4": 4, "5": 4, "6": 4, "7": 1})
            for _ in range(3):
                self.feed([], rem_15, self_play=["3", "3"], right_play=["K", "K"])
            self.assertEqual(self.tracker.state, settings.STARTED_RECORD_CARD)
            self.assertEqual(sum(self.tracker.remain_cards.values()), 54 - 17 - 2)
            self.assertEqual(self.tracker.show_cards["self"], [["3", "3"]])
            self.assertEqual(self.tracker.show_cards["right"], [["K", "K"]])


if __name__ == "__main__":
    unittest.main()
