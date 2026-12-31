# -*- coding: utf-8 -*-
"""不可变配置快照（AppConfig）与唯一写入口配置管家（ConfigStore）。

采用「单一可信源 + 只读快照 + 依赖注入」架构：
- ``AppConfig`` 为不可变数据类，承载全部可变运行偏好，支持无副作用构造与事务替换；
- ``ConfigStore`` 负责配置加载、合法性校验、原子持久化写盘以及向订阅者推送新快照；
- 业务模块与界面层通过构造函数显式接收 ``AppConfig`` 或 ``ConfigStore``，不再隐式耦合全局可变状态。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import cast

import yaml

from config.paths import resolve_model_path, scan_model_dirs, select_startup_model
from config.store import read_config, write_config
from config.validation import (
    SETTING_FIELDS,
    LayoutConfig,
    validate_layout as _validate_layout_with_regions,
    validate_setting as _validate_setting_value,
)

# 默认打包占位布局名（无真实框选目标，不视为已完成首次配置）
PLACEHOLDER_LAYOUT_NAME = "请新建布局"

# 配置文件缺失或损坏时的兜底手动布局
DEFAULT_FALLBACK_LAYOUTS: dict[str, dict[str, object]] = {
    "JJ斗地主": {
        "window_title": "JJ斗地主",
        "layout": {
            "player_hand": [0.04, 0.70, 0.96, 0.85],
            "player_played": [0.04, 0.50, 0.96, 0.6],
            "opponent_left": [0.20, 0.32, 0.455, 0.49],
            "opponent_right": [0.46, 0.32, 0.80, 0.49],
            "landlord_cards": [0.35, 0.08, 0.45, 0.15],
        },
    }
}

# YAML 键名 / 大写运行属性名 与 AppConfig 字段名一致映射
_KEY_TO_FIELD: dict[str, str] = {key: key for key in SETTING_FIELDS}
_ATTR_TO_KEY: dict[str, str] = {attr: key for key, (attr, _) in SETTING_FIELDS.items()}


def _default_window_layouts() -> dict[str, dict[str, object]]:
    """返回默认兜底布局字典的独立深拷贝。"""
    return deepcopy(DEFAULT_FALLBACK_LAYOUTS)


@dataclass(frozen=True)
class AppConfig:
    """不可变运行时配置快照。

    所有运行期可变用户偏好均收敛在此只读对象内；任意变更均通过
    ``dataclasses.replace`` 生成新实例并整体替换，确保多线程/多进程读取无撕裂、
    异常回滚零污染、单元测试无需全局 patch。
    """

    yolo_model_name: str = ""
    yolo_model_path: str = ""
    reset_time: float = 3.5
    detect_interval_sec: float = 0.2
    yolo_confidence_threshold: float = 0.6
    yolo_iou_threshold: float = 0.45
    frame_length: int = 3
    device_choice: str = "cuda"
    debug_mode: bool = True
    show_current_screenshot: bool = False
    layout_reference_limit: int = 10
    full_diagnostics: bool = False
    diagnostic_disk_gib: float = 1.0
    show_layout_status: bool = True
    show_timing: bool = True
    skip_launcher: bool = False
    packed_inference: bool = True
    always_on_top: bool = False
    show_played_cards: bool = True
    panel_arrangement: str = "vertical"
    opening_trigger: str = "bottom_only"
    current_layout: str | None = "JJ斗地主"
    window_layouts: Mapping[str, Mapping[str, object]] = field(default_factory=_default_window_layouts)
    last_layouts: Mapping[str, str] = field(default_factory=dict)

    def diagnostic_disk_bytes(self, *, cpu_only_build: bool = False) -> int:
        """校验并换算诊断磁盘配额为字节数。

        Args:
            cpu_only_build: 是否为 CPU-only 打包环境。

        Returns:
            诊断文件总配额字节数。

        Raises:
            TypeError: ``diagnostic_disk_gib`` 不是数值。
            ValueError: 数值越界或非有限值。
        """
        _validate_setting_value("diagnostic_disk_gib", self.diagnostic_disk_gib, cpu_only_build=cpu_only_build)
        return int(self.diagnostic_disk_gib * 1024**3)

    def has_usable_layout(self, layout_regions: Sequence[Mapping[str, str]]) -> bool:
        """判断当前是否存在可用于直接开始记牌的非占位有效布局。

        Args:
            layout_regions: 必填牌区定义列表。

        Returns:
            至少存在一个非占位且结构合法的布局时为 True。
        """
        if not isinstance(self.window_layouts, Mapping) or not self.window_layouts:
            return False
        for name, layout in self.window_layouts.items():
            if not isinstance(name, str) or not name.strip() or name == PLACEHOLDER_LAYOUT_NAME:
                continue
            try:
                _validate_layout_with_regions(layout, layout_regions)
                return True
            except (TypeError, ValueError):
                continue
        return False

    def should_skip_launcher(self, layout_regions: Sequence[Mapping[str, str]]) -> bool:
        """判断本次启动是否满足跳过配置大厅的条件。

        Args:
            layout_regions: 必填牌区定义列表。

        Returns:
            仅当开启 ``skip_launcher`` 且存在非占位活动布局时为 True。
        """
        if not self.skip_launcher or not self.has_usable_layout(layout_regions):
            return False
        if self.current_layout == PLACEHOLDER_LAYOUT_NAME:
            return False
        return bool(self.current_layout and self.current_layout in self.window_layouts)

    def preferred_layout(self, mode: str) -> str | None:
        """返回指定模式上次使用的有效布局，依次回退当前项与同模式首项。

        Args:
            mode: ``auto`` 或 ``manual``。

        Returns:
            已保存布局名称；该模式无布局时返回 ``None``。

        Raises:
            TypeError: ``mode`` 不是字符串。
            ValueError: 模式非法或 ``last_layouts`` 不是映射。
        """
        if not isinstance(mode, str):
            raise TypeError("布局模式必须为字符串")
        if mode not in ("auto", "manual"):
            raise ValueError("布局模式必须是auto或manual")
        if not isinstance(self.last_layouts, Mapping):
            raise ValueError("配置中的last_layouts必须是字典")
        names = [
            name for name, layout in self.window_layouts.items()
            if layout.get("mode", "manual") == mode
        ]
        for candidate in (self.last_layouts.get(mode), self.current_layout):
            if isinstance(candidate, str) and candidate in names:
                return candidate
        return names[0] if names else None

    def to_runtime_snapshot(self, layout_regions: Sequence[Mapping[str, str]]) -> dict[str, object]:
        """序列化为可跨进程传入推理子进程的运行快照，隔离非活动损坏布局。

        Args:
            layout_regions: 必填牌区定义列表。

        Returns:
            以大写运行属性名为键的独立深拷贝字典。
        """
        result: dict[str, object] = {
            attr: deepcopy(getattr(self, key))
            for key, (attr, _) in SETTING_FIELDS.items()
        }
        filtered_layouts: dict[str, object] = {}
        if isinstance(self.window_layouts, Mapping):
            for name, layout in self.window_layouts.items():
                if not isinstance(name, str) or not name.strip():
                    continue
                if name == self.current_layout:
                    filtered_layouts[name] = deepcopy(dict(layout))
                    continue
                try:
                    _validate_layout_with_regions(layout, layout_regions)
                except (TypeError, ValueError):
                    continue
                filtered_layouts[name] = deepcopy(dict(layout))
        result["WINDOW_LAYOUTS"] = filtered_layouts or deepcopy(dict(self.window_layouts))
        result["CURRENT_LAYOUT"] = self.current_layout
        return result

    @classmethod
    def from_raw_dict(
        cls,
        raw: Mapping[str, object],
        *,
        weights_dir: str,
        cpu_only_build: bool = False,
    ) -> AppConfig:
        """从 YAML 原始字典解析并校验构造不可变 ``AppConfig``。

        Args:
            raw: 原始 YAML 配置字典。
            weights_dir: 本地模型权重目录（用于解析启动模型与权重路径）。
            cpu_only_build: 是否强制 CPU-only 构建。

        Returns:
            已校验并规范化后的 ``AppConfig`` 实例。

        Raises:
            TypeError: 关键配置项类型非法。
            ValueError: 关键配置项取值越界。
        """
        raw_model = raw.get("yolo_model_name")
        model_name = select_startup_model(raw_model if isinstance(raw_model, str) or raw_model is None else None, weights_dir)
        model_path = resolve_model_path(model_name, weights_dir)

        raw_layouts = raw.get("window_layouts")
        layouts: dict[str, dict[str, object]] = (
            deepcopy(raw_layouts) if isinstance(raw_layouts, dict) else _default_window_layouts()
        )
        available = list(layouts.keys())
        raw_current = raw.get("current_layout")
        if available:
            current_layout = raw_current if isinstance(raw_current, str) else available[0]
        else:
            current_layout = None

        ref_limit = raw.get("layout_reference_limit", 10)
        if type(ref_limit) is not int:
            raise TypeError("layout_reference_limit 必须是 int")
        if not 5 <= ref_limit <= 15:
            raise ValueError("layout_reference_limit 必须在 5 到 15 之间")

        arrangement = raw.get("panel_arrangement", "vertical")
        if not isinstance(arrangement, str):
            raise TypeError("panel_arrangement 必须是字符串")
        if arrangement not in ("vertical", "horizontal"):
            raise ValueError("panel_arrangement 必须是 vertical 或 horizontal")

        raw_trigger = raw.get("opening_trigger", "bottom_only")
        if not isinstance(raw_trigger, str):
            raise TypeError("opening_trigger 必须是字符串")
        if raw_trigger == "bottom_or_hand":
            raw_trigger = "hand_only"
        if raw_trigger not in ("bottom_only", "hand_only"):
            raise ValueError("opening_trigger 必须是 bottom_only 或 hand_only")

        raw_last = raw.get("last_layouts", {})
        last_layouts = dict(raw_last) if isinstance(raw_last, Mapping) else {}

        device_choice = "cpu" if cpu_only_build else str(raw.get("device_choice", "cuda"))

        return cls(
            yolo_model_name=model_name,
            yolo_model_path=model_path,
            reset_time=float(cast(float, raw.get("reset_time", 3.5))),
            detect_interval_sec=float(cast(float, raw.get("detect_interval_sec", 0.2))),
            yolo_confidence_threshold=float(cast(float, raw.get("yolo_confidence_threshold", 0.6))),
            yolo_iou_threshold=float(cast(float, raw.get("yolo_iou_threshold", 0.45))),
            frame_length=int(cast(int, raw.get("frame_length", 3))),
            device_choice=device_choice,
            debug_mode=bool(raw.get("debug_mode", True)),
            show_current_screenshot=bool(raw.get("show_current_screenshot", False)),
            layout_reference_limit=ref_limit,
            full_diagnostics=bool(raw.get("full_diagnostics", False)),
            diagnostic_disk_gib=float(cast(float, raw.get("diagnostic_disk_gib", 1.0))),
            show_layout_status=bool(raw.get("show_layout_status", True)),
            show_timing=bool(raw.get("show_timing", True)),
            skip_launcher=bool(raw.get("skip_launcher", False)),
            packed_inference=bool(raw.get("packed_inference", True)),
            always_on_top=bool(raw.get("always_on_top", False)),
            show_played_cards=bool(raw.get("show_played_cards", True)),
            panel_arrangement=arrangement,
            opening_trigger=raw_trigger,
            current_layout=current_layout,
            window_layouts=layouts,
            last_layouts=last_layouts,
        )


class ConfigStore:
    """应用配置的单一可信源与原子持久化管理器。

    负责集中校验、原子写盘并向下游订阅者发布新的只读 ``AppConfig`` 快照。
    支持绑定真实磁盘 YAML（主进程）或纯内存模式（推理子进程与单元测试）。
    """

    def __init__(
        self,
        initial: AppConfig,
        *,
        config_path: str | None,
        weights_dir: str,
        layout_regions: Sequence[Mapping[str, str]],
        cpu_only_build: bool = False,
    ) -> None:
        """初始化配置管家。

        Args:
            initial: 初始不可变配置快照。
            config_path: 持久化 YAML 路径；``None`` 表示纯内存只读/临时模式（不写盘）。
            weights_dir: 模型权重根目录路径。
            layout_regions: 必填牌区定义列表。
            cpu_only_build: 是否为 CPU-only 构建。
        """
        self._current: AppConfig = initial
        self._config_path: str | None = config_path
        self._weights_dir: str = weights_dir
        self._layout_regions: tuple[Mapping[str, str], ...] = tuple(layout_regions)
        self._cpu_only_build: bool = bool(cpu_only_build)
        self._listeners: list[Callable[[AppConfig], None]] = []

    @classmethod
    def from_file(
        cls,
        config_path: str,
        *,
        default_config_path: str | None = None,
        weights_dir: str,
        layout_regions: Sequence[Mapping[str, str]],
        cpu_only_build: bool = False,
    ) -> ConfigStore:
        """从磁盘 YAML 加载配置并创建绑定该文件的 ``ConfigStore``。

        若配置文件不存在或格式损坏，回退读取打包默认配置或内置默认值，不覆盖原文件。

        Args:
            config_path: 可写配置文件路径。
            default_config_path: 可选的打包内只读默认配置路径。
            weights_dir: 模型权重根目录。
            layout_regions: 必填牌区定义列表。
            cpu_only_build: 是否为 CPU-only 构建。

        Returns:
            初始化完成的 ``ConfigStore`` 实例。
        """
        raw = _load_raw_yaml_with_fallback(config_path, default_config_path)
        initial = AppConfig.from_raw_dict(raw, weights_dir=weights_dir, cpu_only_build=cpu_only_build)
        return cls(
            initial,
            config_path=config_path,
            weights_dir=weights_dir,
            layout_regions=layout_regions,
            cpu_only_build=cpu_only_build,
        )

    @classmethod
    def from_memory(
        cls,
        config: AppConfig | None = None,
        *,
        weights_dir: str,
        layout_regions: Sequence[Mapping[str, str]],
        cpu_only_build: bool = False,
    ) -> ConfigStore:
        """创建不读写磁盘的纯内存 ``ConfigStore``（适合推理子进程与单元测试）。

        Args:
            config: 可选初始 ``AppConfig``，省略时使用默认构造值。
            weights_dir: 模型权重根目录。
            layout_regions: 必填牌区定义列表。
            cpu_only_build: 是否为 CPU-only 构建。

        Returns:
            纯内存 ``ConfigStore`` 实例。
        """
        cfg = config if config is not None else AppConfig()
        if not cfg.yolo_model_path and weights_dir:
            cfg = replace(cfg, yolo_model_path=resolve_model_path(cfg.yolo_model_name or None, weights_dir))
        return cls(
            cfg,
            config_path=None,
            weights_dir=weights_dir,
            layout_regions=layout_regions,
            cpu_only_build=cpu_only_build,
        )

    @classmethod
    def from_runtime_snapshot(
        cls,
        snapshot: Mapping[str, object],
        *,
        weights_dir: str,
        layout_regions: Sequence[Mapping[str, str]],
        cpu_only_build: bool = False,
    ) -> ConfigStore:
        """在推理子进程中根据主进程下发的快照建立隔离内存 ``ConfigStore``。

        Args:
            snapshot: ``runtime_snapshot()`` 返回的大写属性字典。
            weights_dir: 模型权重根目录。
            layout_regions: 必填牌区定义列表。
            cpu_only_build: 是否为 CPU-only 构建。

        Returns:
            已校验并加载快照内容的纯内存 ``ConfigStore``。
        """
        store = cls.from_memory(
            AppConfig(),
            weights_dir=weights_dir,
            layout_regions=layout_regions,
            cpu_only_build=cpu_only_build,
        )
        updates = dict(snapshot)
        current_layout = updates.pop("CURRENT_LAYOUT", None)
        if updates.get("YOLO_MODEL_NAME") == "":
            updates.pop("YOLO_MODEL_NAME")
        new_cfg = store.preview_runtime_updates(updates)
        if isinstance(current_layout, str) or current_layout is None:
            new_cfg = replace(new_cfg, current_layout=current_layout)
        store.commit_runtime_config(new_cfg)
        return store

    @property
    def current(self) -> AppConfig:
        """返回当前权威只读配置快照。"""
        return self._current

    @property
    def config_path(self) -> str | None:
        """返回绑定的 YAML 文件路径；纯内存模式为 ``None``。"""
        return self._config_path

    @property
    def weights_dir(self) -> str:
        """返回当前模型权重目录路径。"""
        return self._weights_dir

    @property
    def cpu_only_build(self) -> bool:
        """返回是否为 CPU-only 打包构建。"""
        return self._cpu_only_build

    def subscribe(self, listener: Callable[[AppConfig], None]) -> None:
        """注册配置变更订阅者，每次成功提交新快照时自动收到通知。

        Args:
            listener: 接收最新 ``AppConfig`` 的回调函数。
        """
        if listener not in self._listeners:
            self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[AppConfig], None]) -> None:
        """取消注册配置变更订阅者。

        Args:
            listener: 已注册的回调函数。
        """
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _publish(self, new_config: AppConfig) -> AppConfig:
        """原子替换当前快照引用并通知全部订阅者。

        Args:
            new_config: 已校验的新配置快照。

        Returns:
            刚刚发布的 ``AppConfig``。
        """
        self._current = new_config
        for listener in list(self._listeners):
            listener(new_config)
        return new_config

    def available_models(self) -> list[str]:
        """扫描权重目录下包含 ``best.pt`` 的可用模型子目录名。"""
        return scan_model_dirs(self._weights_dir)

    def resolve_model_path(self, model_name: str | None = None) -> str:
        """解析指定或当前模型名对应的 ``best.pt`` 完整路径。

        Args:
            model_name: 可选模型目录名，缺省使用当前配置值。

        Returns:
            权重文件绝对路径。
        """
        target = self._current.yolo_model_name if model_name is None else model_name
        return resolve_model_path(target or None, self._weights_dir)

    def validate_setting(self, key: str, value: object) -> None:
        """按当前构建类型校验单个标量设置。

        Args:
            key: YAML 配置键名。
            value: 待校验值。

        Raises:
            TypeError: 类型不符。
            ValueError: 键未知或取值越界。
        """
        _validate_setting_value(key, value, cpu_only_build=self._cpu_only_build)

    def validate_layout(self, value: object) -> LayoutConfig:
        """校验并规范化手动或自动斗地主布局。

        Args:
            value: 原始布局配置对象。

        Returns:
            独立且已转换浮点坐标的 ``LayoutConfig``。
        """
        return _validate_layout_with_regions(value, self._layout_regions)

    def diagnostic_disk_bytes(self) -> int:
        """返回当前配置的诊断磁盘配额字节数。"""
        return self._current.diagnostic_disk_bytes(cpu_only_build=self._cpu_only_build)

    def has_usable_layout(self) -> bool:
        """判断当前是否存在非占位有效布局。"""
        return self._current.has_usable_layout(self._layout_regions)

    def should_skip_launcher(self) -> bool:
        """判断当前是否满足启动跳过配置大厅条件。"""
        return self._current.should_skip_launcher(self._layout_regions)

    def preferred_layout(self, mode: str) -> str | None:
        """返回指定模式上次使用的有效布局名。

        Args:
            mode: ``auto`` 或 ``manual``。

        Returns:
            布局名或 ``None``。
        """
        return self._current.preferred_layout(mode)

    def runtime_snapshot(self) -> dict[str, object]:
        """导出可传入新推理子进程的独立运行配置快照。"""
        return self._current.to_runtime_snapshot(self._layout_regions)

    def _persist_updates(self, updates: Mapping[str, object]) -> None:
        """若绑定了磁盘文件，则以临时文件加原子替换写入指定键值。

        Args:
            updates: 待持久化写入的 YAML 键值字典。
        """
        if self._config_path is None:
            return
        cfg = read_config(self._config_path)
        cfg.update(deepcopy(dict(updates)))
        write_config(self._config_path, cfg)

    def update_setting(self, key: str, value: object) -> AppConfig:
        """校验单个标量设置、原子落盘并发布新不可变配置快照。

        Args:
            key: YAML 字段名。
            value: 新值。

        Returns:
            更新后的 ``AppConfig`` 快照。

        Raises:
            TypeError: 值类型错误。
            ValueError: 值越界或配置文件损坏。
            OSError: 文件读写失败。
            yaml.YAMLError: 序列化失败。
        """
        self.validate_setting(key, value)
        self._persist_updates({key: value})
        field_updates: dict[str, object] = {_KEY_TO_FIELD[key]: deepcopy(value)}
        if key == "yolo_model_name":
            field_updates["yolo_model_path"] = resolve_model_path(cast(str, value) or None, self._weights_dir)
        return self._publish(replace(self._current, **field_updates))

    def _layout_selection_values(
        self,
        name: str,
        layouts: Mapping[str, Mapping[str, object]],
        source: Mapping[str, object],
    ) -> dict[str, object]:
        """生成与当前选择同次原子保存的分模式历史，移除失效记录。

        Args:
            name: 即将使用且存在的布局名称。
            layouts: 保存后的完整布局映射。
            source: 用于保留另一模式历史的来源配置字典。

        Returns:
            含 ``current_layout`` 与 ``last_layouts`` 的更新字典。

        Raises:
            ValueError: ``last_layouts`` 非映射或目标布局不存在。
        """
        history = source.get("last_layouts", self._current.last_layouts)
        if not isinstance(history, Mapping) or name not in layouts:
            raise ValueError("布局选择或last_layouts配置无效")
        remembered = {
            mode: value
            for mode, value in history.items()
            if mode in ("auto", "manual")
            and isinstance(value, str)
            and value in layouts
            and layouts[value].get("mode", "manual") == mode
        }
        previous = source.get("current_layout", self._current.current_layout)
        if isinstance(previous, str) and previous in layouts:
            remembered.setdefault(str(layouts[previous].get("mode", "manual")), previous)
        remembered[str(layouts[name].get("mode", "manual"))] = name
        return {"current_layout": name, "last_layouts": remembered}

    def save_current_layout(self, layout_name: str) -> AppConfig:
        """保存已存在的当前布局名称及分模式历史，并发布新快照。

        Args:
            layout_name: 目标布局名。

        Returns:
            更新后的 ``AppConfig`` 快照。

        Raises:
            ValueError: 布局不存在或磁盘配置损坏。
            OSError: 文件读写失败。
        """
        if layout_name not in self._current.window_layouts:
            raise ValueError(f"布局不存在: {layout_name}")
        source = read_config(self._config_path) if self._config_path is not None else {
            "current_layout": self._current.current_layout,
            "last_layouts": dict(self._current.last_layouts),
        }
        selection = self._layout_selection_values(layout_name, self._current.window_layouts, source)
        self._persist_updates(selection)
        return self._publish(replace(
            self._current,
            current_layout=cast(str, selection["current_layout"]),
            last_layouts=dict(cast(Mapping[str, str], selection["last_layouts"])),
        ))

    def save_window_layout(
        self,
        layout_name: str,
        window_title: str,
        layout_dict: Mapping[str, Sequence[float]],
        set_current: bool = True,
        mode: str = "manual",
    ) -> AppConfig:
        """校验并原子保存命名布局，失败时原文件与内存快照均不受影响。

        Args:
            layout_name: 非空布局名称。
            window_title: 目标窗口标题。
            layout_dict: 归一化五区字典（自动布局为空字典）。
            set_current: 是否设为当前活动布局。
            mode: ``manual`` 或 ``auto``。

        Returns:
            更新后的 ``AppConfig`` 快照。

        Raises:
            TypeError: 参数类型错误。
            ValueError: 名称为空、布局无效或配置损坏。
            OSError: 文件读写失败。
        """
        if not isinstance(layout_name, str) or type(set_current) is not bool:
            raise TypeError("布局名称必须为字符串，set_current 必须为布尔值")
        if not layout_name.strip():
            raise ValueError("布局名称不能为空")
        layout = self.validate_layout({"window_title": window_title, "layout": layout_dict, "mode": mode})
        source = read_config(self._config_path) if self._config_path is not None else {}
        layouts = deepcopy(source.get("window_layouts", dict(self._current.window_layouts)))
        if not isinstance(layouts, dict):
            raise ValueError("配置中的 window_layouts 必须是字典")
        layouts[layout_name] = layout
        updates: dict[str, object] = {"window_layouts": layouts}
        new_current = self._current.current_layout
        new_last = dict(self._current.last_layouts)
        if set_current:
            selection = self._layout_selection_values(layout_name, layouts, source)
            updates.update(selection)
            new_current = cast(str, selection["current_layout"])
            new_last = dict(cast(Mapping[str, str], selection["last_layouts"]))
        self._persist_updates(updates)
        return self._publish(replace(
            self._current,
            window_layouts=layouts,
            current_layout=new_current,
            last_layouts=new_last,
        ))

    def delete_window_layout(self, layout_name: str) -> tuple[str, AppConfig]:
        """删除指定布局并保留至少一个有效布局，原子写盘后发布新快照。

        Args:
            layout_name: 待删除布局名。

        Returns:
            ``(删除后的当前布局名, 新 AppConfig 快照)`` 二元组。

        Raises:
            ValueError: 布局不存在、仅剩一个布局或配置损坏。
            OSError: 文件读写失败。
        """
        source = read_config(self._config_path) if self._config_path is not None else {}
        layouts = deepcopy(source.get("window_layouts", dict(self._current.window_layouts)))
        if not isinstance(layouts, dict) or layout_name not in layouts:
            raise ValueError(f"布局不存在: {layout_name}")
        if len(layouts) <= 1:
            raise ValueError("至少需要保留一个布局")
        del layouts[layout_name]
        current = source.get("current_layout", self._current.current_layout)
        if not isinstance(current, str) or current not in layouts:
            current = next(iter(layouts))
        selection = self._layout_selection_values(current, layouts, source)
        updates = dict(selection)
        updates["window_layouts"] = layouts
        self._persist_updates(updates)
        new_cfg = self._publish(replace(
            self._current,
            window_layouts=layouts,
            current_layout=cast(str, selection["current_layout"]),
            last_layouts=dict(cast(Mapping[str, str], selection["last_layouts"])),
        ))
        return cast(str, selection["current_layout"]), new_cfg

    def preview_runtime_updates(self, updates: Mapping[str, object]) -> AppConfig:
        """纯函数式校验并构造候选 ``AppConfig``，不修改当前内存也不写盘。

        Args:
            updates: 大写运行时属性名到新值的映射。

        Returns:
            校验通过的候选 ``AppConfig`` 新快照。

        Raises:
            TypeError: 属性值类型非法。
            ValueError: 属性不允许更新或值越界。
        """
        field_updates: dict[str, object] = {}
        for attribute, value in updates.items():
            if attribute == "WINDOW_LAYOUTS":
                if not isinstance(value, Mapping) or not value:
                    raise ValueError("布局列表不能为空")
                layouts: dict[str, LayoutConfig] = {}
                for name, layout in value.items():
                    if not isinstance(name, str) or not name.strip():
                        raise ValueError("布局名称必须是非空字符串")
                    layouts[name] = self.validate_layout(layout)
                field_updates["window_layouts"] = layouts
            elif attribute in _ATTR_TO_KEY:
                key = _ATTR_TO_KEY[attribute]
                self.validate_setting(key, value)
                field_updates[key] = deepcopy(value)
            else:
                raise ValueError(f"不允许更新运行属性: {attribute}")
        if "yolo_model_name" in field_updates:
            field_updates["yolo_model_path"] = resolve_model_path(
                cast(str, field_updates["yolo_model_name"]) or None,
                self._weights_dir,
            )
        return replace(self._current, **field_updates)

    def commit_runtime_config(self, config: AppConfig) -> AppConfig:
        """仅在内存中提交已构造好的 ``AppConfig`` 快照并通知订阅者（不写盘）。

        Args:
            config: 待发布的只读配置快照。

        Returns:
            发布后的 ``AppConfig``。
        """
        return self._publish(config)

    def apply_runtime_updates(self, updates: Mapping[str, object]) -> AppConfig:
        """在内存中原子校验并发布一批运行时属性更新（不写盘）。

        Args:
            updates: 大写运行时属性名到新值的映射。

        Returns:
            更新后的 ``AppConfig`` 快照。
        """
        return self.commit_runtime_config(self.preview_runtime_updates(updates))

    def set_layout_in_memory(self, layout_name: str, layout_config: LayoutConfig) -> AppConfig:
        """仅在内存中更新当前活动布局及其坐标（供推理子进程切换布局使用）。

        Args:
            layout_name: 布局名。
            layout_config: 已校验的布局字典。

        Returns:
            更新后的 ``AppConfig`` 快照。
        """
        layouts = deepcopy(dict(self._current.window_layouts))
        layouts[layout_name] = deepcopy(layout_config)
        return self._publish(replace(self._current, window_layouts=layouts, current_layout=layout_name))


def _load_raw_yaml_with_fallback(
    config_path: str,
    default_config_path: str | None = None,
) -> dict[str, object]:
    """读取用户配置 YAML；缺失或损坏时安全回退打包默认配置或内置默认值。

    Args:
        config_path: 主配置文件路径。
        default_config_path: 可选打包只读默认配置路径。

    Returns:
        可用于构造 ``AppConfig`` 的原始键值字典。
    """
    try:
        with open(config_path, "r", encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
        if not isinstance(loaded, dict):
            raise ValueError(f"配置文件不是有效的键值字典: {config_path}")
        return loaded
    except Exception as exc:
        print(f"加载配置文件失败: {exc}")
        if default_config_path and default_config_path != config_path:
            try:
                with open(default_config_path, "r", encoding="utf-8") as handle:
                    loaded = yaml.safe_load(handle)
                if not isinstance(loaded, dict):
                    raise ValueError(f"默认配置文件不是有效的键值字典: {default_config_path}")
                print(f"已从打包资源读取默认配置: {default_config_path}")
                return loaded
            except Exception as exc2:
                print(f"加载打包内默认配置失败: {exc2}")
        return {
            "reset_time": 3.5,
            "detect_interval_sec": 0.2,
            "yolo_confidence_threshold": 0.6,
            "yolo_iou_threshold": 0.45,
            "window_layouts": _default_window_layouts(),
            "frame_length": 3,
            "device_choice": "cuda",
            "debug_mode": True,
        }
