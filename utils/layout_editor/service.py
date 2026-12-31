# -*- coding: utf-8 -*-
"""布局编辑器辅助服务：枚举窗口、截图与读写配置管家中的命名布局。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import win32gui

from config import settings
from config.app_config import ConfigStore
from core.vision.screen_capture import ScreenCapture


def list_visible_window_titles() -> list[str]:
    """枚举当前系统所有可见且带标题的顶层窗口名称。

    Returns:
        去重排序后的窗口标题列表。
    """
    titles: list[str] = []

    def _enum_callback(hwnd: int, _extra: object) -> None:
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title:
                titles.append(title)

    win32gui.EnumWindows(_enum_callback, None)
    return sorted(set(titles))


def capture_window_by_title(window_title: str):
    """按窗口标题截取目标游戏窗口画面。

    Args:
        window_title: 目标窗口标题。

    Returns:
        捕获到的 PIL 图像对象或 ``None``。
    """
    cap = ScreenCapture(window_title)
    return cap.capture_window()


def get_layout_config(
    layout_name: str,
    *,
    config_store: ConfigStore | None = None,
) -> tuple[object, object] | None:
    """从配置管家中读取指定布局的窗口标题与区域映射。

    Args:
        layout_name: 已保存的布局名称。
        config_store: 可选配置管家；省略时读取默认配置管家。

    Returns:
        ``(window_title, layout)`` 二元组；布局不存在时返回 ``None``。
    """
    store = config_store if config_store is not None else settings.get_store()
    layout = store.current.window_layouts.get(layout_name)
    if not layout:
        return None
    return layout.get("window_title"), layout.get("layout")


def save_layout(
    layout_name: str,
    window_title: str,
    normalized_layout: Mapping[str, Sequence[float]],
    set_current: bool,
    *,
    config_store: ConfigStore | None = None,
) -> None:
    """校验并通过配置管家原子保存手动布局。

    Args:
        layout_name: 布局名称。
        window_title: 目标窗口标题。
        normalized_layout: 归一化五区字典。
        set_current: 是否设为当前活动布局。
        config_store: 可选配置管家；省略时使用默认配置管家。
    """
    store = config_store if config_store is not None else settings.get_store()
    store.save_window_layout(layout_name, window_title, normalized_layout, set_current=set_current)
