"""三人斗地主无状态领域规则：牌组张数校验、合法出牌牌型判定与手牌真子集增量差集计算。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

import config.settings as settings

MAX_HAND_CARDS: int = 20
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
