# -*- coding: utf-8 -*-
"""应用静态常量、路径解析与默认 ``ConfigStore`` 入口模块。

所有运行期可变用户偏好已收拢至 ``config.app_config.AppConfig`` 与
``config.app_config.ConfigStore``，本模块仅保留：
- 静态目录路径与游戏规则常量（不可变领域数据）；
- 进程级默认 ``ConfigStore`` 访问入口 ``get_store()`` / ``get_config()``；
- 常用选项常量与布局校验辅助的便捷导出。
"""

from __future__ import annotations

from collections.abc import Mapping
import os
import sys

import yaml

from config.app_config import AppConfig, ConfigStore, PLACEHOLDER_LAYOUT_NAME
from config.options import (
    CONFIDENCE_ITEMS,
    CONFIDENCE_OPTIONS,
    CONFIDENCE_TEXT_OPTIONS,
    DEVICE_OPTIONS,
    FRAME_LENGTH_ITEMS,
    FRAME_LENGTH_OPTIONS,
    FRAME_LENGTH_TEXT_OPTIONS,
    INTERVAL_ITEMS,
    INTERVAL_TEXT_OPTIONS,
    INTERVAL_VALUES,
    LAYOUT_REFERENCE_LIMIT_ITEMS,
    LAYOUT_REFERENCE_LIMIT_OPTIONS,
    LAYOUT_REFERENCE_LIMIT_TEXT_OPTIONS,
    MANUAL_INFERENCE_OPTIONS,
    OPENING_TRIGGER_OPTIONS,
    PANEL_ARRANGEMENT_OPTIONS,
    RESET_TIME_ITEMS,
    RESET_TIME_OPTIONS,
    RESET_TIME_TEXT_OPTIONS,
    nearest_numeric_index,
)
from config.paths import (
    ensure_runtime_config_exists,
    looks_like_resource_root as _looks_like_resource_root,
    resolve_base_dir,
    resolve_model_path,
    resolve_resource_dir,
    scan_model_dirs,
    select_startup_model,
)
from config.validation import LayoutConfig, validate_layout as _validate_layout_with_regions

CPU_ONLY_BUILD = bool(getattr(sys, "_han_cpu_only", False))

# ==================== 静态路径常量 ====================
BASE_DIR = resolve_base_dir(__file__)


def _resolve_resource_dir() -> str:
    """解析只读资源根目录（兼容冻结环境 ``_internal`` 与单测目录切换）。"""
    return resolve_resource_dir(BASE_DIR)


RESOURCE_DIR = _resolve_resource_dir()
CONFIG_PATH = os.path.join(BASE_DIR, "config", "config.yaml")
DEFAULT_CONFIG_PATH = os.path.join(RESOURCE_DIR, "config", "config.yaml")
YOLO_WEIGHTS_DIR = os.path.join(RESOURCE_DIR, "yolo", "weights")
QSS_PATH = os.path.join(RESOURCE_DIR, "ui", "theme", "ui.qss")
GAMES_DIR = os.path.join(RESOURCE_DIR, "config", "games")

ensure_runtime_config_exists(CONFIG_PATH, DEFAULT_CONFIG_PATH)

# ==================== 静态游戏领域常量 ====================
GAME_NAME = "doudizhu"

# 牌局三阶段状态机常量
WAIT_BEGIN = 0
HAS_STARTED = 1
STARTED_RECORD_CARD = 2

# 大小王出牌历史显示字符
LITTLE_JOKER_SHOWN = "🃟"
BIG_JOKER_SHOWN = "🃏"

# YOLO 模型类别名到斗地主业务牌点的固定映射
YOLO_TO_CARD_MAPPING: dict[str, str] = {
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "J": "J",
    "Q": "Q",
    "K": "K",
    "A": "A",
    "joker": "小",
    "JOKER": "大",
}


def _load_game_config(game_name: str) -> dict[str, object]:
    """加载指定游戏的静态规则 YAML 配置，缺失时回退内置斗地主定义。

    Args:
        game_name: 游戏标识名称（对应 ``config/games/<name>.yaml``）。

    Returns:
        静态游戏规则字典。
    """
    path = os.path.join(GAMES_DIR, f"{game_name}.yaml")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                loaded = yaml.safe_load(handle)
                if isinstance(loaded, dict):
                    return loaded
        except Exception as exc:
            print(f"加载游戏配置失败: {exc}")
    return {
        "game_name": "斗地主",
        "total_cards": {
            "3": 4, "4": 4, "5": 4, "6": 4, "7": 4, "8": 4, "9": 4, "10": 4,
            "J": 4, "Q": 4, "K": 4, "A": 4, "2": 4, "小": 1, "大": 1,
        },
        "played_zones": [
            {"key": "left", "label": "上家", "region": "opponent_left"},
            {"key": "self", "label": "本家", "region": "player_played"},
            {"key": "right", "label": "下家", "region": "opponent_right"},
        ],
        "layout_regions": [
            {"key": "player_hand", "label": "玩家手牌"},
            {"key": "player_played", "label": "本家出牌"},
            {"key": "opponent_left", "label": "上家出牌"},
            {"key": "opponent_right", "label": "下家出牌"},
            {"key": "landlord_cards", "label": "地主底牌"},
        ],
    }


GAME_CONFIG = _load_game_config(GAME_NAME)
TOTAL_CARDS: dict[str, int] = dict(GAME_CONFIG["total_cards"])  # type: ignore[arg-type]
PLAYED_ZONES: list[dict[str, str]] = list(GAME_CONFIG["played_zones"])  # type: ignore[arg-type]
LAYOUT_REGIONS: list[dict[str, str]] = list(GAME_CONFIG["layout_regions"])  # type: ignore[arg-type]


def validate_layout(value: object) -> LayoutConfig:
    """使用当前斗地主五区定义校验并规范化布局字典。

    Args:
        value: 待校验的原始布局字典。

    Returns:
        独立的 ``LayoutConfig``。
    """
    return _validate_layout_with_regions(value, LAYOUT_REGIONS)


def create_file_store(
    config_path: str | None = None,
    *,
    default_config_path: str | None = None,
    weights_dir: str | None = None,
    cpu_only_build: bool | None = None,
) -> ConfigStore:
    """创建绑定指定配置文件路径的 ``ConfigStore``（便于隔离测试与多环境注入）。

    Args:
        config_path: 配置文件路径，省略时使用默认 ``CONFIG_PATH``。
        default_config_path: 打包默认配置路径。
        weights_dir: 模型权重目录，省略时使用 ``YOLO_WEIGHTS_DIR``。
        cpu_only_build: 是否 CPU-only 构建，省略时使用 ``CPU_ONLY_BUILD``。

    Returns:
        独立的 ``ConfigStore`` 实例。
    """
    return ConfigStore.from_file(
        config_path or CONFIG_PATH,
        default_config_path=default_config_path if default_config_path is not None else DEFAULT_CONFIG_PATH,
        weights_dir=weights_dir or YOLO_WEIGHTS_DIR,
        layout_regions=LAYOUT_REGIONS,
        cpu_only_build=CPU_ONLY_BUILD if cpu_only_build is None else cpu_only_build,
    )


def create_memory_store(
    config: AppConfig | None = None,
    *,
    weights_dir: str | None = None,
    cpu_only_build: bool | None = None,
) -> ConfigStore:
    """创建纯内存 ``ConfigStore``（不写盘，适合单元测试与隔离场景）。

    Args:
        config: 初始不可变 ``AppConfig`` 快照。
        weights_dir: 模型权重目录，省略时使用 ``YOLO_WEIGHTS_DIR``。
        cpu_only_build: 是否 CPU-only 构建，省略时使用 ``CPU_ONLY_BUILD``。

    Returns:
        纯内存 ``ConfigStore`` 实例。
    """
    return ConfigStore.from_memory(
        config,
        weights_dir=weights_dir or YOLO_WEIGHTS_DIR,
        layout_regions=LAYOUT_REGIONS,
        cpu_only_build=CPU_ONLY_BUILD if cpu_only_build is None else cpu_only_build,
    )


def create_runtime_store(
    snapshot: Mapping[str, object],
    *,
    weights_dir: str | None = None,
    cpu_only_build: bool | None = None,
) -> ConfigStore:
    """根据跨进程快照创建推理子进程专属的内存 ``ConfigStore``。

    Args:
        snapshot: 主进程传入的运行时配置快照字典。
        weights_dir: 模型权重目录，省略时使用 ``YOLO_WEIGHTS_DIR``。
        cpu_only_build: 是否 CPU-only 构建，省略时使用 ``CPU_ONLY_BUILD``。

    Returns:
        隔离的纯内存 ``ConfigStore`` 实例。
    """
    return ConfigStore.from_runtime_snapshot(
        snapshot,
        weights_dir=weights_dir or YOLO_WEIGHTS_DIR,
        layout_regions=LAYOUT_REGIONS,
        cpu_only_build=CPU_ONLY_BUILD if cpu_only_build is None else cpu_only_build,
    )


# 进程级默认配置管家（由 main.py 获取并显式注入给 UI 与 Worker）
_DEFAULT_STORE: ConfigStore = create_file_store()


def get_store() -> ConfigStore:
    """返回当前进程的默认 ``ConfigStore`` 实例。"""
    return _DEFAULT_STORE


def get_config() -> AppConfig:
    """返回当前进程默认 ``ConfigStore`` 中的最新只读 ``AppConfig`` 快照。"""
    return _DEFAULT_STORE.current
