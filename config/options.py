# -*- coding: utf-8 -*-
"""设置界面下拉选项与展示文案的单一真源模块。

集中定义所有下拉项的 ``(值, 展示文案)`` 对应关系，供配置校验、
设置对话框与主窗口回调共用，避免选项在多处硬编码导致不同步。
"""

from __future__ import annotations

from collections.abc import Sequence

# 检测间隔（秒）
INTERVAL_ITEMS: tuple[tuple[float, str], ...] = (
    (0.1, "0.1秒"),
    (0.15, "0.15秒"),
    (0.2, "0.2秒"),
    (0.25, "0.25秒"),
    (0.3, "0.3秒"),
    (0.35, "0.35秒"),
    (0.4, "0.4秒"),
    (0.45, "0.45秒"),
    (0.5, "0.5秒"),
)
INTERVAL_VALUES: tuple[float, ...] = tuple(value for value, _ in INTERVAL_ITEMS)
INTERVAL_TEXT_OPTIONS: tuple[str, ...] = tuple(label for _, label in INTERVAL_ITEMS)

# 回合结束等待时长（秒）
RESET_TIME_ITEMS: tuple[tuple[float, str], ...] = (
    (2.0, "2.0秒"),
    (2.5, "2.5秒"),
    (3.0, "3.0秒"),
    (3.5, "3.5秒"),
    (4.0, "4.0秒"),
    (4.5, "4.5秒"),
    (5.0, "5.0秒"),
    (5.5, "5.5秒"),
    (6.0, "6.0秒"),
    (6.5, "6.5秒"),
    (7.0, "7.0秒"),
    (7.5, "7.5秒"),
    (8.0, "8.0秒"),
)
RESET_TIME_OPTIONS: tuple[float, ...] = tuple(value for value, _ in RESET_TIME_ITEMS)
RESET_TIME_TEXT_OPTIONS: tuple[str, ...] = tuple(label for _, label in RESET_TIME_ITEMS)

# 连续确认帧数
FRAME_LENGTH_ITEMS: tuple[tuple[int, str], ...] = (
    (1, "1"),
    (2, "2"),
    (3, "3"),
    (4, "4"),
    (5, "5"),
    (6, "6"),
)
FRAME_LENGTH_OPTIONS: tuple[int, ...] = tuple(value for value, _ in FRAME_LENGTH_ITEMS)
FRAME_LENGTH_TEXT_OPTIONS: tuple[str, ...] = tuple(label for _, label in FRAME_LENGTH_ITEMS)

# 识别置信度阈值
CONFIDENCE_ITEMS: tuple[tuple[float, str], ...] = (
    (0.4, "0.4"),
    (0.45, "0.45"),
    (0.5, "0.5"),
    (0.55, "0.55"),
    (0.6, "0.6"),
    (0.65, "0.65"),
    (0.7, "0.7"),
    (0.75, "0.75"),
    (0.8, "0.8"),
)
CONFIDENCE_OPTIONS: tuple[float, ...] = tuple(value for value, _ in CONFIDENCE_ITEMS)
CONFIDENCE_TEXT_OPTIONS: tuple[str, ...] = tuple(label for _, label in CONFIDENCE_ITEMS)

# 布局参考图最大保留张数（5～15 张、步长 2，保留默认值 10 张供精确回显）
LAYOUT_REFERENCE_LIMIT_ITEMS: tuple[tuple[int, str], ...] = (
    (5, "5张"),
    (7, "7张"),
    (9, "9张"),
    (10, "10张"),
    (11, "11张"),
    (13, "13张"),
    (15, "15张"),
)
LAYOUT_REFERENCE_LIMIT_OPTIONS: tuple[int, ...] = tuple(value for value, _ in LAYOUT_REFERENCE_LIMIT_ITEMS)
LAYOUT_REFERENCE_LIMIT_TEXT_OPTIONS: tuple[str, ...] = tuple(label for _, label in LAYOUT_REFERENCE_LIMIT_ITEMS)

# 开局触发方式
OPENING_TRIGGER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("bottom_only", "仅底牌"),
    ("hand_only", "仅手牌"),
)

# 界面排列方式
PANEL_ARRANGEMENT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("vertical", "上下排列"),
    ("horizontal", "左右排列"),
)

# 手动框选检测方式
MANUAL_INFERENCE_OPTIONS: tuple[tuple[bool, str], ...] = (
    (True, "拼图检测"),
    (False, "原图检测"),
)

# 推理设备
DEVICE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("cpu", "CPU"),
    ("cuda", "GPU"),
)


def nearest_numeric_index(values: Sequence[float | int], target: float | int) -> int:
    """在有序数值选项中查找最接近目标值的索引。

    Args:
        values: 非空数值选项序列。
        target: 待匹配的目标数值。

    Returns:
        距离目标值最近的下标。

    Raises:
        ValueError: ``values`` 为空。

    Examples:
        >>> nearest_numeric_index((0.4, 0.5, 0.6), 0.52)
        1
    """
    if not values:
        raise ValueError("数值选项序列不能为空")
    return min(range(len(values)), key=lambda idx: abs(float(values[idx]) - float(target)))
