"""管理推理进程生命周期、命令回执和过期检测结果。"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from copy import deepcopy
import multiprocessing as mp
from multiprocessing.queues import Queue
import queue
from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot

from config import settings
from config.app_config import ConfigStore
from core.controller_process import run_controller_loop
from core.inference_protocol import Command, Response

_MODEL_COMMANDS = frozenset(("switch_model", "switch_device"))

class InferenceWorker(QObject):
    """主进程中的推理服务；每次启动使用新队列。

    Attributes:
        result_ready: 有效检测结果信号。
        error: 检测或进程故障的可读说明。
        finished: 一次检测结束，通知 UI 释放 busy。
        state_changed: stopped/starting/ready/failed 生命周期状态。
        command_completed: 请求编号、命令名、成功标志和错误说明。
        layout_status_changed: 当前代次的自动布局进度或歧义说明。
        screenshot_ready: 当前截图 JPEG 数据及自动布局返回的区域边界。
        performance_ready: 当前代次的分阶段耗时，不含图像。
        diagnostic_status_changed: 保存线程的纯数据状态，不能解锁检测。
        model_loading_changed: 模型/设备切换的加载提示，不改变busy或命令回执。
        state: 当前生命周期状态。
    """

    result_ready = Signal(dict, dict, float)
    error = Signal(str)
    finished = Signal()
    state_changed = Signal(str)
    command_completed = Signal(int, str, bool, str)
    layout_status_changed = Signal(str)
    screenshot_ready = Signal(bytes, dict)
    performance_ready = Signal(dict)
    diagnostic_status_changed = Signal(dict)
    model_loading_changed = Signal(bool)
    _inbox_ready = Signal()

    def __init__(
        self,
        layout_name: str,
        parent: QObject | None = None,
        *,
        config_store: ConfigStore | None = None,
    ) -> None:
        """创建服务，启动前不分配跨进程资源。

        Args:
            layout_name: 初始布局名。
            parent: Qt 父对象。
            config_store: 可选配置管家；省略时使用进程默认配置管家。
        """
        super().__init__(parent)
        self._config_store: ConfigStore = config_store if config_store is not None else settings.get_store()
        self._layout_name = layout_name
        self._cmd_queue: Queue[Command | None] | None = None
        self._result_queue: Queue[Response] | None = None
        self._process: mp.Process | None = None
        self._pending: dict[int, Command] = {}
        self._next_id = 0
        self._generation = 0
        self.state = "stopped"
        self._inbox: deque[Response | Exception] = deque()
        self._inbox_lock = Lock()
        self._reader_stop: Event | None = None
        self._reader_queue: Queue[Response | None] | None = None
        self._reader_thread: Thread | None = None
        self._inbox_ready.connect(self._poll_result, Qt.ConnectionType.QueuedConnection)
        # 保留低频看门狗定时器用于检测子进程无回执静默退出；正常回执由接收线程即时唤醒。
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(100)
        self._poll_timer.timeout.connect(self._poll_result)

    @property
    def is_loading_model(self) -> bool:
        """返回是否正在启动或仍有模型/设备切换待完成，不触碰请求状态。"""
        return self.state == 'starting' or (self.state == 'ready' and
                any(command.name in _MODEL_COMMANDS for command in self._pending.values()))

    def _set_state(self, state: str) -> None:
        """发布生命周期变更。

        Args:
            state: 新状态。
        """
        if self.state != state:
            self.state = state
            self.state_changed.emit(state)

    def start(self) -> None:
        """从主进程已确认的设置启动服务，失败通过信号报告。"""
        if self.state in ("starting", "ready"):
            return
        self._cleanup_session()
        self._layout_name = self._config_store.current.current_layout or self._layout_name
        self._generation += 1
        self._set_state("starting")
        try:
            self._cmd_queue = mp.Queue()
            self._result_queue = mp.Queue()
            self._process = mp.Process(
                target=run_controller_loop,
                args=(self._cmd_queue, self._result_queue, self._layout_name,
                      self._config_store.runtime_snapshot()),
                daemon=True,
            )
            self._process.start()
            self._start_reader(self._result_queue)
            self._poll_timer.start()
        except Exception as exc:
            self.fail(f"启动推理进程失败: {exc}")

    def _start_reader(self, result_queue: Queue[Response | None]) -> None:
        """启动轻量阻塞收件线程，子进程结果到达时即时通过 Qt 信号唤醒主线程。

        Args:
            result_queue: 当前子进程的结果队列。
        """
        stop_event = Event()
        self._reader_stop = stop_event
        self._reader_queue = result_queue
        thread = Thread(
            target=self._reader_loop,
            args=(result_queue, stop_event),
            name="HanResultReceiver",
            daemon=True,
        )
        self._reader_thread = thread
        thread.start()

    def _stop_reader(self) -> None:
        """发送退出哨兵即时唤醒并停止收件线程，同时清空残余内存收件箱。"""
        stop_event = self._reader_stop
        reader_queue = self._reader_queue
        thread = self._reader_thread
        self._reader_stop = None
        self._reader_queue = None
        self._reader_thread = None
        if stop_event is not None:
            stop_event.set()
        if reader_queue is not None:
            try:
                reader_queue.put_nowait(None)
            except (OSError, ValueError, queue.Full):
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.3)
        with self._inbox_lock:
            self._inbox.clear()

    def _emit_inbox_ready(self, stop_event: Event) -> None:
        """安全唤醒主线程消费收件箱，避免窗口或对象已销毁时后台线程抛出异常。

        Args:
            stop_event: 当前收件线程的停止标志。
        """
        if stop_event.is_set():
            return
        try:
            self._inbox_ready.emit()
        except RuntimeError:
            pass

    def _reader_loop(self, result_queue: Queue[Response | None], stop_event: Event) -> None:
        """阻塞等待结果队列并在收到消息后立刻向主线程发出唤醒信号，零定时空转。

        Args:
            result_queue: 绑定的结果队列。
            stop_event: 停止标志，置位后退出循环。
        """
        while not stop_event.is_set():
            try:
                response = result_queue.get()
            except (OSError, EOFError, ValueError) as exc:
                if not stop_event.is_set():
                    with self._inbox_lock:
                        self._inbox.append(exc)
                    self._emit_inbox_ready(stop_event)
                break
            if response is None or stop_event.is_set():
                break
            with self._inbox_lock:
                self._inbox.append(response)
            self._emit_inbox_ready(stop_event)

    def _cleanup_session(self) -> None:
        """回收当前会话的定时器、收件线程、子进程与跨进程队列，不对外广播状态。"""
        self._poll_timer.stop()
        self._stop_reader()
        self._pending.clear()
        process = self._process
        if process is not None:
            if process.is_alive():
                try:
                    if self._cmd_queue is not None:
                        self._cmd_queue.put_nowait(None)
                except (OSError, ValueError, queue.Full):
                    pass
                process.join(timeout=2)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=1)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=1)
            if not process.is_alive():
                process.close()
            self._process = None
        for channel in (self._cmd_queue, self._result_queue):
            if channel is not None:
                # 子进程可能已死，不等待 feeder 将剩余数据写入无人读取的管道。
                channel.cancel_join_thread()
                channel.close()
        self._cmd_queue = None
        self._result_queue = None

    def stop(self) -> None:
        """停止进程并丢弃会话队列，避免重启消费旧命令。"""
        self._cleanup_session()
        self._set_state("stopped")

    def restart(self) -> None:
        """重建进程和队列；新的牌局状态从头初始化，不中途闪现已停止状态。"""
        self._cleanup_session()
        self.state = "stopped"
        self.start()

    def is_alive(self) -> bool:
        """返回子进程是否存活。

        Returns:
            子进程存在且存活时为 True。
        """
        return self._process is not None and self._process.is_alive()

    def can_detect(self) -> bool:
        """只在就绪且无未完成命令时允许新检测。

        Returns:
            是否可派发一轮检测。
        """
        return self.state == "ready" and self.is_alive() and not self._pending

    def _submit(self, name: str, payload: object = None, invalidate: bool = False) -> int | None:
        """复制命令参数并入队，发送失败进入故障状态。

        Args:
            name: 命令名。
            payload: 可序列化参数。
            invalidate: 是否使之前派发的检测结果过期。

        Returns:
            请求编号；服务不可用或入队失败时返回 None。
        """
        if self.state not in ("starting", "ready") or self._cmd_queue is None:
            return None
        if not self.is_alive():
            self.fail("推理进程已退出，请点击“重启识别”恢复。")
            return None
        if invalidate:
            self._generation += 1
        self._next_id += 1
        copied_payload = (
            payload
            if payload is None or isinstance(payload, (str, int, float, bool))
            else deepcopy(payload)
        )
        command = Command(self._next_id, self._generation, name, copied_payload)
        try:
            self._cmd_queue.put_nowait(command)
        except (OSError, ValueError, queue.Full) as exc:
            self.fail(f"发送推理命令失败: {exc}")
            return None
        self._pending[command.request_id] = command
        if name in _MODEL_COMMANDS:
            self.model_loading_changed.emit(True)
        return command.request_id

    def request_detect(self) -> bool:
        """尝试派发检测。

        Returns:
            请求已发送时为 True，UI 据此设置 busy。
        """
        return self.can_detect() and self._submit("detect") is not None

    def request_reset(self) -> int | None:
        """重置牌局并使在途检测过期。

        Returns:
            请求编号，服务不可用时为 None。
        """
        return self._submit("reset", invalidate=True)

    def switch_layout(self, layout_name: str, layout_config: settings.LayoutConfig | None = None) -> int | None:
        """发送完整布局，支持运行中新增或编辑布局。

        Args:
            layout_name: 主进程中的布局名。
            layout_config: 尚未保存的新布局，省略时读取已保存布局。

        Returns:
            请求编号，服务不可用时为 None。

        Raises:
            KeyError: 布局不存在。
            TypeError: 布局内容类型错误。
            ValueError: 布局内容无效。
        """
        config = self._config_store.validate_layout(
            self._config_store.current.window_layouts[layout_name] if layout_config is None else layout_config
        )
        return self._submit("switch_layout", {"name": layout_name, "config": config}, invalidate=True)

    def switch_model(self, model_name: str) -> int | None:
        """提交模型切换。

        Args:
            model_name: 模型目录名。

        Returns:
            请求编号，服务不可用时为 None。
        """
        return self._submit("switch_model", model_name, invalidate=True)

    def switch_device(self, device_name: str) -> int | None:
        """提交设备切换。

        Args:
            device_name: cpu 或 cuda。

        Returns:
            请求编号，服务不可用时为 None。
        """
        return self._submit("switch_device", device_name, invalidate=True)

    def update_settings(self, updates: Mapping[str, object]) -> int | None:
        """提交热更新设置。

        Args:
            updates: 运行时属性到新值的映射。

        Returns:
            请求编号，服务不可用时为 None。
        """
        return self._submit("update_settings", dict(updates), invalidate=True)

    def touch_time(self) -> None:
        """排入时间刷新，避免暂停或设置关闭后立即超时。"""
        self._submit("touch_time")

    def fail(self, message: str) -> None:
        """停止派发和轮询，并通知仍存活的子进程退出释放显存与 CPU，保留故障状态供手动恢复。

        Args:
            message: 显示给用户的故障原因。
        """
        if self.state == "failed":
            return
        self._poll_timer.stop()
        self._stop_reader()
        self._pending.clear()
        if self._process is not None and self._process.is_alive() and self._cmd_queue is not None:
            try:
                self._cmd_queue.put_nowait(None)
            except (OSError, ValueError, queue.Full):
                pass
        self._set_state("failed")
        self.finished.emit()
        self.error.emit(message)

    def _next_response(self) -> Response | None:
        """优先取出事件收件箱中的回执；仅在未启动收件线程时直读结果队列，保证严格 FIFO。

        Returns:
            下一条待处理回执；当前为空时返回 None。

        Raises:
            OSError: 队列底层句柄错误。
            EOFError: 管道意外关闭。
            ValueError: 队列已关闭。
        """
        with self._inbox_lock:
            if self._inbox:
                item = self._inbox.popleft()
                if isinstance(item, Exception):
                    raise item
                return item
        if self._reader_thread is not None or self._result_queue is None:
            return None
        try:
            return self._result_queue.get_nowait()
        except queue.Empty:
            return None

    @Slot()
    def _poll_result(self) -> None:
        """先消费回执再检查进程退出，保留正常退出前的启动错误。"""
        if self.state not in ("starting", "ready") or self._result_queue is None:
            return
        while True:
            try:
                response = self._next_response()
            except (OSError, EOFError, ValueError) as exc:
                self.fail(f"读取推理结果失败: {exc}")
                return
            if response is None:
                break
            if response.status == "fatal":
                self.fail(response.error)
                return
            if response.diagnostic_status is not None:
                self.diagnostic_status_changed.emit(response.diagnostic_status)
            if response.status == 'diagnostic':
                continue
            if response.status == "ready":
                self._set_state("ready")
                continue
            command = self._pending.pop(response.request_id, None)
            if command is None:
                continue
            if command.name in _MODEL_COMMANDS:
                self.model_loading_changed.emit(self.is_loading_model)
            if command.name == "detect":
                if response.generation == self._generation:
                    if response.status == "ok":
                        self.layout_status_changed.emit(response.layout_status)
                        if response.screenshot_jpeg is not None or self._config_store.current.show_current_screenshot:
                            self.screenshot_ready.emit(
                                response.screenshot_jpeg or b'', response.screenshot_regions or {},
                            )
                        if response.performance is not None:
                            self.performance_ready.emit(response.performance)
                        self.result_ready.emit(response.remain_cards or {}, response.zone_cards or {}, response.yolo_ms)
                    else:
                        self.error.emit(response.error)
                self.finished.emit()
            else:
                self.command_completed.emit(
                    command.request_id, command.name, response.status == "ok", response.error,
                )
            if self.state not in ("starting", "ready"):
                return
        if self._process is not None and not self._process.is_alive():
            self.fail(f"推理进程意外退出 (code={self._process.exitcode})，请点击“重启识别”恢复。")
