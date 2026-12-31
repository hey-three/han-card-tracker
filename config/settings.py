import os
import sys
import yaml
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import cast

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
from config.store import read_config, write_config
from config.validation import (
    SETTING_FIELDS as _SETTING_FIELDS,
    LayoutConfig,
    validate_layout as _validate_layout_with_regions,
    validate_setting as _validate_setting_value,
)

CPU_ONLY_BUILD = bool(getattr(sys, '_han_cpu_only', False))

# ==================== 路径配置 ====================
# BASE_DIR: 可写运行目录（用于持久化配置/调试输出）
# RESOURCE_DIR: 资源读取目录（兼容 PyInstaller 的 _internal 布局）
BASE_DIR = resolve_base_dir(__file__)


def _resolve_resource_dir() -> str:
    """兼容导出：解析资源目录（支持单测对 BASE_DIR 的补丁）。"""
    return resolve_resource_dir(BASE_DIR)


RESOURCE_DIR = _resolve_resource_dir()
CONFIG_PATH = os.path.join(BASE_DIR, 'config', 'config.yaml')
DEFAULT_CONFIG_PATH = os.path.join(RESOURCE_DIR, 'config', 'config.yaml')
YOLO_WEIGHTS_DIR = os.path.join(RESOURCE_DIR, 'yolo', 'weights')
QSS_PATH = os.path.join(RESOURCE_DIR, 'ui', 'theme', 'ui.qss')
GAMES_DIR = os.path.join(RESOURCE_DIR, 'config', 'games')


def _scan_model_dirs() -> list[str]:
    """扫描当前权重目录下的模型子目录列表。"""
    return scan_model_dirs(YOLO_WEIGHTS_DIR)


def _select_startup_model(model_name: str | None) -> str:
    """保留存在的已选模型，否则使用按目录名排序的首个本地权重。

    Args:
        model_name: 配置中保存的模型子目录名，None或空字符串表示未选择。

    Returns:
        实际启动模型名；无可选权重时保留原名称或空字符串。

    Raises:
        TypeError: 模型名称不是字符串或None。
    """
    return select_startup_model(model_name, YOLO_WEIGHTS_DIR)


def _resolve_model_path(model_name: str | None) -> str:
    """根据模型名称解析 best.pt 的完整路径。

    Args:
        model_name: 模型子目录名，None 时使用第一个可用子目录。

    Returns:
        对应模型权重文件路径。
    """
    return resolve_model_path(model_name, YOLO_WEIGHTS_DIR)


def _load_game_config(game_name: str) -> dict:
    """加载指定游戏的配置文件。

    Args:
        game_name: 游戏名称（对应 config/games/ 下的 YAML 文件名）。

    Returns:
        dict: 游戏配置字典。加载失败时返回斗地主默认配置。
    """
    path = os.path.join(GAMES_DIR, f'{game_name}.yaml')
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f) or {}
        except Exception as e:
            print(f"加载游戏配置失败: {e}")
    # Fallback: 内置斗地主默认配置
    return {
        'game_name': '斗地主',
        'total_cards': {
            '3': 4, '4': 4, '5': 4, '6': 4, '7': 4, '8': 4, '9': 4, '10': 4,
            'J': 4, 'Q': 4, 'K': 4, 'A': 4, '2': 4, '小': 1, '大': 1,
        },
        'played_zones': [
            {'key': 'left', 'label': '上家', 'region': 'opponent_left'},
            {'key': 'self', 'label': '本家', 'region': 'player_played'},
            {'key': 'right', 'label': '下家', 'region': 'opponent_right'},
        ],
        'layout_regions': [
            {'key': 'player_hand', 'label': '玩家手牌'},
            {'key': 'player_played', 'label': '本家出牌'},
            {'key': 'opponent_left', 'label': '上家出牌'},
            {'key': 'opponent_right', 'label': '下家出牌'},
            {'key': 'landlord_cards', 'label': '地主底牌'},
        ],
    }


def _ensure_runtime_config_exists() -> None:
    """冻结环境下：首次运行时将打包内配置复制到可写目录。"""
    ensure_runtime_config_exists(CONFIG_PATH, DEFAULT_CONFIG_PATH)


_ensure_runtime_config_exists()

# 加载配置文件
def load_config() -> dict[str, object]:
    """加载运行配置，空文件或损坏格式回退内置默认字典而不覆盖磁盘。

    Returns:
        可用于初始化运行时常量的配置字典。
    """
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f)
        if not isinstance(config, dict):
            raise ValueError(f"配置文件不是有效的键值字典: {CONFIG_PATH}")
        return config
    except Exception as e:
        print(f"加载配置文件失败: {e}")
        if DEFAULT_CONFIG_PATH != CONFIG_PATH:
            try:
                with open(DEFAULT_CONFIG_PATH, 'r', encoding='utf-8') as f:
                    config = yaml.safe_load(f)
                if not isinstance(config, dict):
                    raise ValueError(f"默认配置文件不是有效的键值字典: {DEFAULT_CONFIG_PATH}")
                print(f"已从打包资源读取默认配置: {DEFAULT_CONFIG_PATH}")
                return config
            except Exception as e2:
                print(f"加载打包内默认配置失败: {e2}")
        # 返回默认配置作为 fallback
        return {
            'reset_time': 3.5,
            'detect_interval_sec': 0.2,
            'little_joker_shown': "🃟",
            'big_joker_shown': "🃏",
            'yolo_confidence_threshold': 0.6,
            'yolo_iou_threshold': 0.45,
            'yolo_to_card_mapping': {
                'two': '2',
                'three': '3',
                'four': '4',
                'five': '5',
                'six': '6',
                'seven': '7',
                'eight': '8',
                'nine': '9',
                'ten': '10',
                'J': 'J',
                'Q': 'Q',
                'K': 'K',
                'A': 'A',
                'joker': '小',
                'JOKER': '大'
            },
            'window_layouts': {
                "JJ斗地主": {
                    "window_title": "JJ斗地主",
                    "layout": {
                        'player_hand': (0.04, 0.70, 0.96, 0.85),
                        "player_played": (0.04, 0.50, 0.96, 0.6),
                        'opponent_left': (0.20, 0.32, 0.455, 0.49),
                        'opponent_right': (0.46, 0.32, 0.80, 0.49),
                        'landlord_cards': (0.35, 0.08, 0.45, 0.15),
                    }
                }
            },
            'frame_length': 3,
            'device_choice': 'cuda',
            'debug_mode': True
        }

# 加载配置
config = load_config()

# 当前程序仅支持斗地主，游戏标识是内部实现常量，不作为用户设置项。
GAME_NAME = 'doudizhu'
GAME_CONFIG = _load_game_config(GAME_NAME)
PLAYED_ZONES = GAME_CONFIG.get('played_zones', [
    {'key': 'left', 'label': '上家', 'region': 'opponent_left'},
    {'key': 'self', 'label': '本家', 'region': 'player_played'},
    {'key': 'right', 'label': '下家', 'region': 'opponent_right'},
])
LAYOUT_REGIONS = GAME_CONFIG.get('layout_regions', [
    {'key': 'player_hand', 'label': '玩家手牌'},
    {'key': 'player_played', 'label': '本家出牌'},
    {'key': 'opponent_left', 'label': '上家出牌'},
    {'key': 'opponent_right', 'label': '下家出牌'},
    {'key': 'landlord_cards', 'label': '地主底牌'},
])

# ==================== YOLO 模型选择 ====================
YOLO_MODEL_NAME = _select_startup_model(config.get('yolo_model_name'))
YOLO_MODEL_PATH = _resolve_model_path(YOLO_MODEL_NAME)

# ==================== 基本配置 ====================
RESET_TIME = config.get('reset_time', 3.5)    # 底牌与本家手牌区同时连续无牌的结束时长
DETECT_INTERVAL_SEC = config.get('detect_interval_sec', 0.2)  # 检测间隔秒数

# 大小王玩家出牌显示字符
LITTLE_JOKER_SHOWN = config.get('little_joker_shown', "🃟")
BIG_JOKER_SHOWN = config.get('big_joker_shown', "🃏")

# ==================== YOLO模型配置 ====================
YOLO_CONFIDENCE_THRESHOLD = config.get('yolo_confidence_threshold', 0.6)  # YOLO 置信度阈值
YOLO_IOU_THRESHOLD = config.get('yolo_iou_threshold', 0.45)

# ==================== YOLO类别映射配置 ====================
# 统一从 config.yaml 加载，不同游戏共用同一套 YOLO 映射
YOLO_TO_CARD_MAPPING = config.get('yolo_to_card_mapping', {
    'two': '2',
    'three': '3',
    'four': '4',
    'five': '5',
    'six': '6',
    'seven': '7',
    'eight': '8',
    'nine': '9',
    'ten': '10',
    'J': 'J',
    'Q': 'Q',
    'K': 'K',
    'A': 'A',
    'joker': '小',
    'JOKER': '大'
})

# ==================== 窗口和布局配置 ====================
# 预设的不同软件窗口和布局配置
# 结构: {配置名称: {"window_title": "窗口标题", "layout": {区域配置}}}
WINDOW_LAYOUTS = config.get('window_layouts', {
    "JJ斗地主": {
        "window_title": "JJ斗地主",
        "layout": {
            'player_hand': (0.04, 0.70, 0.96, 0.85),
            "player_played": (0.04, 0.50, 0.96, 0.6),
            'opponent_left': (0.20, 0.32, 0.455, 0.49),
            'opponent_right': (0.46, 0.32, 0.80, 0.49),
            'landlord_cards': (0.35, 0.08, 0.45, 0.15),
        }
    }
})

# 当前选择的布局名称，优先从配置文件读取，如不存在则取WINDOW_LAYOUTS的第一个key
try:
    _available = list(WINDOW_LAYOUTS.keys())
    if _available:
        CURRENT_LAYOUT = config.get('current_layout', _available[0])
    else:
        CURRENT_LAYOUT = None
except Exception:
    CURRENT_LAYOUT = None

# 连续多少帧检测相同内容算作正确截取
FRAME_LENGTH = config.get('frame_length', 3)


DEBUG_MODE = config.get('debug_mode', True)

# 是否将当前窗口截图实时传回主界面预览
SHOW_CURRENT_SCREENSHOT = config.get('show_current_screenshot', False)
LAYOUT_REFERENCE_LIMIT = config.get('layout_reference_limit', 10)
if type(LAYOUT_REFERENCE_LIMIT) is not int:
    raise TypeError('layout_reference_limit 必须是 int')
if not 5 <= LAYOUT_REFERENCE_LIMIT <= 15:
    raise ValueError('layout_reference_limit 必须在 5 到 15 之间')
FULL_DIAGNOSTICS = config.get('full_diagnostics', False)
DIAGNOSTIC_DISK_GIB = config.get('diagnostic_disk_gib', 1.0)

# 仅控制正常识别时的布局提示；故障及恢复入口始终显示。
SHOW_LAYOUT_STATUS = config.get('show_layout_status', True)

# 是否在标题栏显示推理耗时和整轮耗时
SHOW_TIMING = config.get('show_timing', True)

# 启动时是否跳过配置大厅直接进入记牌器（若尚无有效布局仍强制进入大厅引导）
SKIP_LAUNCHER = bool(config.get('skip_launcher', False))

# 默认打包占位布局名（无真实框选目标，不视为已完成首次配置）
PLACEHOLDER_LAYOUT_NAME = "请新建布局"

# 保护拼图仍需真实牌局验证，旧配置默认沿用整图识别。
PACKED_INFERENCE = config.get('packed_inference', True)  # 手动布局检测方式；自动布局始终整图

# ==================== 设备选择配置 ====================
# 设备选择选项: "cpu" (使用CPU), "cuda" (使用GPU)
DEVICE_CHOICE = 'cpu' if CPU_ONLY_BUILD else config.get('device_choice', 'cuda')

# ==================== 窗口显示配置 ====================
# 是否显示在最上层
ALWAYS_ON_TOP = config.get('always_on_top', False)

# 是否显示玩家所出的牌
SHOW_PLAYED_CARDS = config.get('show_played_cards', True)

# 仅控制记牌器两块内容的排列，不是游戏检测布局。
PANEL_ARRANGEMENT = config.get('panel_arrangement', 'vertical')
if not isinstance(PANEL_ARRANGEMENT, str):
    raise TypeError('panel_arrangement 必须是字符串')
if PANEL_ARRANGEMENT not in ('vertical', 'horizontal'):
    raise ValueError('panel_arrangement 必须是 vertical 或 horizontal')

# 开局触发方式：bottom_only（仅底牌，默认）或 hand_only（仅手牌）；旧配置 bottom_or_hand 启动时平滑兼容为 hand_only。
_raw_opening_trigger = config.get('opening_trigger', 'bottom_only')
if not isinstance(_raw_opening_trigger, str):
    raise TypeError('opening_trigger 必须是字符串')
if _raw_opening_trigger == 'bottom_or_hand':
    _raw_opening_trigger = 'hand_only'
if _raw_opening_trigger not in ('bottom_only', 'hand_only'):
    raise ValueError('opening_trigger 必须是 bottom_only 或 hand_only')
OPENING_TRIGGER = _raw_opening_trigger


def _validate_setting(key: str, value: object) -> None:
    """校验可编辑标量设置（自动读取当前 CPU_ONLY_BUILD 标志）。

    Args:
        key: YAML 配置键。
        value: 待保存值。

    Raises:
        TypeError: 值类型不符合定义。
        ValueError: 键未知、数值越界或名称为空。
    """
    _validate_setting_value(key, value, cpu_only_build=CPU_ONLY_BUILD)


def diagnostic_disk_bytes() -> int:
    """校验并换算用户磁盘额度，旧配置缺省1GiB。

    Returns:
        可用于诊断文件总配额的字节数，不预分配硬盘。

    Raises:
        TypeError: 配置不是数值。
        ValueError: 非有限值或超出允许范围。
    """
    _validate_setting('diagnostic_disk_gib', DIAGNOSTIC_DISK_GIB)
    return int(DIAGNOSTIC_DISK_GIB*1024**3)


def validate_layout(value: object) -> LayoutConfig:
    """校验并复制手动或自动斗地主布局。

    Args:
        value: 包含窗口标题、区域字典和可选 mode 的字典；auto 允许空区域字典。

    Returns:
        独立的、坐标已转换为浮点数的布局。

    Raises:
        TypeError: 标题、区域或坐标类型错误。
        ValueError: 标题为空、缺少牌区或矩形越界。
    """
    return _validate_layout_with_regions(value, LAYOUT_REGIONS)


def _save_values(updates: Mapping[str, object]) -> None:
    """原子保存配置，成功后才发布主进程内存值。

    Args:
        updates: 已校验的 YAML 字段及值。

    Raises:
        OSError: 配置读写失败。
        ValueError: 已有配置损坏，拒绝覆盖。
        yaml.YAMLError: 更新内容无法序列化。
    """
    cfg = read_config(CONFIG_PATH)
    cfg.update(deepcopy(dict(updates)))
    write_config(CONFIG_PATH, cfg)
    config.update(deepcopy(dict(updates)))
    for key, value in updates.items():
        if key in _SETTING_FIELDS:
            globals()[_SETTING_FIELDS[key][0]] = deepcopy(value)
    if "yolo_model_name" in updates:
        globals()["YOLO_MODEL_PATH"] = _resolve_model_path(YOLO_MODEL_NAME)


def save_setting(key: str, value: object) -> None:
    """统一保存单个标量设置并更新主进程内存。

    Args:
        key: YAML 字段名。
        value: 新值。

    Raises:
        TypeError: 值类型不符合设置定义。
        ValueError: 值越界或原配置损坏。
        OSError: 文件读写失败。
        yaml.YAMLError: 序列化失败。
    """
    _validate_setting(key, value)
    _save_values({key: value})


def runtime_snapshot() -> dict[str, object]:
    """复制可传入新推理进程的运行配置，隔离非当前选中的历史损坏布局。

    Returns:
        标量设置及有效布局（保留当前选中项供精确报错）的独立快照。
    """
    result = {attribute: deepcopy(globals()[attribute]) for attribute, _ in _SETTING_FIELDS.values()}
    filtered_layouts: dict[str, object] = {}
    if isinstance(WINDOW_LAYOUTS, Mapping):
        for name, layout in WINDOW_LAYOUTS.items():
            if not isinstance(name, str) or not name.strip():
                continue
            if name == CURRENT_LAYOUT:
                filtered_layouts[name] = deepcopy(layout)
                continue
            try:
                validate_layout(layout)
            except (TypeError, ValueError):
                continue
            filtered_layouts[name] = deepcopy(layout)
    result["WINDOW_LAYOUTS"] = filtered_layouts or deepcopy(WINDOW_LAYOUTS)
    return result


def apply_runtime_settings(updates: Mapping[str, object]) -> None:
    """仅在内存中应用子进程设置；全部验证后才发布。

    Args:
        updates: 大写运行时属性到值的映射。

    Raises:
        TypeError: 配置值类型错误。
        ValueError: 属性不允许更新或值无效。
    """
    reverse = {attribute: key for key, (attribute, _) in _SETTING_FIELDS.items()}
    validated: dict[str, object] = {}
    for attribute, value in updates.items():
        if attribute == "WINDOW_LAYOUTS":
            if not isinstance(value, Mapping) or not value:
                raise ValueError("布局列表不能为空")
            layouts: dict[str, LayoutConfig] = {}
            for name, layout in value.items():
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("布局名称必须是非空字符串")
                layouts[name] = validate_layout(layout)
            validated[attribute] = layouts
        elif attribute in reverse:
            _validate_setting(reverse[attribute], value)
            validated[attribute] = deepcopy(value)
        else:
            raise ValueError(f"不允许更新运行属性: {attribute}")
    globals().update(validated)
    if "YOLO_MODEL_NAME" in validated:
        globals()["YOLO_MODEL_PATH"] = _resolve_model_path(YOLO_MODEL_NAME)


def save_device_choice(device_choice: str) -> None:
    """保存 device_choice，成功后同步内存。

    Args:
        device_choice: 新设置值。

    Raises:
        TypeError: 值类型错误。
        ValueError: 值无效或原配置损坏。
        OSError: 配置读写失败。
        yaml.YAMLError: 序列化失败。
    """
    save_setting("device_choice", device_choice)


def save_model_choice(model_name: str) -> None:
    """保存 yolo_model_name，成功后同步内存。

    Args:
        model_name: 新设置值。

    Raises:
        TypeError: 值类型错误。
        ValueError: 值无效或原配置损坏。
        OSError: 配置读写失败。
        yaml.YAMLError: 序列化失败。
    """
    save_setting("yolo_model_name", model_name)


def save_opening_trigger(opening_trigger: str) -> None:
    """保存 opening_trigger，成功后同步内存。

    Args:
        opening_trigger: bottom_only（仅底牌）或 hand_only（仅手牌）。

    Raises:
        TypeError: 值类型错误。
        ValueError: 值无效或原配置损坏。
        OSError: 配置读写失败。
        yaml.YAMLError: 序列化失败。
    """
    save_setting("opening_trigger", opening_trigger)


def save_frame_length(frame_length: int) -> None:
    """保存 frame_length，成功后同步内存。

    Args:
        frame_length: 新设置值。

    Raises:
        TypeError: 值类型错误。
        ValueError: 值无效或原配置损坏。
        OSError: 配置读写失败。
        yaml.YAMLError: 序列化失败。
    """
    save_setting("frame_length", frame_length)


def has_usable_layout() -> bool:
    """判断当前是否存在可用于直接开始记牌的有效布局（排除空字典与默认占位布局）。

    Returns:
        至少存在一个非占位且结构合法的布局时为 True。
    """
    if not isinstance(WINDOW_LAYOUTS, Mapping) or not WINDOW_LAYOUTS:
        return False
    for name, layout in WINDOW_LAYOUTS.items():
        if not isinstance(name, str) or not name.strip() or name == PLACEHOLDER_LAYOUT_NAME:
            continue
        try:
            validate_layout(layout)
            return True
        except (TypeError, ValueError):
            continue
    return False


def should_skip_launcher() -> bool:
    """判断本次启动是否满足跳过配置大厅的条件。

    Returns:
        仅当用户开启 ``SKIP_LAUNCHER`` 且当前已存在有效可用布局时返回 True。
    """
    if not SKIP_LAUNCHER or not has_usable_layout():
        return False
    if CURRENT_LAYOUT == PLACEHOLDER_LAYOUT_NAME:
        return False
    return bool(CURRENT_LAYOUT and CURRENT_LAYOUT in WINDOW_LAYOUTS)


def preferred_layout(mode: str) -> str | None:
    """返回指定模式上次使用的有效布局，旧配置依次回退当前项和首项。

    Args:
        mode: auto或manual。
    Returns:
        已保存布局名称；该模式没有布局时为None。
    Raises:
        TypeError: mode不是字符串。
        ValueError: 模式无效或布局历史不是字典。
    """
    if not isinstance(mode, str):
        raise TypeError('布局模式必须为字符串')
    if mode not in ('auto', 'manual'):
        raise ValueError('布局模式必须是auto或manual')
    history = config.get('last_layouts', {})
    if not isinstance(history, Mapping):
        raise ValueError('配置中的last_layouts必须是字典')
    names = [name for name, layout in WINDOW_LAYOUTS.items() if layout.get('mode', 'manual') == mode]
    for name in (history.get(mode), CURRENT_LAYOUT):
        if isinstance(name, str) and name in names:
            return name
    return names[0] if names else None


def _layout_selection_values(
    name: str, layouts: Mapping[str, Mapping[str, object]], source: Mapping[str, object],
) -> dict[str, object]:
    """生成与当前选择同次原子保存的分模式历史，移除失效记录。

    Args:
        name: 即将使用且存在的布局名称。
        layouts: 保存后的完整布局列表。
        source: 已读配置，用于保留另一模式的历史。
    Returns:
        current_layout和last_layouts两个更新字段。
    Raises:
        ValueError: 历史配置不是字典或布局不存在。
    """
    history = source.get('last_layouts', {})
    if not isinstance(history, Mapping) or name not in layouts:
        raise ValueError('布局选择或last_layouts配置无效')
    remembered = {
        mode: value for mode, value in history.items()
        if mode in ('auto', 'manual') and isinstance(value, str) and value in layouts
        and layouts[value].get('mode', 'manual') == mode
    }
    previous = source.get('current_layout', CURRENT_LAYOUT)
    if isinstance(previous, str) and previous in layouts:
        remembered.setdefault(str(layouts[previous].get('mode', 'manual')), previous)
    remembered[str(layouts[name].get('mode', 'manual'))] = name
    return {'current_layout': name, 'last_layouts': remembered}


def save_current_layout(layout_name: str) -> None:
    """保存已存在的当前布局名称。

    Args:
        layout_name: 布局名称。

    Raises:
        ValueError: 名称不存在或原配置损坏。
        OSError: 配置读写失败。
    """
    if layout_name not in WINDOW_LAYOUTS:
        raise ValueError(f"布局不存在: {layout_name}")
    _save_values(_layout_selection_values(layout_name, WINDOW_LAYOUTS, read_config(CONFIG_PATH)))
    globals()["CURRENT_LAYOUT"] = layout_name


def save_window_layout(
    layout_name: str, window_title: str,
    layout_dict: Mapping[str, Sequence[float]], set_current: bool = True, mode: str = "manual",
) -> None:
    """校验并保存布局，失败时保留原文件和内存。

    Args:
        layout_name: 非空布局名称。
        window_title: 目标窗口标题。
        layout_dict: 所有牌区的归一化矩形。
        set_current: 是否设为当前布局。
        mode: manual 保存矩形，auto 仅保存窗口标题。

    Raises:
        TypeError: 名称、开关或布局内容类型错误。
        ValueError: 名称为空、矩形无效或原配置损坏。
        OSError: 配置读写失败。
    """
    if not isinstance(layout_name, str) or type(set_current) is not bool:
        raise TypeError("布局名称必须为字符串，set_current 必须为布尔值")
    if not layout_name.strip():
        raise ValueError("布局名称不能为空")
    layout = validate_layout({"window_title": window_title, "layout": layout_dict, "mode": mode})
    cfg = read_config(CONFIG_PATH)
    layouts = deepcopy(cfg.get("window_layouts", WINDOW_LAYOUTS))
    if not isinstance(layouts, dict):
        raise ValueError("配置中的 window_layouts 必须是字典")
    layouts[layout_name] = layout
    updates: dict[str, object] = {"window_layouts": layouts}
    if set_current:
        updates.update(_layout_selection_values(layout_name, layouts, cfg))
    _save_values(updates)
    globals()["WINDOW_LAYOUTS"] = layouts
    if set_current:
        globals()["CURRENT_LAYOUT"] = layout_name


def delete_window_layout(layout_name: str) -> str:
    """删除布局并返回仍然有效的当前布局，至少保留一个布局。

    Args:
        layout_name: 待删除名称。

    Returns:
        删除后的当前布局名称。

    Raises:
        ValueError: 布局不存在、仅剩一个布局或配置损坏。
        OSError: 配置读写失败。
    """
    cfg = read_config(CONFIG_PATH)
    layouts = deepcopy(cfg.get("window_layouts", WINDOW_LAYOUTS))
    if not isinstance(layouts, dict) or layout_name not in layouts:
        raise ValueError(f"布局不存在: {layout_name}")
    if len(layouts) <= 1:
        raise ValueError("至少需要保留一个布局")
    del layouts[layout_name]
    current = cfg.get("current_layout", CURRENT_LAYOUT)
    if not isinstance(current, str) or current not in layouts:
        current = next(iter(layouts))
    updates = _layout_selection_values(current, layouts, cfg)
    updates['window_layouts'] = layouts
    _save_values(updates)
    globals()["WINDOW_LAYOUTS"] = layouts
    globals()["CURRENT_LAYOUT"] = current
    return cast(str, current)


# ==================== 路径配置 ====================
# 注意：BASE_DIR 和 YOLO_MODEL_PATH 已在文件开头定义


# 几个状态常数, 没必要动
WAIT_BEGIN = 0
HAS_STARTED = 1
STARTED_RECORD_CARD = 2


# ==================== 卡牌配置 ====================
# 优先从游戏配置加载
TOTAL_CARDS = GAME_CONFIG.get('total_cards', {
    '3' : 4,
    '4' : 4,
    '5' : 4,
    '6' : 4,
    '7' : 4,
    '8' : 4,
    '9' : 4,
    '10' : 4,
    'J' : 4,
    'Q' : 4,
    'K' : 4,
    'A' : 4,
    '2' : 4,
    '小' : 1,
    '大' : 1
})
