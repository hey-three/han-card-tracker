"""推理子进程入口；重型依赖在子进程的异常边界内加载。"""

from __future__ import annotations

from collections.abc import Mapping
from multiprocessing.queues import Queue
import queue
import traceback

from core.inference_protocol import Command, Response
from core.diagnostics import DiagnosticRecorder


def _copy_zone_cards(zones: Mapping[str, list[list[str]]]) -> dict[str, list[list[str]]]:
    """轻量复制三家出牌记录结构，避免逐帧通用 ``deepcopy`` 的哈希表与分发开销。

    Args:
        zones: 各区域已确认出牌历史字典。

    Returns:
        完全独立的嵌套列表副本。
    """
    return {zone: [list(play) for play in plays] for zone, plays in zones.items()}


def run_controller_loop(
    cmd_queue: Queue[Command | None], result_queue: Queue[Response],
    layout_name: str, snapshot: Mapping[str, object],
) -> None:
    """执行命令并为每条命令回传独立结果，禁止操作 Qt 对象。

    Args:
        cmd_queue: 输入命令队列；None 表示正常退出。
        result_queue: 输出结果队列。
        layout_name: 初始布局名。
        snapshot: 主进程确认过的配置快照。
    """
    recorder: DiagnosticRecorder | None = None
    controller = None

    def notify(status: dict[str, object]) -> None:
        """后台以非阻塞方式向队列发送纯数据，不触碰 Qt 也不阻塞退出。

        Args:
            status: 诊断状态副本。
        """
        try:
            result_queue.put_nowait(Response('diagnostic', diagnostic_status=status))
        except (OSError, ValueError, queue.Full):
            pass

    try:
        from config import settings
        from core.game_controller import GameController

        store = settings.create_runtime_store(snapshot)
        recorder = DiagnosticRecorder(settings.BASE_DIR, notify)
        controller = GameController(layout_name, config_store=store)
        controller.attach_diagnostics(recorder)
        controller.start_frame_buffer()
    except Exception:
        if recorder is not None:
            recorder.daily.write('startup_failed', error=traceback.format_exc())
            recorder.close()
        result_queue.put(Response("fatal", error=traceback.format_exc()))
        return

    result_queue.put(Response("ready", diagnostic_status=recorder.status()))
    try:
        while True:
            try:
                command = cmd_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            except (OSError, EOFError):
                return
            if command is None:
                return
            try:
                if command.name == "detect":
                    controller.request_context = (command.request_id, command.generation)
                    remain, zones, elapsed = controller.detect()
                    performance = getattr(controller, "last_performance", None)
                    regions = controller.last_screenshot_regions
                    # multiprocessing.Queue 延迟序列化；轻量拷贝以免下一命令修改同一容器。
                    response = Response(
                        "ok", command.request_id, command.generation,
                        dict(remain), _copy_zone_cards(zones), elapsed,
                        layout_status=controller.layout_status,
                        screenshot_jpeg=controller.last_screenshot_jpeg,
                        screenshot_regions=dict(regions) if isinstance(regions, Mapping) else None,
                        performance=dict(performance) if isinstance(performance, dict) else None,
                        diagnostic_status=recorder.status(),
                    )
                else:
                    controller.execute_command(command.name, command.payload)
                    response = Response(
                        "ok", command.request_id, command.generation,
                        diagnostic_status=recorder.status(),
                    )
            except Exception:
                response = Response(
                    "error", command.request_id, command.generation,
                    error=traceback.format_exc(),
                    diagnostic_status=recorder.status(),
                )
            if response.status == 'error':
                recorder.daily.write('command_failed', name=command.name, request_id=command.request_id,
                                     generation=command.generation, error=response.error)
            elif command.name != 'detect':
                recorder.daily.write('command_applied', name=command.name, request_id=command.request_id,
                                     generation=command.generation)
            # 诊断状态已随单条回执捎带回传，无需再额外发第二条 IPC 消息。
            result_queue.put(response)

    finally:
        if controller is not None and hasattr(controller, 'stop_frame_buffer'):
            controller.stop_frame_buffer()
        recorder.close()
