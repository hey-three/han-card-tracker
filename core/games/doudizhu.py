"""斗地主牌局状态跟踪器：支持“仅底牌”与“仅手牌（含真子集超集增量补扣）”两种开局触发模式。"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Sequence
from time import monotonic
import time

from config.app_config import AppConfig
import config.settings as settings
from config.settings import HAS_STARTED, STARTED_RECORD_CARD, WAIT_BEGIN
from core.games.base_tracker import BaseCardTracker
from core.games.doudizhu_rules import (
    HAND_ANOMALY_NEW_CARDS_THRESHOLD,
    MAX_HAND_CARDS,
    compute_hand_superset_diff,
    is_hand_round_anomaly,
    is_valid_doudizhu_cards,
    is_valid_doudizhu_play,
)

__all__ = ["DoudizhuTracker", "is_valid_doudizhu_play"]


class DoudizhuTracker(BaseCardTracker):
    """按配置切换“仅底牌”或“仅手牌”驱动斗地主生命周期与余牌统计。

    - 仅底牌（``bottom_only``）：等待期同时累计底牌帧数与本家手牌滑窗；底牌区连续
      ``FRAME_LENGTH`` 帧有牌进 ``HAS_STARTED``，若此时手牌滑窗已连续 ``FRAME_LENGTH`` 帧
      一致则同帧直接首扣进 ``STARTED_RECORD_CARD``（无需重新等满下一轮）。进入记牌阶段后
      不再依赖底牌区，仅凭本家手牌区连续为空达到门槛即结束本局并立即重置记牌器。
    - 仅手牌（``hand_only``）：全程不依赖底牌、亦不限制 17/20 张门槛；非空合法手牌连续
      ``FRAME_LENGTH`` 帧稳定即直接开局并扣除该手牌。本局记牌期间若后续稳定手牌为已扣手牌的
      真超集（如 ``345 → 345678910`` 或叫地主 17 张升为地主 20 张），仅补扣新增差集；
      本家手牌连续为空达到门槛后结束本局并立即重置记牌器。

    Attributes:
        awaiting_next_round: 上一局刚通过空区结束并重置，等待下一局确认开局。
        round_end_reason: 最近一次本局结束重置的原因说明。
        _initial_hand: 本局已确认并从剩余牌中扣除的本家手牌（仅手牌模式下随超集补全同步扩充）。
        _bottom_visible: 当前有效观测中底牌区是否至少有一张牌。
        _bottom_start_frames: 等待开局时连续有底牌的截图数，按 FRAME_LENGTH 确认。
        _empty_frames: 当前满足结束空区条件的连续截图数量。
        _empty_since: 当前空区序列的单调时钟起点。
        _hand_cleared_for_next_round: 换局等待时是否已观察到手牌清空。
    """

    def __init__(self, layout_name: str | None = None, *, config: AppConfig | None = None) -> None:
        """创建尚未开局的斗地主跟踪器。

        Args:
            layout_name: 当前布局名称。
            config: 可选的不可变运行时配置快照；省略时读取默认配置。
        """
        super().__init__(layout_name, config=config)
        self.awaiting_next_round = False
        self.round_rolled_over = False
        self.round_end_reason = ""
        self._initial_hand: list[str] = []
        self._last_stable_hand: list[str] = []
        self._hand_history: deque[tuple[float, Counter[str]]] = deque()
        self._bottom_visible = False
        self._bottom_start_frames = 0
        self._empty_frames = 0
        self._empty_since: float | None = None
        self._hand_cleared_for_next_round = True

    def _required_frames(self) -> int:
        """读取当前连续确认所需的最小帧数设置。

        Returns:
            不小于 1 的确认帧阈值。
        """
        return max(1, int(self._config.frame_length))

    def _is_hand_only_mode(self) -> bool:
        """判断当前是否处于“仅手牌”开局触发模式。

        Returns:
            配置为 ``hand_only`` 时返回 True，否则返回 False。
        """
        return self._config.opening_trigger == "hand_only"

    @staticmethod
    def _is_valid_cards(cards: Sequence[str], *, max_count: int | None = None) -> bool:
        """校验牌组非空且各牌点数量不超过单副斗地主上限。

        Args:
            cards: 待校验的业务牌点序列。
            max_count: 可选的总张数上限。

        Returns:
            非空且满足张数约束时为 True。
        """
        return is_valid_doudizhu_cards(cards, max_count=max_count)

    @property
    def hand_confirm_progress(self) -> int:
        """返回等待开局阶段当前非空合法手牌已连续一致的帧数，供状态栏反馈。

        Returns:
            连续一致的有效手牌帧数；无有效手牌时为 0。
        """
        cache = self.frame_caches.get("player_hand", [])
        if not cache or not cache[-1] or not self._is_valid_cards(cache[-1], max_count=MAX_HAND_CARDS):
            return 0
        signature = Counter(cache[-1])
        consecutive = 0
        for item in reversed(cache):
            if Counter(item) != signature:
                break
            consecutive += 1
        return consecutive

    def reset(self) -> None:
        """显式重置时立即清空显示和所有确认状态。"""
        super().reset()
        self.awaiting_next_round = False
        self.round_rolled_over = False
        self.round_end_reason = ""
        self._initial_hand = []
        self._last_stable_hand = []
        self._hand_history.clear()
        self._hand_cleared_for_next_round = True
        self.interrupt_observation()
        self.no_target_time = time.time()

    def begin_waiting(self, reason: str) -> None:
        """本局结束时直接重置记牌器余牌与出牌历史，进入下一局等待状态。

        Args:
            reason: 本局满足结束条件的原因说明。
        """
        had_empty_end = self._empty_frames > 0
        super().reset()
        self.state = WAIT_BEGIN
        self.awaiting_next_round = True
        self.round_rolled_over = False
        self.round_end_reason = reason
        self._initial_hand = []
        self._last_stable_hand = []
        self._hand_history.clear()
        self._hand_cleared_for_next_round = had_empty_end
        self.interrupt_observation()
        self.no_target_time = time.time()

    def _trim_hand_history(self, now: float) -> None:
        """从队头弹出早于 ``RESET_TIME`` 滑动窗口的过期手牌快照。

        Args:
            now: 当前单调时钟秒数。
        """
        cutoff = now - self._config.reset_time
        while self._hand_history and self._hand_history[0][0] < cutoff:
            self._hand_history.popleft()

    def _record_hand_snapshot(self, hand: Sequence[str], now: float | None = None) -> None:
        """记录本帧稳定手牌并按 ``RESET_TIME`` 裁剪滑动时间窗。

        Args:
            hand: 当前稳定确认的本家手牌。
            now: 可选单调时钟秒数；省略时自动读取。
        """
        ts = monotonic() if now is None else now
        self._trim_hand_history(ts)
        self._hand_history.append((ts, Counter(hand)))
        self._last_stable_hand = list(hand)

    def _recent_hand_snapshots(self, now: float) -> list[Counter[str]]:
        """返回过去 ``RESET_TIME`` 秒内留存的稳定手牌计数快照列表。

        Args:
            now: 当前单调时钟秒数。

        Returns:
            时间窗口内的稳定手牌计数列表。
        """
        self._trim_hand_history(now)
        return [counts for _, counts in self._hand_history]

    def _rollover_hand_only_round(self, new_hand: Sequence[str], reason: str, now: float) -> None:
        """仅手牌模式下触发手牌突变热切换：重置旧局并当帧直接扣除新稳定手牌。

        Args:
            new_hand: 已连续稳定确认的新一局手牌。
            reason: 触发热切换重开的原因说明。
            now: 当前单调时钟秒数。
        """
        super().reset()
        self.state = STARTED_RECORD_CARD
        self.awaiting_next_round = False
        self.round_rolled_over = True
        self.round_end_reason = reason
        self._bottom_visible = False
        self._bottom_start_frames = 0
        self._empty_frames = 0
        self._empty_since = None
        self._hand_cleared_for_next_round = False
        self.no_target_time = time.time()
        self._initial_hand = list(new_hand)
        self._delete_played_cards(self._initial_hand)
        self._last_stable_hand = list(new_hand)
        self._hand_history = deque([(now, Counter(new_hand))])
        self.frame_caches["player_hand"] = [list(new_hand) for _ in range(self._required_frames())]

    def interrupt_observation(self) -> None:
        """暂停或未知帧打断确认序列；保留当前牌局状态和显示。"""
        self._bottom_visible = False
        self._bottom_start_frames = 0
        self._empty_frames = 0
        self._empty_since = None
        for cache in self.frame_caches.values():
            cache.clear()

    def _advance_empty_end_timer(self, reason: str) -> None:
        """累计空区帧数与持续时长，达标后结束本局并直接重置记牌器。

        Args:
            reason: 触发内部结束时记录的原因文案。
        """
        required = self._required_frames()
        now = monotonic()
        if self._empty_since is None:
            self._empty_since = now
        self._empty_frames += 1
        if self._empty_frames >= required and now - self._empty_since >= self._config.reset_time:
            self.begin_waiting(reason)

    def observe_round_presence(self, present: bool | None, hand_present: bool | None = None) -> None:
        """每张截图仅调用一次，维护开局底牌计数及空区结束计时。

        - 记牌阶段（``STARTED_RECORD_CARD``）：两种触发模式均不再依赖底牌区，只由本家手牌区
          存在性驱动（手牌非空清零计时，手牌未知打断计时，手牌为空在 ``get_cards_number`` 完成
          当帧出牌记录后累计结束门槛）。
        - 仅手牌模式（``hand_only``）：全阶段不依赖底牌存在性。
        - 仅底牌模式（``bottom_only``）等待/已开局未首扣阶段：由底牌计数驱动开局，双空结束
          ``HAS_STARTED``。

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

        # 已进入记牌阶段或处于仅手牌模式：均不再依赖底牌存在性。
        if self.state == STARTED_RECORD_CARD or self._is_hand_only_mode():
            self._bottom_visible = bool(present)
            if self._is_hand_only_mode():
                self._bottom_start_frames = 0
            if hand_present is None:
                self.interrupt_observation()
                return
            if self.state == WAIT_BEGIN or hand_present:
                self._empty_frames, self._empty_since = 0, None
            return

        if present is None:
            self.interrupt_observation()
            return
        required = self._required_frames()
        self._bottom_visible = present
        if self.state == WAIT_BEGIN:
            self._bottom_start_frames = min(required, self._bottom_start_frames + 1) if present else 0
            self._empty_frames, self._empty_since = 0, None
            return

        # bottom_only 且处于 HAS_STARTED（底牌已开局、手牌尚未首次扣牌）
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
        self._advance_empty_end_timer(
            f"底牌区和本家手牌区连续至少 {self._config.reset_time:g} 秒且多帧无牌，本局已重置"
        )

    def get_cards_number(
        self, frame_data: dict[str, list[str]], yolo_ms: float,
        known_regions: set[str] | None = None,
    ) -> tuple[dict[str, int], dict[str, list[list[str]]], float]:
        """按当前开局触发模式与阶段驱动状态转换、手牌扣减及结束后重置。

        Args:
            frame_data: 当前各区域的业务牌点。
            yolo_ms: 本轮模型调用毫秒。
            known_regions: 明确已知区域集合；None 使用 frame_data 的键。

        Returns:
            剩余牌数、出牌历史和模型耗时；本局结束后立即重置为初始 54 张与空历史。
        """
        self._last_yolo_ms = yolo_ms
        self.round_rolled_over = False
        known = set(frame_data) if known_regions is None else known_regions
        bottom_present = bool(frame_data.get("landlord_cards")) if "landlord_cards" in known else None
        hand_present = bool(frame_data.get("player_hand")) if "player_hand" in known else None
        self.observe_round_presence(bottom_present, hand_present)

        # 1) 记牌阶段（仅底牌与仅手牌统一）：不再依赖底牌，只看本家手牌与三家出牌，手牌清空达标直接重置。
        if self.state == STARTED_RECORD_CARD:
            if hand_present is None:
                return self.remain_cards, self.show_cards, self._last_yolo_ms
            self.run_game(frame_data, yolo_ms, known)
            if not hand_present:
                self.frame_caches["player_hand"].clear()
                self._advance_empty_end_timer(
                    f"本家手牌区连续至少 {self._config.reset_time:g} 秒且多帧无牌，本局已重置"
                )
            return self.remain_cards, self.show_cards, self._last_yolo_ms

        # 2) 仅手牌等待开局阶段：不依赖底牌，非空合法手牌连续满帧即开局并扣牌。
        if self._is_hand_only_mode():
            if hand_present is None:
                return self.remain_cards, self.show_cards, self._last_yolo_ms
            if not hand_present:
                for cache in self.frame_caches.values():
                    cache.clear()
                return self.remain_cards, self.show_cards, self._last_yolo_ms
            self.run_game(frame_data, yolo_ms, known)
            return self.remain_cards, self.show_cards, self._last_yolo_ms

        # 3) 仅底牌等待/已开局未首扣阶段：同步累计底牌帧与手牌滑窗，底牌达标瞬间若前 FRAME_LENGTH 帧手牌一致则同帧首扣。
        if bottom_present is None:
            return self.remain_cards, self.show_cards, self._last_yolo_ms
        if self.state == HAS_STARTED:
            if hand_present is not None:
                self.run_game(frame_data, yolo_ms, known)
            return self.remain_cards, self.show_cards, self._last_yolo_ms

        if not any(frame_data.get(key) for key in known):
            for cache in self.frame_caches.values():
                cache.clear()
            return self.remain_cards, self.show_cards, self._last_yolo_ms

        self.run_game(frame_data, yolo_ms, known)
        return self.remain_cards, self.show_cards, self._last_yolo_ms

    def _get_validity_region(self) -> str:
        """返回传统调用下的默认有效区域键名。"""
        return "player_hand" if (self._is_hand_only_mode() or self.state == STARTED_RECORD_CARD) else "landlord_cards"

    def _has_stable_valid_hand(self, *, limit_hand_size: bool = False) -> bool:
        """判断本家手牌缓存是否已连续满 FRAME_LENGTH 帧一致且牌面合法。

        Args:
            limit_hand_size: 为 True 时同时校验手牌总张数不超过单人手牌上限 20 张。

        Returns:
            手牌稳定且合法时为 True。
        """
        cache = self.frame_caches.get("player_hand", [])
        if not cache or not cache[-1] or not self._check_card(cache):
            return False
        max_count = MAX_HAND_CARDS if limit_hand_size else None
        return self._is_valid_cards(cache[-1], max_count=max_count)

    def should_start_game(self) -> bool:
        """按 OPENING_TRIGGER 判断满足“仅底牌”或“仅手牌”开局条件。"""
        if self._is_hand_only_mode():
            return self._hand_cleared_for_next_round and self._has_stable_valid_hand(limit_hand_size=True)
        return self._bottom_visible and self._bottom_start_frames >= self._required_frames()

    def should_start_recording(self) -> bool:
        """判断非空合法手牌是否已稳定满 FRAME_LENGTH 帧可进入首扣记牌。"""
        return self._has_stable_valid_hand(limit_hand_size=self._is_hand_only_mode())

    def on_game_started(self) -> None:
        """确认新局开始时重置牌账与出牌历史，保留当帧及先前滑窗缓存供同帧首扣复用。"""
        self.remain_cards = settings.TOTAL_CARDS.copy()
        self.show_cards = {z["key"]: [] for z in settings.PLAYED_ZONES}
        self.has_found_empty = {z["key"]: False for z in settings.PLAYED_ZONES}
        self.has_seen_empty_frame = {z["key"]: False for z in settings.PLAYED_ZONES}
        self._initial_hand = []
        self.awaiting_next_round = False
        self.round_end_reason = ""

    def on_start_recording(self) -> None:
        """开局首次稳定确认手牌时直接从剩余牌中扣除并初始化滑动时间窗。"""
        self._initial_hand = list(self.frame_caches["player_hand"][-1])
        self._delete_played_cards(self._initial_hand)
        self._last_stable_hand = list(self._initial_hand)
        self._hand_history = deque([(monotonic(), Counter(self._initial_hand))])

    def on_recording_frame(self) -> None:
        """记牌阶段处理仅手牌真超集增量补扣及纯手牌滑动时间窗换局突变热切换。"""
        if not self._has_stable_valid_hand(limit_hand_size=True):
            return
        current_hand = self.frame_caches["player_hand"][-1]
        now = monotonic()
        if self._is_hand_only_mode():
            diff = compute_hand_superset_diff(self._initial_hand, current_hand)
            if diff:
                no_opponent_play = not any(self.show_cards[zone] for zone in ("left", "right"))
                small_expansion = len(diff) < HAND_ANOMALY_NEW_CARDS_THRESHOLD
                diff_counts = Counter(diff)
                if (no_opponent_play or small_expansion) and all(
                    self.remain_cards.get(rank, 0) >= count for rank, count in diff_counts.items()
                ):
                    self._delete_played_cards(diff)
                    self._initial_hand = list(current_hand)
                    self._record_hand_snapshot(current_hand, now)
                    return
        recent_window = self._recent_hand_snapshots(now)
        if is_hand_round_anomaly(self._last_stable_hand, recent_window, current_hand):
            reason = (
                f"本家手牌相对近 {self._config.reset_time:g} 秒记录新增至少 "
                f"{HAND_ANOMALY_NEW_CARDS_THRESHOLD} 张异牌，判定新一局"
            )
            if self._is_hand_only_mode():
                self._rollover_hand_only_round(current_hand, reason, now)
            else:
                self.begin_waiting(reason)
                self.round_rolled_over = True
            return
        self._record_hand_snapshot(current_hand, now)

    def initialize_from_layout(self, frame_data: dict[str, list[str]]) -> None:
        """兼容已稳定的布局快照入口；正式流水线按逐帧确认推进。

        Args:
            frame_data: 包含有效开局条件及非空合法手牌的稳定快照。

        Raises:
            ValueError: 已经在记牌、缺少必需开局牌面或手牌牌点数量非法。
        """
        hand = frame_data.get("player_hand", [])
        need_bottom = not self._is_hand_only_mode()
        if (self.state == STARTED_RECORD_CARD
                or (need_bottom and not frame_data.get("landlord_cards"))
                or not self._is_valid_cards(hand)):
            raise ValueError("初始化需要满足开局条件及非空合法手牌")
        self.reset()
        required = self._required_frames()
        for key in self.frame_caches:
            self.frame_caches[key] = [list(frame_data.get(key, [])) for _ in range(required)]
        self._bottom_visible = bool(frame_data.get("landlord_cards"))
        self._bottom_start_frames = required if self._bottom_visible else 0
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
