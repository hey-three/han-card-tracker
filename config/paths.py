# -*- coding: utf-8 -*-
"""运行目录、冻结资源路径与模型目录扫描模块。

将与文件系统和 PyInstaller ``_internal`` 相关的路径解析逻辑从
``config/settings.py`` 剥离，保持职责单一。
"""

from __future__ import annotations

import os
import shutil
import sys


def resolve_base_dir(settings_file: str | None = None) -> str:
    """解析可写运行根目录（源码运行为仓库根，冻结运行为 EXE 同级目录）。

    Args:
        settings_file: 可选的 ``config/settings.py`` 路径，供隔离执行设置模块时按其位置推导根目录。

    Returns:
        可写目录绝对路径。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    anchor = settings_file if settings_file is not None else __file__
    return os.path.dirname(os.path.dirname(os.path.abspath(anchor)))


def looks_like_resource_root(base_dir: str) -> bool:
    """判断给定目录是否包含程序资源标志文件或目录。

    Args:
        base_dir: 待检查目录路径。

    Returns:
        至少存在一项典型资源路径时为 True。
    """
    expected_files = (
        ("yolo", "weights"),
        ("ui", "theme", "ui.qss"),
        ("config", "config.yaml"),
    )
    return any(os.path.exists(os.path.join(base_dir, *parts)) for parts in expected_files)


def resolve_resource_dir(base_dir: str) -> str:
    """解析只读资源根目录，兼容 PyInstaller 冻结后的 ``_internal`` 目录。

    Args:
        base_dir: 可写运行根目录。

    Returns:
        资源目录绝对路径。
    """
    if not getattr(sys, "frozen", False):
        return base_dir

    candidates: list[str] = []
    meipass_dir = getattr(sys, "_MEIPASS", None)
    if meipass_dir:
        candidates.append(meipass_dir)
    candidates.append(os.path.join(base_dir, "_internal"))
    candidates.append(base_dir)

    for candidate in candidates:
        if looks_like_resource_root(candidate):
            return candidate
    return base_dir


def scan_model_dirs(weights_dir: str) -> list[str]:
    """扫描权重目录下包含 ``best.pt`` 的子目录名并按字典序返回。

    使用 ``os.scandir`` 复用目录项属性，减少额外文件系统元数据查询。

    Args:
        weights_dir: 权重根目录路径（通常为 ``yolo/weights``）。

    Returns:
        有序模型目录名列表。
    """
    dirs: list[str] = []
    try:
        with os.scandir(weights_dir) as entries:
            for entry in entries:
                if entry.is_dir() and os.path.isfile(os.path.join(entry.path, "best.pt")):
                    dirs.append(entry.name)
    except OSError:
        return dirs
    dirs.sort()
    return dirs


def select_startup_model(model_name: str | None, weights_dir: str) -> str:
    """保留存在的已选模型，否则回退按目录名排序的首个本地权重。

    Args:
        model_name: 配置中保存的模型子目录名，``None`` 或空串表示未选择。
        weights_dir: 权重根目录路径。

    Returns:
        实际启动模型名；无可用权重时保留原值或空字符串。

    Raises:
        TypeError: ``model_name`` 不是字符串或 ``None``。
    """
    if model_name is not None and not isinstance(model_name, str):
        raise TypeError("模型名称必须是字符串或None")
    if model_name and os.path.isfile(os.path.join(weights_dir, model_name, "best.pt")):
        return model_name
    available = scan_model_dirs(weights_dir)
    if available:
        if model_name:
            print(f"[模型选择] 已保存的模型 {model_name} 不存在，自动使用 {available[0]}")
        return available[0]
    return model_name or ""


def resolve_model_path(model_name: str | None, weights_dir: str) -> str:
    """根据模型目录名解析 ``best.pt`` 完整路径。

    Args:
        model_name: 模型子目录名，``None`` 时取首个可用目录。
        weights_dir: 权重根目录路径。

    Returns:
        对应模型权重文件路径。
    """
    if model_name:
        return os.path.join(weights_dir, model_name, "best.pt")
    dirs = scan_model_dirs(weights_dir)
    if dirs:
        return os.path.join(weights_dir, dirs[0], "best.pt")
    return os.path.join(weights_dir, "default", "best.pt")


def ensure_runtime_config_exists(config_path: str, default_config_path: str) -> None:
    """冻结环境下首次运行时将包内默认配置复制到可写目录。

    Args:
        config_path: 可写目标配置文件路径。
        default_config_path: 包内只读默认配置文件路径。
    """
    if not getattr(sys, "frozen", False):
        return

    config_dir = os.path.dirname(config_path)
    os.makedirs(config_dir, exist_ok=True)
    if os.path.exists(config_path):
        return
    if os.path.exists(default_config_path):
        try:
            shutil.copy2(default_config_path, config_path)
            print(f"初始化配置文件: {config_path}")
        except Exception as exc:
            print(f"初始化配置文件失败: {exc}")
