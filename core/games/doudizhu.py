"""斗地主三阶段流程：开局手牌扣一次，支持底牌主通道与无底牌守恒兜底开局。"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Sequence
from time import monotonic
import time

import config.settings as settings
from config.settings import HAS_STARTED, STARTED_RECORD_CARD, WAIT_BEGIN
from core.base_tracker import BaseCardTracker

_SEQUENCE_RANKS: tuple[str, ...] = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A")
_SEQUENCE_INDEX: dict[str, int] = {rank: idx for idx, rank in enumerate(_SEQUENCE_RANKS)}


def is_valid_doudizhu_play(cards: Sequence[str]) -> bool:
    """判断一手业务牌点是否符合三人斗地主合法出牌牌型。

    支持单张、对子、王炸、三张、炸弹、三带一、三带对、四带二（两单或两对）、
    单顺（≥5张，不含2和王）、连对（≥3对，不含2和王）、飞机（不带/带单/带对）。

    Args:
        cards: 待校验的业务牌点序列。
    Returns:
        属于任意一种合法斗地主牌型、总张数不超过 20 且各牌点不超单副牌上限时为 True。
    Examples:
        >>> is_valid_doudizhu_play(['4', '4', '4', '4', '3', '5'])
        True
        >>> is_valid_doudizhu_play(['5', '6', '7', '8'])
        False
        >>> is_valid_doudizhu_play(['A', 'K', '5'])
        False
    """
    n = len(cards)
    if n == 0 or n > 20:
        return False
    counts = Counter(cards)
    if any(c <= 0 or c > settings.TOTAL_CARDS.get(rank, 0) for rank, c in counts.items()):
        return False
    if n == 1:
        return True
    if n == 2:
        return len(counts) == 1 or set(counts) == {"小", "大"}
    if n == 3:
        return len(counts) == 1
    if n == 4:
        return len(counts) == 1 or sorted(counts.values()) == [1, 3]
    if n == 5 and sorted(counts.values()) == [2, 3]:
        return True

    # 四带二：四张同点带两单（含带一对）或带两对（含带另一组四张）
    if n == 6 and any(c == 4 for c in counts.values()):
        return True
    if n == 8 and sorted(counts.values()) in ([2, 2, 4], [4, 4]):
        return True

    # 单顺（≥5张）与连对（≥3对）：仅允许 3..A
    if all(rank in _SEQUENCE_INDEX for rank in counts):
        indices = sorted(_SEQUENCE_INDEX[rank] for rank in counts)
        contiguous = indices[-1] - indices[0] + 1 == len(indices)
        if contiguous:
            if n >= 5 and all(c == 1 for c in counts.values()):
                return True
            if n >= 6 and n % 2 == 0 and all(c == 2 for c in counts.values()):
                return True

    # 飞机：至少 2 个连续三张（3..A），可选带同数量单张或同数量对子
    triple_indices = sorted(_SEQUENCE_INDEX[rank] for rank, c in counts.items()
                            if c >= 3 and rank in _SEQUENCE_INDEX)
    for start in range(len(triple_indices)):
        for end in range(start + 2, len(triple_indices) + 1):
            if triple_indices[end - 1] - triple_indices[start] + 1 != end - start:
                break
            k = end - start
            body = Counter({_SEQUENCE_RANKS[idx]: 3 for idx in triple_indices[start:end]})
            leftover = counts - body
            rem_n = n - 3 * k
            if rem_n == 0 or rem_n == k:
                return True
            if rem_n == 2 * k and all(c % 2 == 0 for c in leftover.values()):
                return True
    return False


class DoudizhuTracker(BaseCardTracker):
    """以底牌或手牌张数守恒控制开局、以底牌和手牌共同控制结束，首扣仅执行一次。

    Attributes:
        awaiting_next_round: 牌局结束后保留旧显示，等待下一局确认开局。
        round_end_reason: 最近一次底牌和本家手牌同时清空的结束原因。
        _initial_hand: 第一次稳定确认并扣除的本家初始手牌。
        _bottom_visible: 当前有效观测中底牌区是否至少有一张牌。
        _bottom_start_frames: 等待开局时连续有底牌的截图数，按 FRAME_LENGTH 确认。
        _empty_frames: 连续已知底牌区与本家手牌区均无牌的截图数量。
        _empty_since: 当前双区域无牌序列的单调时钟起点。
        _hand_cleared_for_next_round: 换局等待时是否已观察到手牌清空，防残影复开。
        _seen_twenty_hand: 等待期最近观察到的单帧合法 20 张手牌快照，辅助极速秒出还原。
        _seen_self_plays: 观察到 20 张手牌后出现的本家出牌快照队列。
        _fallback_initial_hand: 无底牌兜底通道确认的完整初始手牌。
        _fallback_self_play: 极速秒出尚未满帧时需补记的本家首手出牌。
    """

    def __init__(self, layout_name: str | None = None) -> None:
        """创建尚未开局的跟踪器。

        Args:
            layout_name: 当前布局名。
        """
        super().__init__(layout_name)
        self.awaiting_next_round = False
        self.round_end_reason = ""
        self._initial_hand: list[str] = []
        self._bottom_visible = False
        self._bottom_start_frames = 0
        self._empty_frames = 0
        self._empty_since: float | None = None
        self._hand_cleared_for_next_round = True
        self._seen_twenty_hand: list[str] | None = None
        self._seen_self_plays: deque[list[str]] = deque(maxlen=8)
        self._fallback_initial_hand: list[str] | None = None
        self._fallback_self_play: list[str] | None = None

    @staticmethod
    def _required_frames() -> int:
        """读取当前连续确认所需的最小帧数设置。

        Returns:
            不小于 1 的确认帧阈值。
        """
        return max(1, int(settings.FRAME_LENGTH))

    @staticmethod
    def _is_valid_cards(cards: Sequence[str]) -> bool:
        """校验牌组非空且各牌点数量不超过单副斗地主上限。

        Args:
            cards: 待校验的业务牌点序列。
        Returns:
            非空且每种牌点计数合法时为 True。
        """
        return bool(cards) and all(n <= settings.TOTAL_CARDS.get(k, 0) for k, n in Counter(cards).items())

    @property
    def needs_opening_table_scan(self) -> bool:
        """判断等待开局期是否需在手动拼图中纳入出牌区以支持无底牌兜底开局。

        Returns:
            仅在启用底牌与手牌触发且当前无底牌但已检出本家有效手牌时返回 True；
            仅底牌模式、空桌面或已有底牌时返回 False。
        """
        if (settings.OPENING_TRIGGER != "bottom_or_hand" or self.state != WAIT_BEGIN
                or self._bottom_visible or not self._hand_cleared_for_next_round):
            return False
        hand_cache = self.frame_caches.get("player_hand", [])
        return (bool(hand_cache) and len(hand_cache[-1]) >= 2) or self._seen_twenty_hand is not None

    def reset(self) -> None:
        """显式重置时立即清空显示和所有确认状态。"""
        super().reset()
        self.awaiting_next_round = False
        self.round_end_reason = ""
        self._initial_hand = []
        self._hand_cleared_for_next_round = True
        self._fallback_initial_hand = None
        self._fallback_self_play = None
        self.interrupt_observation()
        self.no_target_time = time.time()

    def begin_waiting(self, reason: str) -> None:
        """内部结束并保留旧牌数、历史，等待下一局开局。

        Args:
            reason: 底牌区和本家手牌区连续无牌的结束原因。
        """
        had_empty_end = self._empty_frames > 0
        self.state = WAIT_BEGIN
        self.awaiting_next_round = True
        self.round_end_reason = reason
        self._hand_cleared_for_next_round = had_empty_end
        self._fallback_initial_hand = None
        self._fallback_self_play = None
        self.interrupt_observation()

    def interrupt_observation(self) -> None:
        """暂停或未知帧打断确认序列；保留当前牌局状态和显示。"""
        self._bottom_visible = False
        self._bottom_start_frames = 0
        self._empty_frames = 0
        self._empty_since = None
        self._seen_twenty_hand = None
        self._seen_self_plays.clear()
        for cache in self.frame_caches.values():
            cache.clear()

    def observe_round_presence(self, present: bool | None, hand_present: bool | None = None) -> None:
        """每张截图仅一次，以底牌和本家手牌共同驱动开局门禁及结束计时。

        Args:
            present: 底牌区有任意牌为 True，确定无牌为 False，未知为 None。
            hand_present: 本家手牌有牌为 True，确定无牌为 False，未知为 None。
        Raises:
            TypeError: 任一存在性不是 bool 或 None。
        """
        if any(value is not None and type(value) is not bool for value in (present, hand_present)):
            raise TypeError("区域存在性必须是 bool 或 None")
        if hand_present is False:
            self._hand_cleared_for_next_round = True
            if self.state == WAIT_BEGIN:
                self._seen_twenty_hand = None
                self._seen_self_plays.clear()
        if present is None:
            self.interrupt_observation()
            return
        required = self._required_frames()
        self._bottom_visible = present
        if self.state == WAIT_BEGIN:
            self._bottom_start_frames = min(required, self._bottom_start_frames + 1) if present else 0
            self._empty_frames, self._empty_since = 0, None
            return

        if hand_present is None:
            self.interrupt_observation()
            return
        if present or hand_present:
            self._empty_frames, self._empty_since = 0, None
            if not present:
                self.frame_caches["landlord_cards"].clear()
            return

        for cache in self.frame_caches.values():
            cache.clear()
        now = monotonic()
        if self._empty_since is None:
            self._empty_since = now
        self._empty_frames += 1
        if self._empty_frames >= max(3, required) and now - self._empty_since >= settings.RESET_TIME:
            self.begin_waiting(f"底牌区和本家手牌区连续至少 {settings.RESET_TIME:g} 秒且多帧无牌，等待下一局")

    def _record_opening_snapshots(self, frame_data: dict[str, list[str]], known: set[str]) -> None:
        """在等待开局期记录单帧 20 张地主手牌及随后的本家出牌，用于秒出交叉印证。

        Args:
            frame_data: 当前帧各区域牌点。
            known: 当前帧明确已知的区域键集合。
        """
        if "player_hand" in known:
            current_hand = frame_data.get("player_hand", [])
            if len(current_hand) == 20 and self._is_valid_cards(current_hand):
                self._seen_twenty_hand = list(current_hand)
                self._seen_self_plays.clear()
        if self._seen_twenty_hand is not None and "player_played" in known:
            current_self = frame_data.get("player_played", [])
            if current_self and self._is_valid_cards(current_self) and is_valid_doudizhu_play(current_self):
                self._seen_self_plays.append(list(current_self))

    def _resolve_bottomless_opening(self, known: set[str]) -> bool:
        """当底牌过小漏检时，按 FRAME_LENGTH 校验地主 20 张或农民 17 张守恒兜底开局。

        支持五种无底牌稳定开局形态：
        1. 地主未出牌：本家手牌稳定 20 张。
        2. 地主秒出首手：本家剩余手牌与本家合法出牌均稳定，且张数之和为 20。
        3. 地主极速秒出：曾观测到合法 20 张手牌及对应差集本家合法出牌，剩余手牌已稳定。
        4. 农民未出牌：本家手牌稳定 17 张，且上家或下家合法出牌稳定非空。
        5. 农民秒跟首手：本家剩余手牌与本家合法出牌均稳定且和为 17，同时上家或下家合法出牌稳定非空。

        Args:
            known: 当前帧明确已知的区域集合。
        Returns:
            满足任一兜底开局条件时设置初始手牌并返回 True，否则返回 False。
        """
        if not self._hand_cleared_for_next_round or "player_hand" not in known:
            return False
        hand_cache = self.frame_caches["player_hand"]
        if not self._check_card(hand_cache):
            return False
        hand = hand_cache[-1]
        self_stable = "player_played" in known and self._check_card(self.frame_caches["player_played"])
        raw_self_play = self.frame_caches["player_played"][-1] if self_stable else []
        self_play = raw_self_play if raw_self_play and is_valid_doudizhu_play(raw_self_play) else []
        opp_plays = [
            self.frame_caches[region][-1]
            for region in ("opponent_left", "opponent_right")
            if (region in known and self._check_card(self.frame_caches[region])
                and self.frame_caches[region][-1]
                and is_valid_doudizhu_play(self.frame_caches[region][-1]))
        ]

        if len(hand) == 20 and self._is_valid_cards(hand):
            self._fallback_initial_hand = list(hand)
            self._fallback_self_play = None
            return True

        if self_stable and self_play and len(hand) + len(self_play) == 20:
            combined = list(hand) + list(self_play)
            if self._is_valid_cards(combined):
                self._fallback_initial_hand = combined
                self._fallback_self_play = None
                return True

        if self._seen_twenty_hand is not None and 1 <= len(hand) < 20:
            seen_counter = Counter(self._seen_twenty_hand)
            hand_counter = Counter(hand)
            if not (hand_counter - seen_counter):
                diff_counter = seen_counter - hand_counter
                matched = next(
                    (play for play in reversed(self._seen_self_plays) if Counter(play) == diff_counter),
                    None,
                )
                if matched is not None and self._is_valid_cards(list(hand) + list(matched)):
                    self._fallback_initial_hand = list(hand) + list(matched)
                    self._fallback_self_play = list(matched)
                    return True

        if opp_plays:
            opp_cards = [card for play in opp_plays for card in play]
            if len(hand) == 17 and self._is_valid_cards(list(hand) + opp_cards):
                self._fallback_initial_hand = list(hand)
                self._fallback_self_play = None
                return True
            if self_stable and self_play and len(hand) + len(self_play) == 17:
                combined_farmer = list(hand) + list(self_play)
                if self._is_valid_cards(combined_farmer + opp_cards):
                    self._fallback_initial_hand = combined_farmer
                    self._fallback_self_play = None
                    return True

        return False

    def get_cards_number(self, frame_data: dict[str, list[str]], yolo_ms: float,
                         known_regions: set[str] | None = None) -> tuple[dict[str, int], dict[str, list[list[str]]], float]:
        """按 FRAME_LENGTH 驱动有底牌或无底牌兜底开局，结束后保留显示至下局确认。

        Args:
            frame_data: 当前区域的业务牌点。
            yolo_ms: 本轮模型调用毫秒。
            known_regions: 明确已知区域；None 使用 frame_data 的键。
        Returns:
            显示牌数、历史和模型耗时。结束时保留，下一次确认开局才刷新。
        """
        self._last_yolo_ms = yolo_ms
        known = set(frame_data) if known_regions is None else known_regions
        bottom_present = bool(frame_data.get("landlord_cards")) if "landlord_cards" in known else None
        hand_present = bool(frame_data.get("player_hand")) if "player_hand" in known else None
        self.observe_round_presence(bottom_present, hand_present)
        if bottom_present is None:
            return self.remain_cards, self.show_cards, self._last_yolo_ms
        if self.state != WAIT_BEGIN:
            if hand_present is not None:
                self.run_game(frame_data, yolo_ms, known)
            return self.remain_cards, self.show_cards, self._last_yolo_ms

        if not any(frame_data.get(key) for key in known):
            self._seen_twenty_hand = None
            self._seen_self_plays.clear()
            for cache in self.frame_caches.values():
                cache.clear()
            return self.remain_cards, self.show_cards, self._last_yolo_ms

        self._record_opening_snapshots(frame_data, known)
        self._known_in_frame = known
        try:
            self.run_game(frame_data, yolo_ms, known)
        finally:
            self._known_in_frame = None
        return self.remain_cards, self.show_cards, self._last_yolo_ms

    def _get_validity_region(self) -> str:
        """兼容旧调用时以底牌区作为有效性区域；正式链路另处理状态门禁。"""
        return "landlord_cards"

    def should_start_game(self) -> bool:
        """按 OPENING_TRIGGER 决定仅底牌开局，或允许底牌与无底牌手牌守恒兜底开局。"""
        if self._bottom_visible and self._bottom_start_frames >= self._required_frames():
            self._fallback_initial_hand = None
            self._fallback_self_play = None
            return True
        if settings.OPENING_TRIGGER != "bottom_or_hand":
            return False
        known = getattr(self, "_known_in_frame", None)
        if known is None:
            known = {key for key, cache in self.frame_caches.items() if cache}
        return self._resolve_bottomless_opening(known)

    def should_start_recording(self) -> bool:
        """无底牌兜底确认时直接扣牌；有底牌开局时待非空合法手牌稳定满 FRAME_LENGTH 帧扣牌。"""
        if self._fallback_initial_hand is not None:
            return True
        cache = self.frame_caches["player_hand"]
        return bool(cache) and bool(cache[-1]) and self._check_card(cache) and self._is_valid_cards(cache[-1])

    def on_game_started(self) -> None:
        """确认新局开始时刷新旧显示，保留当帧缓存供同帧首扣与出牌记录复用。"""
        self.remain_cards = settings.TOTAL_CARDS.copy()
        self.show_cards = {z["key"]: [] for z in settings.PLAYED_ZONES}
        self.has_found_empty = {z["key"]: False for z in settings.PLAYED_ZONES}
        self.has_seen_empty_frame = {z["key"]: False for z in settings.PLAYED_ZONES}
        self._initial_hand = []
        self.awaiting_next_round = False
        self.round_end_reason = ""

    def on_start_recording(self) -> None:
        """只扣首次确认的本家初始手牌；极速秒出未满帧时补记首手历史，后续出牌不补扣。"""
        if self._fallback_initial_hand is not None:
            self._initial_hand = list(self._fallback_initial_hand)
            self._fallback_initial_hand = None
        else:
            self._initial_hand = list(self.frame_caches["player_hand"][-1])
        self._delete_played_cards(self._initial_hand)
        if self._fallback_self_play is not None:
            first_play = list(self._fallback_self_play)
            self._fallback_self_play = None
            self.show_cards["self"].append(first_play)
            current_self = self.frame_caches["player_played"][-1] if self.frame_caches["player_played"] else []
            empty_now = Counter(current_self) != Counter(first_play)
            self.has_found_empty["self"] = empty_now
            self.has_seen_empty_frame["self"] = empty_now
        self._seen_twenty_hand = None
        self._seen_self_plays.clear()

    def initialize_from_layout(self, frame_data: dict[str, list[str]]) -> None:
        """兼容已稳定的布局快照入口；正式流水线按三阶段逐帧确认。

        Args:
            frame_data: 至少一张底牌及非空合法手牌的已稳定快照。
        Raises:
            ValueError: 已经记牌、底牌/手牌为空，或手牌牌面数量非法。
        """
        hand = frame_data.get("player_hand", [])
        if (self.state == STARTED_RECORD_CARD or not frame_data.get("landlord_cards")
                or not self._is_valid_cards(hand)):
            raise ValueError("初始化需要底牌存在及非空合法手牌")
        self.reset()
        required = self._required_frames()
        for key in self.frame_caches:
            self.frame_caches[key] = [list(frame_data.get(key, [])) for _ in range(required)]
        self._bottom_visible = True
        self._bottom_start_frames = required
        self.on_game_started()
        self.state = HAS_STARTED
        self.on_start_recording()
        self.state = STARTED_RECORD_CARD

    def _is_valid_play(self, cards: Sequence[str]) -> bool:
        """只接受符合斗地主规则的合法牌型，过滤掉残缺检测与散牌底牌。

        Args:
            cards: 待校验的出牌牌点列表。
        Returns:
            合法牌型返回 True。
        """
        return is_valid_doudizhu_play(cards)

    def process_played_cards(self, zone_key: str, cards: list[str]) -> None:
        """对手出牌扣剩余，本家出牌只记录，不补扣或重扣。

        Args:
            zone_key: left、self 或 right。
            cards: 稳定确认的牌点列表。
        """
        if zone_key != "self":
            self._delete_played_cards(cards)
