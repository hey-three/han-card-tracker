"""斗地主统计口径与运行时帧长度的回归测试。"""

import unittest

from config import settings
from config.app_config import AppConfig
from core.games.doudizhu import DoudizhuTracker


class TrackerTests(unittest.TestCase):
    """用确定的检测帧验证扣牌和连续帧确认。"""

    def setUp(self) -> None:
        """通过不可变配置对象隔离测试，零全局补丁。"""
        self.tracker = DoudizhuTracker(config=AppConfig(frame_length=1, debug_mode=False))
        self.frame = {region["key"]: [] for region in settings.LAYOUT_REGIONS}
        self.frame["landlord_cards"] = ["3", "4", "5"]
        self.frame["player_hand"] = ["A"] + ["3"]*4 + ["4"]*4 + ["5"]*4 + ["6"]*4

    def feed(self, count: int = 3) -> None:
        """输入指定数量的相同帧。

        Args:
            count: 输入次数。
        """
        for _ in range(count):
            self.tracker.get_cards_number(self.frame, 0.0)

    def test_reading_order_changes_do_not_recount_a_visible_play(self) -> None:
        """换行只改变显示顺序，不重复扣牌；空区过渡后允许再出相同牌组。"""
        self.feed(1)
        cards = ['8', '9', '10', 'J', 'Q']
        self.frame['opponent_left'] = cards
        self.feed(1)
        self.frame['opponent_left'] = list(reversed(cards))
        self.feed(1)
        self.assertEqual(self.tracker.show_cards['left'], [cards])
        self.assertTrue(all(self.tracker.remain_cards[card] == 3 for card in cards))
        self.frame['opponent_left'] = []
        self.feed(1)
        self.frame['opponent_left'] = cards
        self.feed(1)
        self.assertEqual(self.tracker.show_cards['left'], [cards, cards])
        self.assertTrue(all(self.tracker.remain_cards[card] == 2 for card in cards))

    def test_frame_confirmation_ignores_order_but_keeps_card_multiplicity(self) -> None:
        """连续确认不比较排列，但必须区分AAK与AKK的张数。"""
        self.tracker.apply_config(AppConfig(frame_length=2, debug_mode=False))
        self.assertTrue(self.tracker._check_card([['A', 'A', 'K'], ['K', 'A', 'A']]))
        self.assertFalse(self.tracker._check_card([['A', 'A', 'K'], ['K', 'K', 'A']]))

    def test_diagnostics_follow_order_independent_confirmation(self) -> None:
        """显示顺序变化后实际完成确认，诊断不能仍然报告该区域待确认。"""
        from core.diagnostics.state import decision_reasons, tracker_snapshot
        self.feed(1)
        self.tracker.apply_config(AppConfig(frame_length=2, debug_mode=False))
        self.frame['opponent_left'] = ['8', '9', '10', 'J', 'Q']
        self.feed(1)
        before = tracker_snapshot(self.tracker)
        self.frame['opponent_left'] = ['Q', 'J', '10', '9', '8']
        self.feed(1)
        after = tracker_snapshot(self.tracker)
        reasons = decision_reasons(before, after, self.frame, list(self.frame), True, 2)
        self.assertEqual(self.tracker.show_cards['left'], [self.frame['opponent_left']])
        self.assertFalse(any(reason['code'] == 'confirmation_pending'
                             and reason.get('region') == 'opponent_left' for reason in reasons))

    def test_initial_hand_and_self_play_are_counted_once(self) -> None:
        """持续可见的手牌和本家出牌不重复扣减。"""
        self.feed(5)
        self.assertEqual(self.tracker.remain_cards["A"], 3)
        self.frame["player_hand"] = []
        self.frame["player_played"] = ["A"]
        self.feed(5)
        self.assertEqual(self.tracker.remain_cards["A"], 3)
        self.assertEqual(self.tracker.show_cards["self"], [["A"]])

    def test_same_opponent_play_requires_empty_transition(self) -> None:
        """对手持续显示的牌只扣一次，空帧之后可再次出同牌。"""
        self.feed()
        self.frame["opponent_left"] = ["A"]
        self.feed(5)
        self.assertEqual(self.tracker.remain_cards["A"], 2)
        self.frame["opponent_left"] = []
        self.feed()
        self.frame["opponent_left"] = ["A"]
        self.feed()
        self.assertEqual(self.tracker.remain_cards["A"], 1)

    def test_lower_frame_length_takes_effect_on_next_frame(self) -> None:
        """从六帧改为一帧后，下一帧立即确认新出牌。"""
        self.tracker.apply_config(AppConfig(frame_length=6, debug_mode=False))
        self.feed(6)
        self.tracker.apply_config(AppConfig(frame_length=1, debug_mode=False))
        self.frame["opponent_left"] = ["2"]
        self.feed()
        self.assertEqual(self.tracker.show_cards["left"], [["2"]])
        self.assertEqual(len(self.tracker.frame_caches["opponent_left"]), 1)

    def test_raise_frame_length_waits_for_enough_frames(self) -> None:
        """提高确认阈值后必须收集足够的新帧。"""
        self.feed()
        self.tracker.apply_config(AppConfig(frame_length=3, debug_mode=False))
        self.frame["opponent_left"] = ["2"]
        self.feed(2)
        self.assertEqual(self.tracker.show_cards["left"], [])
        self.feed()
        self.assertEqual(self.tracker.show_cards["left"], [["2"]])

    def test_valid_and_invalid_doudizhu_plays_coverage(self) -> None:
        """覆盖单张、对子、王炸、三带、四带二、单顺、连对、飞机与典型非法残片。"""
        from core.games.doudizhu import is_valid_doudizhu_play
        valid_cases = [
            ["3"],
            ["A", "A"],
            ["小", "大"],
            ["K", "K", "K"],
            ["7", "7", "7", "7"],
            ["J", "J", "J", "4"],
            ["Q", "Q", "Q", "5", "5"],
            ["4", "4", "4", "4", "3", "5"],       # 四带两单
            ["4", "4", "4", "4", "3", "3"],       # 四带二（带同点两单）
            ["4", "4", "4", "4", "小", "大"],     # 四带二（带大小王）
            ["4", "4", "4", "4", "3", "3", "5", "5"],  # 四带两对
            ["8", "8", "8", "8", "9", "9", "9", "9"],  # 四带两对（两对同点）
            ["3", "4", "5", "6", "7"],
            ["10", "J", "Q", "K", "A"],
            ["3", "3", "4", "4", "5", "5"],
            ["6", "6", "6", "7", "7", "7"],
            ["6", "6", "6", "7", "7", "7", "3", "4"],
            ["6", "6", "6", "7", "7", "7", "3", "3", "4", "4"],
            ["3", "3", "3", "4", "4", "4", "5", "5", "5", "9", "J", "Q"],
            ["3", "3", "3", "4", "4", "4", "5", "5", "5", "6", "6", "7", "7", "8", "8"],
        ]
        for cards in valid_cases:
            with self.subTest(valid=cards):
                self.assertTrue(is_valid_doudizhu_play(cards))

        invalid_cases = [
            [],
            ["A", "K", "5"],                      # 散牌底牌
            ["Q", "J", "6"],
            ["3", "4"],
            ["8", "7", "6", "5"],                 # 四张残顺
            ["3", "3", "4", "4"],                 # 两连对残片
            ["2", "A", "K", "Q", "J"],            # 顺子含2
            ["小", "大", "A", "K", "Q"],          # 顺子含王
            ["2", "2", "2", "A", "A", "A"],       # 2不能作飞机主体
            ["6", "6", "6", "7", "7", "7", "3"],  # 飞机少带
            ["4", "4", "4", "4", "5"],            # 四带一
            ["4", "4", "4", "4", "5", "5", "6"],  # 四带三
            ["3", "3", "3", "3", "3"],            # 超出单副牌上限
            ["3", "3", "4", "4", "5", "5", "6", "6", "7", "7", "8", "8",
             "9", "9", "10", "10", "J", "J", "Q", "Q", "K", "K"],  # 超过20张单手上限
        ]
        for cards in invalid_cases:
            with self.subTest(invalid=cards):
                self.assertFalse(is_valid_doudizhu_play(cards))

    def test_invalid_play_ignored_and_un_cleared_subset_never_re_deducts(self) -> None:
        """复现9-8-7-6-5边缘漏检成8-7-6-5，以及合法真子集闪烁和补全差集扣牌。"""
        self.tracker = DoudizhuTracker(config=AppConfig(frame_length=1, debug_mode=False))
        self.feed(1)
        before_first = dict(self.tracker.remain_cards)
        # 1) 真实出牌 9-8-7-6-5，中间边缘9漏检变成8-7-6-5（非法）再恢复
        self.frame["opponent_left"] = ["9", "8", "7", "6", "5"]
        self.feed(1)
        self.frame["opponent_left"] = ["8", "7", "6", "5"]
        self.feed(1)
        self.frame["opponent_left"] = ["9", "8", "7", "6", "5"]
        self.feed(1)
        self.assertEqual(self.tracker.show_cards["left"], [["9", "8", "7", "6", "5"]])
        self.assertEqual(self.tracker.remain_cards["5"], before_first["5"] - 1)
        self.assertEqual(self.tracker.remain_cards["9"], before_first["9"] - 1)

        # 2) 未经空帧时，6顺 10-9-8-7-6-5 漏检成仍合法的5顺 9-8-7-6-5，绝不能重扣
        self.frame["opponent_left"] = []
        self.feed(1)
        self.frame["opponent_right"] = ["10", "9", "8", "7", "6", "5"]
        self.feed(1)
        after_six = dict(self.tracker.remain_cards)
        self.frame["opponent_right"] = ["9", "8", "7", "6", "5"]
        self.feed(1)
        self.assertEqual(self.tracker.remain_cards, after_six)
        self.assertEqual(self.tracker.show_cards["right"], [["10", "9", "8", "7", "6", "5"]])

        # 3) 未经空帧时，先漏检出成 9-8-7-6-5，随后补全10成 10-9-8-7-6-5，只补扣差集10
        self.frame["opponent_right"] = []
        self.feed(1)
        self.frame["opponent_right"] = ["J", "10", "9", "8", "7"]
        self.feed(1)
        before_complete = dict(self.tracker.remain_cards)
        self.frame["opponent_right"] = ["Q", "J", "10", "9", "8", "7"]
        self.feed(1)
        self.assertEqual(self.tracker.remain_cards["Q"], before_complete["Q"] - 1)
        for rank in ("J", "10", "9", "8", "7"):
            self.assertEqual(self.tracker.remain_cards[rank], before_complete[rank])
        self.assertEqual(self.tracker.show_cards["right"][-1], ["Q", "J", "10", "9", "8", "7"])

    def test_single_empty_frame_breaks_subset_superset_but_keeps_same_play_gate(self) -> None:
        """1 帧明确空即解除真子集/超集归并，同时保持同牌重出需满 FRAME_LENGTH 帧且未知帧不误解除。"""
        self.tracker = DoudizhuTracker(config=AppConfig(frame_length=3, debug_mode=False))
        self.feed(3)

        # 1) 快过牌超集：['3'] × 3 → 1 帧空 [] → ['3', '3'] × 3，必须按新手牌扣足 3 张 3
        before_three = self.tracker.remain_cards["3"]
        self.frame["opponent_left"] = ["3"]
        self.feed(3)
        self.frame["opponent_left"] = []
        self.feed(1)
        self.assertFalse(self.tracker.has_found_empty["left"])
        self.assertTrue(self.tracker.has_seen_empty_frame["left"])
        self.frame["opponent_left"] = ["3", "3"]
        self.feed(3)
        self.assertEqual(self.tracker.show_cards["left"], [["3"], ["3", "3"]])
        self.assertEqual(self.tracker.remain_cards["3"], before_three - 3)

        # 2) 1 帧空后出现完全相同牌 ['3', '3']：未满 FRAME_LENGTH 帧空，不能重扣，且恢复保护
        after_pair = self.tracker.remain_cards["3"]
        self.frame["opponent_left"] = []
        self.feed(1)
        self.frame["opponent_left"] = ["3", "3"]
        self.feed(3)
        self.assertEqual(self.tracker.show_cards["left"], [["3"], ["3", "3"]])
        self.assertEqual(self.tracker.remain_cards["3"], after_pair)
        self.assertFalse(self.tracker.has_seen_empty_frame["left"])

        # 3) 快过牌真子集：['K', 'K'] × 3 → 1 帧空 [] → ['K'] × 3，必须按新手牌再扣 1 张 K
        before_k = self.tracker.remain_cards["K"]
        self.frame["opponent_right"] = ["K", "K"]
        self.feed(3)
        self.frame["opponent_right"] = []
        self.feed(1)
        self.frame["opponent_right"] = ["K"]
        self.feed(3)
        self.assertEqual(self.tracker.show_cards["right"], [["K", "K"], ["K"]])
        self.assertEqual(self.tracker.remain_cards["K"], before_k - 3)

        # 4) 未知帧（键缺失）不能解除真子集保护：6 顺 → 未知帧 → 5 顺仍被当作子集跳过
        self.frame["opponent_right"] = []
        self.feed(3)
        self.frame["opponent_right"] = ["10", "9", "8", "7", "6", "5"]
        self.feed(3)
        after_straight = dict(self.tracker.remain_cards)
        unknown_frame = {k: list(v) for k, v in self.frame.items() if k != "opponent_right"}
        self.tracker.get_cards_number(unknown_frame, 1.0, known_regions=set(unknown_frame))
        self.assertFalse(self.tracker.has_seen_empty_frame["right"])
        self.frame["opponent_right"] = ["9", "8", "7", "6", "5"]
        self.feed(3)
        self.assertEqual(self.tracker.remain_cards, after_straight)
        self.assertEqual(
            self.tracker.show_cards["right"][-1],
            ["10", "9", "8", "7", "6", "5"],
        )


if __name__ == "__main__":
    unittest.main()
