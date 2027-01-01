"""三人斗地主无状态领域规则：牌组张数校验、合法出牌牌型判定、手牌超集差集与换局突变检测。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

import config.settings as settings

MAX_HAND_CARDS: int = 20
HAND_ANOMALY_NEW_CARDS_THRESHOLD: int = 4
_SEQUENCE_RANKS: tuple[str, ...] = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A")
_SEQUENCE_INDEX: dict[str, int] = {rank: idx for idx, rank in enumerate(_SEQUENCE_RANKS)}


def is_valid_doudizhu_cards(cards: Sequence[str], *, max_count: int | None = None) -> bool:
    """校验牌组非空、各牌点数量不超过单副牌上限且可选不超过总张数上限。

    Args:
        cards: 待校验的业务牌点序列。
        max_count: 可选的总张数上限（如单人手牌上限 20 张）；None 表示不限制总张数。

    Returns:
        非空、未超总张数上限且每种牌点计数均在单副斗地主上限内时返回 True。

    Raises:
        ValueError: max_count 非正整数。

    Examples:
        >>> is_valid_doudizhu_cards(['3', '4', '5'])
        True
        >>> is_valid_doudizhu_cards(['3', '3', '3', '3', '3'])
        False
    """
    if max_count is not None and max_count <= 0:
        raise ValueError("max_count 必须为正整数")
    if not cards:
        return False
    if max_count is not None and len(cards) > max_count:
        return False
    return all(0 < count <= settings.TOTAL_CARDS.get(rank, 0) for rank, count in Counter(cards).items())


def compute_hand_superset_diff(previous_hand: Sequence[str], current_hand: Sequence[str]) -> list[str]:
    """当已记录手牌为新识别手牌的真子集时，按新画面顺序提取新增差集牌点。

    例如初始手牌仅识别到 ``['3', '4', '5']``，后续稳定识别到
    ``['3', '4', '5', '6', '7', '8', '9', '10']``，返回新增的
    ``['6', '7', '8', '9', '10']``，避免对已扣除的 ``3, 4, 5`` 重复扣牌。
    若新牌组与原手牌相同、为原手牌子集（如出牌减少或局部遮挡）或存在牌点冲突，
    均返回空列表。

    Args:
        previous_hand: 本局已累计确认并扣除的手牌序列。
        current_hand: 当前连续帧稳定确认的新手牌序列。

    Returns:
        需要补充扣除的新增牌点列表（保留 current_hand 阅读顺序）；不满足真子集超集关系时为空列表。

    Examples:
        >>> compute_hand_superset_diff(['3', '4', '5'], ['3', '4', '5', '6', '7', '8', '9', '10'])
        ['6', '7', '8', '9', '10']
        >>> compute_hand_superset_diff(['3', '4', '5', '6'], ['3', '4', '5'])
        []
        >>> compute_hand_superset_diff(['3', '4', '5'], ['3', '4', '6', '7'])
        []
    """
    if not previous_hand or len(current_hand) <= len(previous_hand):
        return []
    prev_counter = Counter(previous_hand)
    curr_counter = Counter(current_hand)
    if prev_counter - curr_counter:
        return []
    remaining_prev = Counter(prev_counter)
    diff: list[str] = []
    for card in current_hand:
        if remaining_prev[card] > 0:
            remaining_prev[card] -= 1
        else:
            diff.append(card)
    return diff


def count_new_cards(
    reference: Sequence[str] | Mapping[str, int],
    current: Sequence[str] | Mapping[str, int],
) -> int:
    """计算当前牌组相对于参照牌组的新增异牌张数（多重集差集基数）。

    Args:
        reference: 参照牌组（牌点序列或牌点计数映射）。
        current: 当前牌组（牌点序列或牌点计数映射）。

    Returns:
        当前牌组中超出参照牌组各牌点计数的总张数。

    Examples:
        >>> count_new_cards(['3', '4', '5', '6', '7', '8'], ['10', '10', 'Q', 'K'])
        4
        >>> count_new_cards(['3', '4', '5', '6', '7'], ['3', '6', '7'])
        0
    """
    ref_counts = Counter(reference)
    curr_counts = Counter(current)
    return sum((curr_counts - ref_counts).values())


def build_hand_window_envelope(history: Sequence[Mapping[str, int]]) -> Counter[str]:
    """合并时间窗口内多次稳定手牌快照，按牌点取最大张数构成手牌包络。

    Args:
        history: 时间窗口内的手牌计数快照序列。

    Returns:
        各牌点在窗口内出现的最大张数 ``Counter``。

    Examples:
        >>> dict(build_hand_window_envelope([{'3': 2, '4': 1}, {'3': 1, '5': 1}]))
        {'3': 2, '4': 1, '5': 1}
    """
    envelope: Counter[str] = Counter()
    for snapshot in history:
        for rank, count in snapshot.items():
            if count > envelope[rank]:
                envelope[rank] = count
    return envelope


def is_hand_round_anomaly(
    previous_hand: Sequence[str],
    window_history: Sequence[Mapping[str, int]],
    current_hand: Sequence[str],
    *,
    threshold: int = HAND_ANOMALY_NEW_CARDS_THRESHOLD,
) -> bool:
    """两级回溯判断当前稳定手牌是否触发新一局异常突变。

    先与上一帧稳定手牌比较新增异牌张数；达到 ``threshold`` 时，再回溯比较
    过去 ``RESET_TIME`` 秒滑动时间窗的手牌包络。若相对时间窗包络的新增异牌仍
    达到 ``threshold``，说明并非短暂遮挡恢复，判定为新一局手牌突变。

    Args:
        previous_hand: 上一次稳定记录的本家手牌。
        window_history: 过去 ``RESET_TIME`` 秒内保留的稳定手牌计数快照。
        current_hand: 当前连续帧稳定确认的本家手牌。
        threshold: 判定换局突变的最小新增异牌张数，默认 4 张。

    Returns:
        确认属于新一局手牌突变时返回 True，遮挡恢复或正常出牌返回 False。

    Raises:
        ValueError: ``threshold`` 非正整数。

    Examples:
        >>> is_hand_round_anomaly(['3', '6', '7'], [Counter(['3', '4', '5', '6', '7', '8', '9'])], ['3', '4', '5', '6', '7', '8', '9'])
        False
        >>> is_hand_round_anomaly(['3', '4', '5', '6', '7', '8'], [Counter(['3', '4', '5', '6', '7', '8'])], ['10', '10', 'Q', 'K'])
        True
    """
    if threshold <= 0:
        raise ValueError("threshold 必须为正整数")
    if not previous_hand or not current_hand:
        return False
    prev_counts = Counter(previous_hand)
    curr_counts = Counter(current_hand)
    if sum((curr_counts - prev_counts).values()) < threshold:
        return False
    envelope = build_hand_window_envelope(window_history)
    for rank, count in prev_counts.items():
        if count > envelope[rank]:
            envelope[rank] = count
    return sum((curr_counts - envelope).values()) >= threshold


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
    if n == 0 or n > MAX_HAND_CARDS:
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
    triple_indices = sorted(
        _SEQUENCE_INDEX[rank] for rank, c in counts.items()
        if c >= 3 and rank in _SEQUENCE_INDEX
    )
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
