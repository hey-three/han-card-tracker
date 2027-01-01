# -*- coding: utf-8 -*-
"""主窗口模块。

提供斗地主悬浮记牌器窗口，集成余牌统计与出牌面板、Windows 原生标题栏覆盖层、
后台多进程推理调度及与配置大厅/布局编辑器的生命周期联动。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QMargins, Qt, QTimer, Slot
from PySide6.QtGui import QCloseEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QMainWindow, QMessageBox, QSizePolicy, QStyle, QVBoxLayout, QWidget

from config.app_config import AppConfig, ConfigStore
from config.options import (
    CONFIDENCE_OPTIONS,
    FRAME_LENGTH_OPTIONS,
    INTERVAL_VALUES,
    LAYOUT_REFERENCE_LIMIT_OPTIONS,
    RESET_TIME_OPTIONS,
)
import config.settings as settings
from core.inference_process import InferenceWorker
from ui.controllers.dialog_coordinator import DialogCoordinator, is_widget_alive
from ui.controllers.layout_status import compact_layout_status
from ui.controllers.settings_sync import SettingsController
from ui.dialogs.auto_layout_dialog import AutoLayoutDialog
from ui.dialogs.layout_editor_dialog import LayoutEditorDialog
from ui.theme.styles import COMPACT_WINDOW_WIDTH
from ui.widgets.card_board import HORIZONTAL_WINDOW_WIDTH, CardBoardPanel
from ui.widgets.title_bar import MainTitleBar, clip_native_title_overlay, native_caption_button_width
from ui.windows.preview_window import ScreenshotPreviewDialog
from utils.layout_editor.reference_store import delete_reference_images, prune_all_reference_images
from utils.layout_editor.service import list_visible_window_titles

if TYPE_CHECKING:
    from ui.windows.launcher_window import LauncherWindow

_UNSET = object()


class CardUI(QMainWindow):
    """悬浮记牌器主窗口。

    特点：
    - 组合 ``CardBoardPanel`` 呈现两行余牌网格与三家出牌记录；
    - 通过 ``InferenceWorker`` 将 YOLO 推理运行在独立子进程中；
    - 使用自适应节拍定时器与 busy 防抖保证无积压、无空等整拍。
    """

    def __init__(
        self,
        *,
        auto_start_detect: bool = True,
        config_store: ConfigStore | None = None,
    ) -> None:
        """创建悬浮记牌器窗口、设置同步器与可恢复推理服务。

        Args:
            auto_start_detect: 为 True 时推理就绪后自动开始定时检测；
                从配置大厅启动时传 False，模型先在后台预热，用户点击「开始记牌」再开跑。
            config_store: 可选配置管家；省略时使用进程默认配置管家。

        Raises:
            ValueError: 布局映射为空时抛出。
        """
        super().__init__()
        self.config_store: ConfigStore = config_store if config_store is not None else settings.get_store()
        self._tracking_started: bool = bool(auto_start_detect)
        self._launcher: LauncherWindow | None = None
        # QMainWindow 自身也会应用安全区；只关闭 central_widget 避让仍会下移整行。
        self.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)

        self.setWindowTitle("Han记牌器")
        self.setWindowFlag(Qt.WindowType.ExpandedClientAreaHint, True)
        # 右侧 Qt 标题叠加层先绘制不透明底色，避免深色悬停合成白块；左侧由 clip_native_title_overlay 裁掉。
        self.setWindowFlag(Qt.WindowType.NoTitleBarBackgroundHint, False)
        self.setMinimumWidth(COMPACT_WINDOW_WIDTH)
        self.setMinimumHeight(100)
        self.resize(COMPACT_WINDOW_WIDTH, 100)

        try:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.config.always_on_top)
        except Exception:
            pass

        self._show_played_cards = self.config.show_played_cards
        self._panel_arrangement = self.config.panel_arrangement

        self.central_widget = QWidget()
        self.central_widget.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
        self.setCentralWidget(self.central_widget)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        available_layouts = list(self.config.window_layouts.keys())
        if not available_layouts:
            raise ValueError("WINDOW_LAYOUTS 字典为空，没有可用的配置")
        if self.config.current_layout and self.config.current_layout in available_layouts:
            self.layout_name = self.config.current_layout
        else:
            self.layout_name = available_layouts[0]

        self.detect_interval_sec = self.config.detect_interval_sec

        self.root_layout = QVBoxLayout(self.central_widget)
        self.root_layout.setContentsMargins(0, 0, 0, 4)
        self.root_layout.setSpacing(0)

        self.is_paused = False
        self._safe_area_signal_connected = False
        self._initial_size_pending = True
        self.title_bar = MainTitleBar(
            self.central_widget,
            on_settings_clicked=self.on_settings_clicked,
            on_pause_clicked=self.on_pause_clicked,
            on_reset_clicked=self.on_reset_clicked,
            on_restart_clicked=self.on_restart_clicked,
        )
        self.title_bar.set_caption(self.windowTitle())
        self.btn_settings = self.title_bar.settings_button
        self.btn_pause = self.title_bar.pause_button
        self.btn_reset = self.title_bar.reset_button
        self.btn_retry = self.title_bar.retry_button
        self.root_layout.addWidget(self.title_bar)

        self._title_bar_update_timer = QTimer(self)
        self._title_bar_update_timer.setSingleShot(True)
        self._title_bar_update_timer.timeout.connect(self._refresh_title_bar_geometry)

        # 余牌与出牌历史复合面板
        self.board = CardBoardPanel(self.central_widget, settings.TOTAL_CARDS)
        self.card_order = self.board.card_order
        self.grid = self.board.grid
        self.content_layout = self.board.content_layout
        self.card_panel = self.board.card_panel
        self.played_panel = self.board.played_panel
        self.played_cards_labels = self.board.played_cards_labels
        self.name_labels = self.board.name_labels
        self.count_labels = self.board.count_labels
        self.root_layout.addLayout(self.content_layout)
        self._update_played_cards_visibility()

        # 独立多进程推理 worker
        self.worker = InferenceWorker(self.layout_name, config_store=self.config_store)
        self.worker.result_ready.connect(self.on_result_ready)
        self.worker.performance_ready.connect(self.on_performance_ready)
        self.worker.diagnostic_status_changed.connect(self.on_diagnostic_status)
        self.worker.model_loading_changed.connect(self.on_model_loading_changed)
        self.worker.error.connect(self.on_worker_error)
        self.worker.screenshot_ready.connect(self.on_screenshot_ready)
        self.worker.finished.connect(self.on_worker_finished)

        self._screenshot_preview: ScreenshotPreviewDialog | None = None
        self._preview_requested = self.config.show_current_screenshot
        self._diagnostic_status: dict[str, object] = {}
        self._diagnostic_warning = ""
        self._diagnostic_notice = ""
        self._layout_status = ""
        self._status_error = ""
        self._closing = False

        self._busy = False
        self._last_cycle_start = time.perf_counter()
        self._last_round_ms = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(int(self.detect_interval_sec * 1000))
        self.timer.timeout.connect(self.request_one_update)

        self.dialog_coordinator = DialogCoordinator(
            self,
            layout_editor_factory=lambda *args, **kwargs: LayoutEditorDialog(*args, **kwargs),
            auto_layout_factory=lambda *args, **kwargs: AutoLayoutDialog(*args, **kwargs),
            window_titles_provider=lambda: list_visible_window_titles(),
        )
        self.settings_controller = SettingsController(self.worker, self)
        self.settings_controller.failed.connect(self._on_settings_error)
        self.settings_controller.applied.connect(self._refresh_open_settings)
        self.worker.state_changed.connect(self.on_worker_state_changed)
        self.worker.layout_status_changed.connect(self.on_layout_status_changed)
        self.worker.start()
        self._apply_panel_arrangement()
        if self._tracking_started:
            self._apply_screenshot_preview_visibility()

    @property
    def config(self) -> AppConfig:
        """返回当前配置管家中的最新不可变配置快照。"""
        return self.config_store.current

    @property
    def displayed_layout_name(self) -> str:
        """返回优先体现最新在途切换请求的当前展示布局名。"""
        return str(self.settings_controller.value_for_display("current_layout", self.layout_name))

    # ------------------------------------------------------------------
    # 配置大厅与子对话框生命周期
    # ------------------------------------------------------------------

    def attach_launcher(self, launcher: LauncherWindow) -> None:
        """绑定现代化配置大厅，接管启动流转与左上角齿轮入口。

        Args:
            launcher: 顶层配置大厅窗口实例。
        """
        self._launcher = launcher
        launcher.start_tracking_requested.connect(self.enter_tracking_mode)
        launcher.launcher_hidden.connect(self._on_launcher_hidden)
        launcher.launcher_exit_requested.connect(self.close)
        launcher.update_worker_status(self.worker.state, self.worker.is_loading_model)

    def _ensure_launcher(self) -> LauncherWindow:
        """按需懒加载配置大厅，保证独立创建 ``CardUI`` 时点击设置也能正常打开。"""
        if self._launcher is None or not is_widget_alive(self._launcher):
            from ui.windows.launcher_window import LauncherWindow

            launcher = LauncherWindow(self, config_store=self.config_store)
            self.attach_launcher(launcher)
        assert self._launcher is not None
        return self._launcher

    def enter_tracking_mode(self) -> None:
        """从配置大厅进入悬浮记牌器模式，恢复置顶并立刻启动定时检测。"""
        self._tracking_started = True
        self._is_settings_open = False
        if self._launcher is not None and is_widget_alive(self._launcher):
            self._launcher.set_tracking_active(True)
            self._launcher.hide()
        self.show()
        self.raise_()
        self.activateWindow()
        self._apply_always_on_top_state(self.config.always_on_top)
        self._apply_screenshot_preview_visibility()
        self._start_timer_if_allowed()

    def _on_launcher_hidden(self) -> None:
        """配置大厅隐藏返回悬浮记牌器后恢复主窗置顶与定时检测。"""
        self._is_settings_open = False
        if not self._closing:
            self._apply_always_on_top_state(self.config.always_on_top)
            self._start_timer_if_allowed()

    @property
    def _is_settings_open(self) -> bool:
        """返回当前是否存在未关闭的配置大厅会话。"""
        return self.dialog_coordinator.is_settings_open

    @_is_settings_open.setter
    def _is_settings_open(self, value: bool) -> None:
        """更新配置大厅打开标志。"""
        self.dialog_coordinator.is_settings_open = bool(value)

    @property
    def _active_layout_editor(self) -> LayoutEditorDialog | None:
        """返回当前打开的手动布局编辑器引用。"""
        return self.dialog_coordinator.active_layout_editor

    @_active_layout_editor.setter
    def _active_layout_editor(self, value: LayoutEditorDialog | None) -> None:
        """设置当前打开的手动布局编辑器引用。"""
        self.dialog_coordinator.active_layout_editor = value

    @property
    def _active_auto_layout_dialog(self) -> AutoLayoutDialog | None:
        """返回当前打开的自动布局对话框引用。"""
        return self.dialog_coordinator.active_auto_layout_dialog

    @_active_auto_layout_dialog.setter
    def _active_auto_layout_dialog(self, value: AutoLayoutDialog | None) -> None:
        """设置当前打开的自动布局对话框引用。"""
        self.dialog_coordinator.active_auto_layout_dialog = value

    def on_settings_clicked(self) -> None:
        """点击设置按钮时打开配置大厅；已有子编辑器打开时直接置前。"""
        if self.dialog_coordinator.activate_active_editor():
            return
        launcher = self._ensure_launcher()
        self._is_settings_open = True
        launcher.set_tracking_active(self._tracking_started)
        launcher.refresh_from_settings()
        if bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
            self._apply_always_on_top_state(False)
        launcher.show()
        launcher.raise_()
        launcher.activateWindow()

    def _refresh_open_settings(self) -> None:
        """将已确认的运行设置同步到配置大厅。"""
        if self._launcher is not None and is_widget_alive(self._launcher):
            self._launcher.refresh_from_settings()

    def on_layout_editor_clicked(self, host_window: QWidget, layout_name: str | None = None) -> None:
        """非模态打开手动布局编辑器，期间临时隐藏宿主窗口，关闭后恢复。

        Args:
            host_window: 发起编辑的宿主窗口。
            layout_name: 点击编辑的手动布局名称；None 为新建。
        """
        self.dialog_coordinator.open_layout_editor(host_window, layout_name)

    def on_auto_layout_clicked(self, host_window: QWidget, layout_name: str | None = None) -> None:
        """非模态创建或编辑自动布局，期间临时隐藏宿主窗口，后端确认后保存。

        Args:
            host_window: 发起编辑的宿主窗口。
            layout_name: 已有自动布局名称，None 为新建。
        """
        self.dialog_coordinator.open_auto_layout(host_window, layout_name)

    def submit_auto_layout(self, name: str, title: str) -> bool:
        """校验并提交新建或编辑的自动布局，待后端确认后原子保存。

        Args:
            name: 自动布局名称。
            title: 目标游戏窗口标题。

        Returns:
            已保存或已入队提交时为 True，失败时为 False。
        """
        if self._closing:
            return False
        try:
            config = self.config_store.validate_layout({"window_title": title, "mode": "auto", "layout": {}})
            applied = self.settings_controller.apply(
                save=lambda: self.config_store.save_window_layout(name, title, {}, mode="auto"),
                request=lambda: self.worker.switch_layout(name, config),
                after=lambda: self._apply_layout_selection(name),
                setting=("current_layout", name),
            )
            if applied and self.worker.state in ("starting", "ready"):
                self._refresh_open_settings()
            return applied
        except Exception as exc:
            self._on_settings_error(f"无法创建自动布局: {exc}")
            return False

    # ------------------------------------------------------------------
    # 标题栏状态与布局操作
    # ------------------------------------------------------------------

    @Slot(str)
    def on_layout_status_changed(self, message: str) -> None:
        """显示自动定位进度及归属不确定状态。

        Args:
            message: 来自推理进程的布局状态；手动模式为空。
        """
        self._layout_status = message
        if self.worker.state == "ready":
            self._status_error = ""
            self._refresh_title_status()

    def _refresh_title_status(self) -> None:
        """全部状态只在顶部显示，优先故障并在悬停详情中保留并存告警。"""
        alerts = [item for item in (self._status_error, self._diagnostic_warning, self._diagnostic_notice) if item]
        failed = self.worker.state == 'failed'
        self.btn_retry.setVisible(failed)
        if self._status_error or failed:
            text = '识别异常' if self._status_error else '识别已停止'
            if not self._status_error:
                alerts.insert(0, '识别已停止，请点击顶部“重启”恢复')
        elif self.worker.is_loading_model:
            text = '首次可能较久'
            alerts.insert(0, '正在加载模型。首次需要转换ONNX或TensorRT时可能较久，请稍候。')
        elif self._diagnostic_warning:
            text = '诊断暂停' if self._diagnostic_status.get('state') == 'paused' else '日志异常'
        elif self._diagnostic_notice:
            text = '诊断暂缓'
        else:
            detail = self._layout_status if self.config.show_layout_status else ''
            self.title_bar.set_layout_status(compact_layout_status(detail), detail)
            return
        self.title_bar.set_layout_status(text, '\n\n'.join(alerts))

    def on_layout_delete_clicked(self, host_window: QWidget, layout_name: str) -> bool:
        """删除当前布局前先确认替代布局可用。

        Args:
            host_window: 当前宿主窗口。
            layout_name: 待删除名称。

        Returns:
            已完成删除或已提交必要切换时为 True。
        """
        del host_window
        names = list(self.config.window_layouts)
        if layout_name not in names or len(names) <= 1:
            self._on_settings_error("布局不存在或只剩最后一个布局。")
            return False
        request = None
        replacement = self.displayed_layout_name
        after = self._refresh_open_settings
        setting: tuple[str, object] | None = None
        if layout_name in (self.layout_name, self.displayed_layout_name):
            replacement = next(name for name in names if name != layout_name)
            request = lambda: self.worker.switch_layout(replacement)
            after = lambda: self._apply_layout_selection(replacement)
            setting = ("current_layout", replacement)
        applied = self.settings_controller.apply(
            save=lambda: self._delete_saved_layout(layout_name),
            request=request,
            after=after,
            setting=setting,
        )
        if applied and request is not None and self.worker.state in ("starting", "ready"):
            self._refresh_open_settings()
        return applied

    def _delete_saved_layout(self, name: str) -> None:
        """通过统一配置管家删除布局并顺带清理本机参考图缓存。

        Args:
            name: 待删除名称。

        Raises:
            ValueError: 布局不存在、只剩一个布局或配置损坏。
            OSError: 配置读写失败。
        """
        self.config_store.delete_window_layout(name)
        try:
            delete_reference_images(name, config_store=self.config_store)
        except (OSError, ValueError):
            pass

    def on_pause_clicked(self) -> None:
        """切换检测暂停状态，并更新标题栏图标。"""
        if self.is_paused:
            self.is_paused = False
            self.title_bar.set_paused(False)
            self._start_timer_if_allowed()
            self._touch_no_target_time()
            print("检测已恢复")
        else:
            self._stop_timer_if_exists()
            self.is_paused = True
            self.title_bar.set_paused(True)
            print("检测已暂停")

    def _touch_no_target_time(self) -> None:
        """通知子进程刷新 no_target_time，避免暂停或交互后立即触发超时重置。"""
        if hasattr(self, 'worker'):
            self.worker.touch_time()

    def _start_timer_if_allowed(self) -> None:
        """服务就绪、已进入记牌且用户未暂停时启动检测。"""
        if (
            hasattr(self, "timer")
            and self._tracking_started
            and self.worker.state == "ready"
            and not self.is_paused
            and not self.timer.isActive()
        ):
            self.timer.start()

    def _stop_timer_if_exists(self) -> None:
        """安全停止定时器。"""
        if hasattr(self, 'timer'):
            self.timer.stop()

    @Slot()
    def request_one_update(self) -> None:
        """只有请求真正入队时才进入 busy 状态。"""
        if self._busy or self.is_paused:
            return
        self._last_cycle_start = time.perf_counter()
        self._busy = self.worker.request_detect()

    @Slot(dict, dict, float)
    def on_result_ready(
        self,
        remain_cards: dict[str, int],
        zone_cards: dict[str, list[list[str]]],
        inference_ms: float,
    ) -> None:
        """收到 worker 识别结果后增量刷新标题耗时与余牌/出牌面板。

        Args:
            remain_cards: 各牌点剩余数量。
            zone_cards: 各区域已经确认的出牌历史。
            inference_ms: 当轮模型调用耗时，单位毫秒。
        """
        self._last_round_ms = (time.perf_counter() - self._last_cycle_start) * 1000
        if self.config.show_timing:
            self._set_window_caption(
                f"Han记牌器 · 推理{inference_ms:.0f}ms · 整轮{self._last_round_ms:.0f}ms",
            )
        else:
            self._set_window_caption("Han记牌器")
        self.board.update_state(remain_cards, zone_cards)

    def _reset_ui_to_total(self) -> None:
        """把 UI 余牌显示恢复为整副初始值并清空出牌历史。"""
        self.board.reset_to_total()

    def on_reset_clicked(self) -> None:
        """等待重置回执后清空显示；服务故障时改为重启。"""
        if self.worker.state in ("failed", "stopped"):
            self.on_restart_clicked()
            return
        self.settings_controller.apply(
            save=lambda: None,
            request=self.worker.request_reset,
            after=self._reset_ui_to_total,
        )

    # ------------------------------------------------------------------
    # 设置变更统一分发（收拢重复的布尔与枚举选项回调）
    # ------------------------------------------------------------------

    def _apply_setting(
        self,
        key: str,
        value: object,
        runtime_key: str | None = None,
        after: Callable[[], None] | None = None,
    ) -> None:
        """将设置变更交由 ``SettingsController`` 统一完成回执确认与原子写盘。

        Args:
            key: 持久化配置字段名。
            value: 新值。
            runtime_key: 需同步到子进程的大写属性名；纯 UI 设置为 None。
            after: 保存成功后的 UI 刷新回调。
        """
        request = (lambda: self.worker.update_settings({runtime_key: value})) if runtime_key is not None else None
        self.settings_controller.apply(
            lambda: self.config_store.update_setting(key, value),
            request,
            after,
            setting=(key, value),
        )

    def _apply_bool_setting(
        self,
        index: int,
        key: str,
        runtime_key: str | None = None,
        after: Callable[[], None] | None = None,
        *,
        skip_same: object = _UNSET,
    ) -> None:
        """统一校验 0/1 开关索引并提交布尔设置变更。

        Args:
            index: 0（关）或 1（开）。
            key: 持久化配置字段名。
            runtime_key: 可选子进程运行态属性名。
            after: 保存成功后的 UI 刷新回调。
            skip_same: 若提供且与新值相同，则忽略本次冗余提交。
        """
        if index not in (0, 1):
            return
        value = bool(index)
        if skip_same is not _UNSET and value == skip_same:
            return
        self._apply_setting(key, value, runtime_key, after)

    def _apply_indexed_setting(
        self,
        index: int,
        key: str,
        options: Sequence[object],
        runtime_key: str | None = None,
        after: Callable[[], None] | None = None,
        *,
        skip_same: object = _UNSET,
    ) -> None:
        """统一校验下拉/分段下标并提交对应选项值。

        Args:
            index: 选项列表下标。
            key: 持久化配置字段名。
            options: 有效候选值序列。
            runtime_key: 可选子进程运行态属性名。
            after: 保存成功后的 UI 刷新回调。
            skip_same: 若提供且与选中值相同，则忽略本次冗余提交。
        """
        if not 0 <= index < len(options):
            return
        value = options[index]
        if skip_same is not _UNSET and value == skip_same:
            return
        self._apply_setting(key, value, runtime_key, after)

    def on_layout_changed(self, layout_name: str) -> None:
        """提交选中的命名布局，成功后确认选择并清空牌局。

        Args:
            layout_name: 已保存的自动或手动布局名称。
        """
        layout_config = self.config.window_layouts.get(layout_name)
        if not isinstance(layout_config, dict):
            return
        try:
            validated_layout = self.config_store.validate_layout(layout_config)
        except (TypeError, ValueError) as exc:
            self._on_settings_error(f'布局内容无效：{exc}')
            return
        applied = self.settings_controller.apply(
            save=lambda: self.config_store.save_current_layout(layout_name),
            request=lambda: self.worker.switch_layout(layout_name, validated_layout),
            after=lambda: self._apply_layout_selection(layout_name),
            setting=("current_layout", layout_name),
        )
        if applied and self.worker.state in ("starting", "ready"):
            self._refresh_open_settings()

    def on_device_changed(self, index: int) -> None:
        """设备切换成功后再保存，并重置记牌显示。

        Args:
            index: 0 为 CPU，1 为 CUDA GPU。
        """
        if index not in (0, 1):
            return
        device = ("cpu", "cuda")[index]
        self.settings_controller.apply(
            save=lambda: self.config_store.update_setting("device_choice", device),
            request=lambda: self.worker.switch_device(device),
            after=self._reset_ui_to_total,
            setting=("device_choice", device),
        )

    def on_model_changed(self, index: int) -> None:
        """模型切换成功后保存，并重置记牌显示。

        Args:
            index: 模型目录列表下标。
        """
        models = self.config_store.available_models()
        if not 0 <= index < len(models):
            return
        name = models[index]
        applied = self.settings_controller.apply(
            save=lambda: self.config_store.update_setting("yolo_model_name", name),
            request=lambda: self.worker.switch_model(name),
            after=self._reset_ui_to_total,
            setting=("yolo_model_name", name),
        )
        if applied and self.worker.state in ("starting", "ready"):
            self._refresh_open_settings()

    def on_layout_reference_limit_changed(self, index: int) -> None:
        """保存每个手动布局保留的参考截图张数，并裁剪超额的旧参考图。

        Args:
            index: 保留张数下拉选项索引（5～15 张）。
        """
        options = LAYOUT_REFERENCE_LIMIT_OPTIONS
        if not 0 <= index < len(options):
            return
        limit = int(options[index])

        def _prune_safely() -> None:
            try:
                prune_all_reference_images(limit, config_store=self.config_store)
            except (OSError, ValueError):
                pass

        self._apply_setting("layout_reference_limit", limit, after=_prune_safely)

    def on_interval_changed(self, index: int) -> None:
        """更新检测间隔并刷新 UI 定时器。"""
        self._apply_indexed_setting(index, "detect_interval_sec", INTERVAL_VALUES, after=self._apply_interval)

    def on_confidence_changed(self, index: int) -> None:
        """更新 YOLO 推理置信度阈值。"""
        self._apply_indexed_setting(
            index, "yolo_confidence_threshold", CONFIDENCE_OPTIONS, "YOLO_CONFIDENCE_THRESHOLD",
        )

    def on_reset_time_changed(self, index: int) -> None:
        """更新无手牌结束等待时长。"""
        self._apply_indexed_setting(index, "reset_time", RESET_TIME_OPTIONS, "RESET_TIME")

    def on_frame_length_changed(self, index: int) -> None:
        """更新连续帧确认阈值。"""
        self._apply_indexed_setting(index, "frame_length", FRAME_LENGTH_OPTIONS, "FRAME_LENGTH")

    def on_manual_inference_changed(self, index: int) -> None:
        """切换手动布局检测方式（0 拼图 / 1 原图），不清空当前牌局。"""
        self._apply_indexed_setting(
            index, "packed_inference", (True, False), "PACKED_INFERENCE", after=self._clear_input_preview,
        )

    def on_opening_trigger_changed(self, index: int) -> None:
        """切换开局触发方式（0 仅底牌 / 1 仅手牌），不清空当前牌局。"""
        self._apply_indexed_setting(index, "opening_trigger", ("bottom_only", "hand_only"), "OPENING_TRIGGER")

    @Slot(int)
    def on_panel_arrangement_changed(self, index: int) -> None:
        """原子保存上下/左右界面排列，不向推理进程发命令或清牌局。"""
        self._apply_indexed_setting(
            index,
            "panel_arrangement",
            ("vertical", "horizontal"),
            after=self._apply_panel_arrangement,
            skip_same=self.config.panel_arrangement,
        )

    def on_always_on_top_changed(self, index: int) -> None:
        """保存置顶偏好；配置大厅打开期间延后至返回记牌器再生效。"""
        self._apply_bool_setting(
            index,
            "always_on_top",
            after=lambda: None if self._is_settings_open else self._apply_always_on_top_state(self.config.always_on_top),
            skip_same=self.config.always_on_top,
        )

    def on_skip_launcher_changed(self, index: int) -> None:
        """保存「下次启动跳过配置大厅」偏好。"""
        self._apply_bool_setting(index, "skip_launcher")

    def on_show_played_cards_changed(self, index: int) -> None:
        """保存并切换出牌记录面板显示。"""
        self._apply_bool_setting(index, "show_played_cards", after=self._apply_played_visibility)

    def on_show_layout_status_changed(self, index: int) -> None:
        """保存布局提示开关，故障告警不受该开关影响。"""
        self._apply_bool_setting(index, "show_layout_status", after=self._refresh_title_status)

    def on_show_timing_changed(self, index: int) -> None:
        """保存并刷新标题栏耗时展示。"""
        self._apply_bool_setting(index, "show_timing", after=self._apply_timing_visibility)

    def on_show_current_screenshot_changed(self, index: int) -> None:
        """立即保存主界面预览偏好，再同步子进程截图传输开关。"""
        self._apply_bool_setting(index, "show_current_screenshot", after=self._apply_screenshot_preference)

    def on_debug_mode_changed(self, index: int) -> None:
        """同步终端调试日志开关。"""
        self._apply_bool_setting(index, "debug_mode", "DEBUG_MODE")

    @Slot(int)
    def on_full_diagnostics_changed(self, index: int) -> None:
        """经后端回执与原子保存切换完整诊断。"""
        self._apply_bool_setting(index, "full_diagnostics", "FULL_DIAGNOSTICS")

    @Slot(float)
    def on_diagnostic_disk_changed(self, value: float) -> None:
        """经回执与原子保存更新诊断磁盘配额。

        Args:
            value: 用户选择的 GiB 额度。
        """
        self._apply_setting("diagnostic_disk_gib", value, "DIAGNOSTIC_DISK_GIB")

    # ------------------------------------------------------------------
    # 置顶、预览、诊断状态与性能提示
    # ------------------------------------------------------------------

    def _apply_always_on_top_state(self, always_on_top: bool, extra_window: QWidget | None = None) -> None:
        """切换置顶时同步主窗口与截图预览窗，保留窗口位置、尺寸和原有显示状态。

        Args:
            always_on_top: 是否置顶。
            extra_window: 可选同步置顶的辅助窗口。
        """
        for widget in (self, self._screenshot_preview, extra_window):
            if widget is None or bool(widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) == always_on_top:
                continue
            geometry = widget.saveGeometry()
            client_geometry = widget.geometry()
            normal = not (widget.isMaximized() or widget.isMinimized() or widget.isFullScreen())
            visible = widget.isVisible()
            widget.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, always_on_top)
            widget.restoreGeometry(geometry)
            if visible:
                widget.show()
            if normal and widget is self:
                # 扩展标题栏在分数 DPI 下整矩形恢复可能漂移 1 像素，分别按 Qt 逻辑尺寸和位置恢复。
                handle = widget.windowHandle()
                if handle is None:
                    widget.setGeometry(client_geometry)
                else:
                    handle.resize(client_geometry.size())
                    handle.setPosition(client_geometry.topLeft())
        self.central_widget.update()

    def _reapply_topmost_if_enabled(self, host_window: QWidget) -> None:
        """非配置会话期间按当前设置恢复置顶，不重复改变已有窗口尺寸。

        Args:
            host_window: 宿主窗口。
        """
        if self._is_settings_open:
            return
        self._apply_always_on_top_state(self.config.always_on_top, host_window)

    def _apply_panel_arrangement(self) -> None:
        """切换两区排列和单边分隔线方向，并按内容重新收拢尺寸。"""
        self._panel_arrangement = self.config.panel_arrangement
        horizontal = self._panel_arrangement == "horizontal"
        self.board.apply_arrangement(self._panel_arrangement, self._show_played_cards)
        self.root_layout.setContentsMargins(0, 0, 0, 1 if horizontal else 4)
        self._fit_main_window(reset_width=True)

    @Slot(dict)
    def on_diagnostic_status(self, status: dict[str, object]) -> None:
        """即使隐藏普通布局提示，也在标题栏展示诊断暂停、暂缓或日志故障。

        Args:
            status: 后台真实运行状态，不改变识别服务生命周期。
        """
        value = status.get('at_monotonic_ns', 0)
        stamp = value if isinstance(value, int) else 0
        if stamp and stamp < int(str(self._diagnostic_status.get('at_monotonic_ns', 0))):
            return
        self._diagnostic_status = dict(status)
        reason = str(status.get('reason', ''))
        warning = (
            '完整诊断已暂停：' + (reason or '未知原因').splitlines()[-1] + '；关闭后重新开启'
            if status.get('state') == 'paused'
            else ''
        )
        notice = (
            '完整诊断暂缓：' + (reason or '保存队列拥堵').splitlines()[-1] + '；队列回落后自动恢复'
            if status.get('state') == 'backpressure'
            else ''
        )
        if status.get('daily_log_error'):
            warning += ' 日常日志写入失败：' + str(status['daily_log_error'])
        self._diagnostic_warning = warning
        self._diagnostic_notice = notice
        self._refresh_title_status()

    def _clear_input_preview(self) -> None:
        """检测方式切换确认后丢弃旧画面。"""
        if self._screenshot_preview is not None:
            self._screenshot_preview.reset_frame('检测方式已切换；关闭设置并继续检测后显示新的完整输入。')

    def _apply_screenshot_preference(self) -> None:
        """按已保存偏好更新预览窗口，后端故障或退出不回滚预览偏好。"""
        self._preview_requested = self.config.show_current_screenshot
        self._apply_screenshot_preview_visibility()
        if self.worker.state in ("starting", "ready"):
            self.settings_controller.apply(
                save=lambda: None,
                request=lambda: self.worker.update_settings({"SHOW_CURRENT_SCREENSHOT": self._preview_requested}),
            )

    def _apply_screenshot_preview_visibility(self) -> None:
        """仅在已开始记牌且预览开关启用时显示截图预览窗口，否则隐藏。"""
        if self._tracking_started and self._preview_requested and self.config.show_current_screenshot:
            self._show_screenshot_preview()
        elif self._screenshot_preview is not None:
            self._screenshot_preview.hide()

    def _show_screenshot_preview(self) -> None:
        """创建或显示截图预览窗口，并按当前置顶状态同步置顶标志。"""
        should_topmost = self.config.always_on_top and not self._is_settings_open
        if self._screenshot_preview is None:
            self._screenshot_preview = ScreenshotPreviewDialog(self)
            self._screenshot_preview.rejected.connect(self._on_screenshot_preview_closed)
            if should_topmost:
                self._screenshot_preview.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        elif bool(self._screenshot_preview.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) != should_topmost:
            geometry = self._screenshot_preview.saveGeometry()
            self._screenshot_preview.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, should_topmost)
            self._screenshot_preview.restoreGeometry(geometry)
        if not self._screenshot_preview.isVisible() and not self._closing:
            self._screenshot_preview.show()

    def _on_screenshot_preview_closed(self) -> None:
        """用户主动关闭预览窗时持久化关闭偏好，并通知子进程停止传图。"""
        if self._closing:
            return
        self._preview_requested = False
        self._apply_setting("show_current_screenshot", False, after=self._apply_screenshot_preference)

    @Slot(bytes, dict)
    def on_screenshot_ready(self, image_data: bytes, regions: dict[str, tuple[float, float, float, float]]) -> None:
        """显示推理进程返回的最新截图。

        Args:
            image_data: JPEG 编码的游戏窗口截图。
            regions: 原图牌区或 packed 前缀裁片边界。
        """
        if (
            self._closing
            or not self._tracking_started
            or not self._preview_requested
            or not self.config.show_current_screenshot
        ):
            return
        self._show_screenshot_preview()
        if self._screenshot_preview is not None:
            if not image_data:
                self._screenshot_preview.reset_frame('当前未取得有效画面，请恢复目标窗口并继续检测。')
                return
            region_labels = {item["key"]: item["label"] for item in settings.LAYOUT_REGIONS}
            self._screenshot_preview.update_image(
                image_data, regions or {}, region_labels, source_description=self._layout_status,
            )

    @Slot(dict)
    def on_performance_ready(self, performance: dict[str, float]) -> None:
        """把分阶段耗时显示在设置按钮悬停提示中。

        Args:
            performance: 当前代次的子进程指标；缺失项不伪装成已测。
        """
        labels = {
            "capture_ms": "截图",
            "prepare_ms": "拼图准备（含规划与裁剪）",
            "plan_ms": "其中：拼图规划",
            "model_ms": "模型调用（含模型内预处理/后处理）",
            "restore_ms": "坐标恢复/去重",
            "preview_ms": "预览编码",
            "layout_save_ms": "布局与记牌",
            "pipeline_ms": "子进程整轮",
            "diagnostic_snapshot_ms": "诊断快照（含图片复制）",
        }
        lines = ["上次检测；主进程整轮耗时另见标题栏"]
        lines.extend(f"{label}：{performance[key]:.1f} ms" for key, label in labels.items() if key in performance)
        if "model_calls" in performance:
            lines.append(f"模型调用次数：{int(performance['model_calls'])}")
        for key, label in (
            ("source_coverage", "裁片覆盖原图"),
            ("source_with_overlap", "含重叠的源面积"),
            ("padding_fraction", "画布未占用面积"),
        ):
            if key in performance:
                lines.append(f"{label}：{performance[key]:.1%}")
        if "tile_count" in performance:
            lines.append(f"拼图块数：{int(performance['tile_count'])}")
        if "region_count" in performance:
            lines.append(f"参与区域：{int(performance['region_count'])}")
        self.btn_settings.setToolTip("\n".join(lines))

    def _apply_layout_selection(self, name: str) -> None:
        """发布已确认的布局并重置显示。

        Args:
            name: 已应用布局名。
        """
        self.layout_name = name
        self._layout_status = ""
        self._refresh_title_status()
        self._reset_ui_to_total()
        self._refresh_open_settings()

    def _apply_interval(self) -> None:
        """从已保存配置刷新定时器。"""
        self.detect_interval_sec = self.config.detect_interval_sec
        self.timer.setInterval(int(self.detect_interval_sec * 1000))

    def _apply_played_visibility(self) -> None:
        """从已保存配置刷新出牌记录显示。"""
        self._show_played_cards = self.config.show_played_cards
        self._update_played_cards_visibility()

    def _set_window_caption(self, caption: str) -> None:
        """窗口保留固定名称，状态与耗时只在应用标题栏绘制一次。

        Args:
            caption: 主窗口需要展示的标题文本。
        """
        self.setWindowTitle("Han记牌器")
        self.setAccessibleName(caption)
        self.title_bar.set_caption(caption)

    # ------------------------------------------------------------------
    # 原生标题栏几何与窗口事件
    # ------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        """窗口显示后读取安全区域，避开右侧系统标题栏按钮。

        Args:
            event: Qt 窗口显示事件。
        """
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None:
            if not self._safe_area_signal_connected:
                handle.safeAreaMarginsChanged.connect(self._update_title_bar_safe_area)
                handle.screenChanged.connect(self._schedule_title_bar_refresh)
                self._safe_area_signal_connected = True
            self._update_title_bar_safe_area(handle.safeAreaMargins())
            clip_native_title_overlay(self)
        self._fit_main_window(shrink=self._initial_size_pending)
        self._title_bar_update_timer.start(0)

    def event(self, event: QEvent) -> bool:
        """阻止 Qt 默认帮助提示自动创建底栏，其余事件保持原有行为。

        Args:
            event: Qt 分发的窗口事件。

        Returns:
            帮助状态事件已接管时为 True，其他事件交由主窗口处理。
        """
        if event.type() == QEvent.Type.StatusTip:
            event.accept()
            return True
        return super().event(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """尺寸变化后重新读取已更新的系统按钮边界。

        Args:
            event: Qt 窗口尺寸事件。
        """
        super().resizeEvent(event)
        if hasattr(self, '_title_bar_update_timer'):
            self._title_bar_update_timer.start(0)

    def _refresh_title_bar_geometry(self) -> None:
        """原生布局生效后更新避让、收拢首显高度并修正分数 DPI 最小尺寸取整。"""
        handle = self.windowHandle()
        if handle is not None:
            self._update_title_bar_safe_area(handle.safeAreaMargins())
            clip_native_title_overlay(self)
        if self._initial_size_pending and self.isVisible():
            self._initial_size_pending = False
            self._fit_main_window()
        if handle is not None and self.isVisible() and not (
            self.isMaximized() or self.isMinimized() or self.isFullScreen()
        ):
            size = self.size().expandedTo(self.minimumSize())
            if size != self.size():
                handle.resize(size)

    @Slot()
    def _schedule_title_bar_refresh(self) -> None:
        """切换屏幕后按新的缩放比例重新设置标题层裁剪区域。"""
        self._title_bar_update_timer.start(0)

    def _update_title_bar_safe_area(self, margins: QMargins) -> None:
        """按系统标题栏高度和安全边距对齐控件、避开系统按钮。

        Args:
            margins: Qt 报告的窗口安全区边距。
        """
        title_height = self.style().pixelMetric(QStyle.PixelMetric.PM_TitleBarHeight, None, self)
        title_button = self.style().pixelMetric(QStyle.PixelMetric.PM_TitleBarButtonSize, None, self)
        self.title_bar.setFixedHeight(max(32, title_height, margins.top()))
        native_width = max(native_caption_button_width(self), 144)
        right_inset = max(margins.right() + 8, native_width + 8, title_button * 3 + 12)
        self.title_bar.set_right_safe_area_inset(right_inset)

    def _apply_timing_visibility(self) -> None:
        """刷新耗时标题，故障状态保持可见。"""
        if self.worker.state == "failed":
            return
        if self.worker.is_loading_model:
            self._set_window_caption("正在加载模型")
            return
        self._set_window_caption(
            "Han记牌器 · 推理--ms · 整轮--ms" if self.config.show_timing else "Han记牌器",
        )

    def _on_settings_error(self, message: str) -> None:
        """设置失败时恢复已确认的控件值并显示原因。

        Args:
            message: 错误详情。
        """
        self._preview_requested = self.config.show_current_screenshot
        self._apply_screenshot_preview_visibility()
        self._refresh_open_settings()
        if self._launcher is not None and is_widget_alive(self._launcher) and self._launcher.isVisible():
            parent_widget: QWidget = self._launcher
        else:
            parent_widget = self
        QMessageBox.warning(parent_widget, "设置未生效", message)

    @Slot(bool)
    def on_model_loading_changed(self, loading: bool) -> None:
        """模型/设备切换时只刷新顶部提示，不释放检测或设置请求。

        Args:
            loading: 是否仍有模型加载请求。
        """
        if loading:
            self._status_error = ""
        self._apply_timing_visibility()
        self._refresh_title_status()
        if self._launcher is not None and is_widget_alive(self._launcher):
            self._launcher.update_worker_status(self.worker.state, self.worker.is_loading_model)

    @Slot(str)
    def on_worker_state_changed(self, state: str) -> None:
        """根据生命周期控制定时器与恢复入口。

        Args:
            state: 推理服务状态。
        """
        self._busy = False
        self.btn_retry.setVisible(state == "failed")
        self._status_error = ""
        self._layout_status = ""
        if state == "ready":
            self._apply_timing_visibility()
            self._start_timer_if_allowed()
        else:
            self.timer.stop()
            labels = {"starting": "正在加载模型…", "failed": "识别已停止，请重启识别", "stopped": "识别已停止"}
            self._set_window_caption(labels[state] if state == "starting" else "Han记牌器  ·  " + labels.get(state, state))
            if state in ("failed", "stopped"):
                self._refresh_open_settings()
        self._refresh_title_status()
        if self._launcher is not None and is_widget_alive(self._launcher):
            self._launcher.update_worker_status(self.worker.state, self.worker.is_loading_model)

    @Slot()
    def on_restart_clicked(self) -> None:
        """重启推理服务并重新初始化牌局显示。"""
        self._busy = False
        self._reset_ui_to_total()
        self.worker.restart()

    def _update_played_cards_visibility(self) -> None:
        """保留出牌标签的布局归属，仅切换可见性。"""
        self.board.update_played_visibility(self._show_played_cards)
        self._apply_panel_arrangement()

    def _fit_main_window(self, shrink: bool = True, *, reset_width: bool = False) -> None:
        """按整个主窗口计算高度，重显窗口时保留用户已调整的尺寸。

        Args:
            shrink: 是否按内容收起高度；首次显示为 True，后续重显/置顶重建为 False。
            reset_width: 用户主动切换显示排列或显隐时按新布局收拢宽度。
        """
        previous_width = self.width()
        self.setMinimumSize(0, 0)
        self.central_widget.updateGeometry()
        self.root_layout.invalidate()
        self.root_layout.activate()
        layout = self.layout()
        if layout is not None:
            layout.invalidate()
            layout.activate()
        minimum = self.minimumSizeHint()
        base_width = (
            HORIZONTAL_WINDOW_WIDTH
            if self._panel_arrangement == 'horizontal' and self._show_played_cards
            else COMPACT_WINDOW_WIDTH
        )
        base_height = 80 if self._panel_arrangement == 'horizontal' else 100
        self.setMinimumSize(max(base_width, minimum.width()), max(base_height, minimum.height()))
        height = max(base_height, self.sizeHint().height(), 0 if shrink else self.height())
        self.resize(self.minimumWidth() if reset_width else max(previous_width, self.minimumWidth()), height)

    @Slot(str)
    def on_worker_error(self, err_text: str) -> None:
        """显示推理错误，保留详情供排查。

        Args:
            err_text: 错误详情。
        """
        print("Worker error:\n", err_text)
        self._status_error = err_text.strip() or "识别失败"
        self._refresh_title_status()

    @Slot()
    def on_worker_finished(self) -> None:
        """一轮检测结束后解除 busy；若本轮耗时已达到检测间隔则立刻派发下一帧，避免空等整拍。"""
        self._busy = False
        if self.worker.state == "ready" and not self.is_paused and self.timer.isActive():
            elapsed_ms = (time.perf_counter() - self._last_cycle_start) * 1000
            interval_ms = max(1, int(self.detect_interval_sec * 1000))
            if elapsed_ms >= interval_ms:
                self.timer.start(interval_ms)
                QTimer.singleShot(0, self.request_one_update)

    def closeEvent(self, event: QCloseEvent) -> None:
        """关闭主窗口时联动关闭配置大厅与编辑器；若编辑器有未保存修改且用户取消则拦截退出。

        Args:
            event: Qt 关闭事件。
        """
        if self._launcher is not None and is_widget_alive(self._launcher):
            if not self._launcher.confirm_close_active_editor():
                event.ignore()
                return
        if not self.dialog_coordinator.close_dialogs_for_exit():
            event.ignore()
            return
        self._closing = True
        if self._launcher is not None and is_widget_alive(self._launcher):
            self._launcher.hide()
            self._launcher.deleteLater()
            self._launcher = None
        if self._screenshot_preview is not None:
            self._screenshot_preview.hide()
        self.timer.stop()
        if hasattr(self, 'worker'):
            self.worker.stop()
        super().closeEvent(event)
