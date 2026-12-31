# -*- coding: utf-8 -*-
"""配置标量设置与布局结构校验模块。

集中维护 ``LayoutConfig`` 类型定义、设置字段白名单映射及校验逻辑，
避免与持久化读写和全局运行时状态耦合在同一文件内。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import TypedDict


class _LayoutOptions(TypedDict, total=False):
    """兼容旧配置的可选布局字段。

    Attributes:
        mode: ``manual`` 使用矩形；``auto`` 只使用窗口标题。
    """

    mode: str


class LayoutConfig(_LayoutOptions):
    """可跨进程传递的布局配置。

    Attributes:
        window_title: 截图窗口标题。
        layout: 区域名到归一化矩形的映射。
        mode: 可选的 ``manual`` / ``auto`` 模式，缺省为 ``manual``。
    """

    window_title: str
    layout: dict[str, list[float]]


SETTING_FIELDS: dict[str, tuple[str, type]] = {
    "device_choice": ("DEVICE_CHOICE", str),
    "yolo_model_name": ("YOLO_MODEL_NAME", str),
    "yolo_confidence_threshold": ("YOLO_CONFIDENCE_THRESHOLD", float),
    "yolo_iou_threshold": ("YOLO_IOU_THRESHOLD", float),
    "reset_time": ("RESET_TIME", float),
    "frame_length": ("FRAME_LENGTH", int),
    "detect_interval_sec": ("DETECT_INTERVAL_SEC", float),
    "always_on_top": ("ALWAYS_ON_TOP", bool),
    "show_played_cards": ("SHOW_PLAYED_CARDS", bool),
    "panel_arrangement": ("PANEL_ARRANGEMENT", str),
    "opening_trigger": ("OPENING_TRIGGER", str),
    "debug_mode": ("DEBUG_MODE", bool),
    "show_current_screenshot": ("SHOW_CURRENT_SCREENSHOT", bool),
    "layout_reference_limit": ("LAYOUT_REFERENCE_LIMIT", int),
    "show_layout_status": ("SHOW_LAYOUT_STATUS", bool),
    "show_timing": ("SHOW_TIMING", bool),
    "skip_launcher": ("SKIP_LAUNCHER", bool),
    "packed_inference": ("PACKED_INFERENCE", bool),
    "full_diagnostics": ("FULL_DIAGNOSTICS", bool),
    "diagnostic_disk_gib": ("DIAGNOSTIC_DISK_GIB", float),
}


def validate_setting(key: str, value: object, *, cpu_only_build: bool = False) -> None:
    """校验可编辑标量设置。

    Args:
        key: YAML 配置键。
        value: 待保存值。
        cpu_only_build: 当前是否为纯 CPU 发布版本。

    Raises:
        TypeError: 值类型不符合定义。
        ValueError: 键未知、数值越界或名称为空。
    """
    if key not in SETTING_FIELDS:
        raise ValueError(f"未知设置: {key}")
    expected = SETTING_FIELDS[key][1]
    valid = type(value) is expected
    if expected is float:
        valid = type(value) in (float, int)
    if not valid:
        raise TypeError(f"{key} 必须是 {expected.__name__}")
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        if not isfinite(value) or value <= 0:
            raise ValueError(f"{key} 必须是有限正数")
        if key in ("yolo_confidence_threshold", "yolo_iou_threshold") and value > 1:
            raise ValueError(f"{key} 不能大于 1")
        if key == "diagnostic_disk_gib" and not 0.1 <= value <= 1024:
            raise ValueError("诊断磁盘额度必须在0.1至1024 GiB之间")
        if key == "diagnostic_disk_gib" and abs(value * 100 - round(value * 100)) > 1e-6:
            raise ValueError("诊断磁盘额度最多保留两位小数")
        if key == "layout_reference_limit" and not 5 <= value <= 15:
            raise ValueError("布局参考图保留张数必须在 5 到 15 之间")
    if isinstance(value, str) and not value.strip():
        raise ValueError(f"{key} 不能为空")
    if key == "device_choice" and value not in ("cpu", "cuda"):
        raise ValueError("设备必须是 cpu 或 cuda")
    if key == "device_choice" and cpu_only_build and value != "cpu":
        raise ValueError("当前是CPU版，使用GPU请下载CPU/GPU版")
    if key == "panel_arrangement" and value not in ("vertical", "horizontal"):
        raise ValueError("界面排列只能是 vertical 或 horizontal")
    if key == "opening_trigger" and value not in ("bottom_only", "hand_only"):
        raise ValueError("开局触发只能是 bottom_only 或 hand_only")


def validate_layout(
    value: object,
    layout_regions: Sequence[Mapping[str, str]],
) -> LayoutConfig:
    """校验并复制手动或自动斗地主布局。

    Args:
        value: 包含窗口标题、区域字典和可选 ``mode`` 的字典；``auto`` 允许空区域字典。
        layout_regions: 当前游戏要求的牌区定义列表。

    Returns:
        独立的、坐标已转换为浮点数的布局配置。

    Raises:
        TypeError: 标题、区域或坐标类型错误。
        ValueError: 标题为空、缺少牌区或矩形越界。
    """
    if not isinstance(value, Mapping):
        raise TypeError("布局必须是字典")
    title = value.get("window_title")
    regions = value.get("layout")
    if not isinstance(title, str) or not isinstance(regions, Mapping):
        raise TypeError("布局必须包含字符串窗口标题和区域字典")
    if not title.strip():
        raise ValueError("窗口标题不能为空")
    mode = value.get("mode", "manual")
    if not isinstance(mode, str):
        raise TypeError("布局模式必须是字符串")
    if mode not in ("manual", "auto"):
        raise ValueError("布局模式必须是 manual 或 auto")
    if mode == "auto":
        return {"window_title": title, "layout": {}, "mode": "auto"}
    normalized: dict[str, list[float]] = {}
    for region in layout_regions:
        key = region["key"]
        coords = regions.get(key)
        if not isinstance(coords, (tuple, list)) or len(coords) != 4:
            raise ValueError(f"区域 {key} 必须包含四个坐标")
        if any(type(x) not in (int, float) for x in coords):
            raise TypeError(f"区域 {key} 坐标必须是数字")
        box = [float(x) for x in coords]
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
            raise ValueError(f"区域 {key} 坐标必须在 0~1 内且矩形非空")
        normalized[key] = box
    return {"window_title": title, "layout": normalized}
