"""双线程单槽覆盖采集与拼图缓冲：采集线程持续产出最新帧并覆写旧未读帧，推理线程零等待消费。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Condition, Event, Lock, Thread
from time import monotonic, perf_counter

from PIL import Image

from core.packing.frame_packing import PackingPlan
from core.packing.square_packing import make_rect_plan, make_square_plan, plan_metrics
from core.types import Box
from core.vision.screen_capture import ScreenCapture


@dataclass(frozen=True)
class CaptureSpec:
    """传递给后台采集与拼图线程的不可变阶段参数快照。

    Attributes:
        window_title: 目标截图窗口标题。
        packed_mode: True 表示手动拼图模式，False 表示整图模式。
        region_names: 当前阶段实际参与的区域键名元组。
        regions: 手动拼图归一化矩形元组；整图模式为 None。
        scales: 当前单牌尺度权重；None 时使用方形规划。
        canvas_size: 拼图目标画布像素宽高。
        guard: 拼图切口单侧保护比例。
        pace_sec: 槽位已满时下一次覆写刷新的节拍间隔（秒）。
    """

    window_title: str
    packed_mode: bool
    region_names: tuple[str, ...]
    regions: tuple[Box, ...] | None
    scales: tuple[float, ...] | None
    canvas_size: tuple[int, int]
    guard: float = 0.04
    pace_sec: float = 0.05


@dataclass(frozen=True)
class PreparedFrame:
    """采集与拼图线程产出的单帧只读结果；每次使用独立画布避免与推理线程冲突。

    Attributes:
        generation: 产出本帧时的会话代次，用于丢弃切换/重置前的过期帧。
        image: 原始截图；窗口不可用时为 None。
        capture_method: 截图方式标记（window/desktop/unavailable）。
        capture_ms: 截图耗时毫秒。
        prepare_ms: 拼图规划与裁片绘制耗时毫秒。
        plan_ms: 本次重建装箱规划耗时毫秒（复用缓存时为 0）。
        packed_canvas: 独立分配的拼图 RGB 画布；整图或异常时为 None。
        plan: 对应 packed_canvas 的 PackingPlan；整图或异常时为 None。
        plan_metrics: 装箱统计指标副本。
        region_names: 本帧实际拼入或用于手动解析的区域键名元组。
        regions: 本帧拼图实际使用的归一化矩形元组。
        packed_mode: 本帧是否按手动拼图路线准备。
        prepare_error: 拼图规划或绘制异常说明；正常为空字符串。
    """

    generation: int
    image: Image.Image | None
    capture_method: str
    capture_ms: float
    prepare_ms: float
    plan_ms: float
    packed_canvas: Image.Image | None
    plan: PackingPlan | None
    plan_metrics: dict[str, float] = field(default_factory=dict)
    region_names: tuple[str, ...] = ()
    regions: tuple[Box, ...] | None = None
    packed_mode: bool = False
    prepare_error: str = ""


def _render_independent_canvas(image: Image.Image, plan: PackingPlan) -> Image.Image:
    """按拼图规划渲染独立 RGB 画布，供跨线程安全移交而不与后续帧共享内存。

    Args:
        image: 原始窗口截图。
        plan: 当前帧对应的拼图规划。

    Returns:
        新分配的独立 RGB 画布图像。
    """
    canvas = Image.new("RGB", plan.canvas_size, (114, 114, 114))
    for tile in plan.tiles:
        crop = image.crop(tile.source)
        if crop.size != tile.render_size:
            crop = crop.resize(tile.render_size, Image.Resampling.BILINEAR)
        canvas.paste(crop, (tile.x, tile.y))
    return canvas


class AsyncFrameBuffer:
    """单槽覆盖式异步采集与拼图缓冲区。

    后台线程（``HanCapturePacker``）按最新 ``CaptureSpec`` 截图并拼图，写入容量为 1 的槽位；
    若槽位中尚有未被 YOLO 推理线程取走的旧帧，直接丢弃旧帧并覆盖为最新帧，绝不积压。
    推理线程长时间无取帧需求（如用户点击暂停）时，后台线程自动休眠，不空耗 CPU。

    Attributes:
        dropped_frames: 因槽位已有未读旧帧而被新帧覆盖丢弃的帧计数。
    """

    def __init__(
        self,
        initial_spec: CaptureSpec,
        *,
        capture_factory: Callable[[str], ScreenCapture] = ScreenCapture,
        idle_timeout_sec: float = 1.5,
    ) -> None:
        """初始化未启动的单槽缓冲区。

        Args:
            initial_spec: 初始采集与拼图参数快照。
            capture_factory: 构造截图器的工厂函数，便于测试注入替身。
            idle_timeout_sec: 超过该秒数无推理消费时自动进入休眠。

        Raises:
            ValueError: idle_timeout_sec 非正数。
        """
        if idle_timeout_sec <= 0:
            raise ValueError("idle_timeout_sec 必须为正数")
        self._spec: CaptureSpec = initial_spec
        self._capture_factory = capture_factory
        self._idle_timeout_sec = float(idle_timeout_sec)
        self._lock = Lock()
        self._ready = Condition(self._lock)
        self._slot: PreparedFrame | None = None
        self._generation = 0
        self._active = False
        self._last_demand = 0.0
        self._stop = Event()
        self._thread: Thread | None = None
        self.dropped_frames = 0

    def start(self) -> None:
        """启动后台采集与拼图线程；已启动时忽略重复调用。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = Thread(target=self._run, name="HanCapturePacker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """通知后台线程退出并等待其有界收尾，释放槽位引用。

        Args:
            timeout: 最多等待线程退出的秒数。
        """
        self._stop.set()
        with self._lock:
            self._active = False
            self._slot = None
            self._ready.notify_all()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, timeout))
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None

    @property
    def is_running(self) -> bool:
        """返回后台采集线程当前是否存活。"""
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def update_spec(self, spec: CaptureSpec, *, invalidate_slot: bool = False) -> None:
        """更新采集与拼图配置；切布局、重置或暂停恢复时作废旧槽位并递增代次。

        Args:
            spec: 新的不可变阶段配置快照。
            invalidate_slot: 为 True 时清空槽位并递增代次，阻止旧配置帧被消费。
        """
        with self._lock:
            self._spec = spec
            if invalidate_slot:
                self._generation += 1
                self._slot = None
            self._ready.notify_all()

    def invalidate(self) -> None:
        """仅作废当前槽位并递增代次，用于重置或暂停打断。"""
        with self._lock:
            self._generation += 1
            self._slot = None
            self._ready.notify_all()

    def take_latest(self, timeout: float = 2.0) -> PreparedFrame | None:
        """取出槽位中最新一帧并立刻唤醒后台线程准备下一帧。

        Args:
            timeout: 槽位为空时最多等待新帧到达的秒数。

        Returns:
            属于当前代次的最新就绪帧；超时或已停止时返回 None。
        """
        deadline = monotonic() + max(0.0, timeout)
        with self._lock:
            if self._stop.is_set():
                return None
            self._active = True
            self._last_demand = monotonic()
            self._ready.notify_all()
            while not self._stop.is_set():
                if self._slot is not None and self._slot.generation == self._generation:
                    frame = self._slot
                    self._slot = None
                    # 槽位刚被消费，立刻唤醒后台线程开始截取并拼装下一帧。
                    self._ready.notify_all()
                    return frame
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return None
                self._ready.wait(timeout=remaining)
        return None

    def _run(self) -> None:
        """后台采集与拼图主循环：仅在活跃期运行，新帧直接覆盖未读旧帧。"""
        capture_title: str | None = None
        capture: ScreenCapture | None = None
        plan_key: tuple[object, ...] | None = None
        plan: PackingPlan | None = None
        metrics: dict[str, float] = {}

        while not self._stop.is_set():
            with self._lock:
                while not self._stop.is_set():
                    if self._active and monotonic() - self._last_demand > self._idle_timeout_sec:
                        self._active = False
                        self._slot = None
                    if self._active:
                        break
                    self._ready.wait(timeout=0.2)
                if self._stop.is_set():
                    break
                spec = self._spec
                generation = self._generation

            if capture is None or capture_title != spec.window_title:
                capture = self._capture_factory(spec.window_title)
                capture_title = spec.window_title

            started = perf_counter()
            try:
                image = capture.capture_window()
                capture_method = getattr(capture, "last_capture_method", "")
            except Exception:
                image = None
                capture_method = "unavailable"
            captured = perf_counter()
            capture_ms = (captured - started) * 1000

            packed_canvas: Image.Image | None = None
            frame_plan: PackingPlan | None = None
            frame_metrics: dict[str, float] = {}
            plan_ms = 0.0
            prepare_error = ""
            if spec.packed_mode and image is not None and spec.regions is not None:
                try:
                    key = (image.size, spec.regions, spec.guard, spec.scales, spec.canvas_size)
                    if plan_key != key or plan is None:
                        plan_started = perf_counter()
                        plan = (
                            make_square_plan(image.size, spec.regions, spec.guard)
                            if spec.scales is None
                            else make_rect_plan(image.size, spec.regions, spec.scales, spec.canvas_size, spec.guard)
                        )
                        plan_key = key
                        metrics = plan_metrics(plan)
                        plan_ms = (perf_counter() - plan_started) * 1000
                    frame_plan = plan
                    frame_metrics = dict(metrics)
                    packed_canvas = _render_independent_canvas(image, plan)
                except (ValueError, RuntimeError) as exc:
                    prepare_error = f"拼图异常：{exc}"
                    frame_plan = None
                    packed_canvas = None
            prepare_ms = (perf_counter() - captured) * 1000

            prepared = PreparedFrame(
                generation=generation,
                image=image,
                capture_method=capture_method,
                capture_ms=capture_ms,
                prepare_ms=prepare_ms,
                plan_ms=plan_ms,
                packed_canvas=packed_canvas,
                plan=frame_plan,
                plan_metrics=frame_metrics,
                region_names=spec.region_names,
                regions=spec.regions,
                packed_mode=spec.packed_mode,
                prepare_error=prepare_error,
            )

            with self._lock:
                if self._stop.is_set():
                    break
                if generation == self._generation:
                    if self._slot is not None:
                        self.dropped_frames += 1
                    self._slot = prepared
                    self._ready.notify_all()
                # 若槽位尚未被消费，则短暂节拍等待；一旦消费或代次变更会立即唤醒。
                if self._slot is not None and not self._stop.is_set():
                    self._ready.wait(timeout=max(0.01, spec.pace_sec))
