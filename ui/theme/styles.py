# -*- coding: utf-8 -*-
"""样式加载与基础窗口尺寸常量模块。"""

from __future__ import annotations

import os

from PySide6.QtWidgets import QApplication

# 主窗口上下排列模式与默认预览窗共用的紧凑逻辑宽度。
COMPACT_WINDOW_WIDTH = 495


def _resolve_qss_path(qss_path: str) -> str:
    """将相对路径转换为基于当前样式模块目录的绝对路径。

    Args:
        qss_path: QSS 文件路径。

    Returns:
        解析后的绝对路径。
    """
    if os.path.isabs(qss_path):
        return qss_path
    base_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_dir, qss_path)


def load_qss(app: QApplication, qss_path: str) -> None:
    """加载 QSS 并应用到整个 QApplication。

    Args:
        app: Qt 应用实例。
        qss_path: QSS 文件路径（支持绝对路径或相对本目录路径）。
    """
    resolved = _resolve_qss_path(qss_path)
    if not os.path.exists(resolved):
        print(f"[QSS] File not found: {resolved}")
        return
    with open(resolved, "r", encoding="utf-8") as handle:
        app.setStyleSheet(handle.read())
