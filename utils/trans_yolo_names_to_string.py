"""将出牌记录中的业务牌点列表格式化为界面展示字符串。"""

from __future__ import annotations

from collections.abc import Sequence

from config.settings import BIG_JOKER_SHOWN, LITTLE_JOKER_SHOWN

_CARD_DISPLAY_MAP: dict[object, str] = {
    "小": LITTLE_JOKER_SHOWN,
    "大": BIG_JOKER_SHOWN,
}


def tool_trans(lst: Sequence[object]) -> str:
    """将单手牌点序列拼接为紧凑的界面展示文本，大小王映射为显示符号。

    Args:
        lst: 单手牌点序列。

    Returns:
        拼接后的单手牌展示文本。

    Examples:
        >>> tool_trans(['3', '4', '5'])
        '345'
    """
    return "".join(_CARD_DISPLAY_MAP.get(item, str(item)) for item in lst)


def trans_yolo_names_to_string(lst: Sequence[Sequence[object]]) -> str:
    """将多手出牌记录序列化为以固定空白分隔的界面历史字符串。

    Args:
        lst: 按出牌先后排列的多手牌序列。

    Returns:
        拼接后的完整出牌历史文本；输入为空时返回空字符串。
    """
    return "".join(f"{tool_trans(item)}     " for item in lst)
