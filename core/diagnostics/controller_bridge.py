# -*- coding: utf-8 -*-
"""控制器与诊断录制器之间的只读桥接辅助模块。

将诊断上下文冻结、开局局号同步、状态快照捕获与错误留证逻辑从
``core/game_controller.py`` 中抽离，使控制器主干聚焦视觉识别与记牌编排。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from pathlib import Path
import time
from typing import cast

from config.app_config import AppConfig
import config.settings as settings
from core.diagnostics import DiagnosticFrame, DiagnosticRecorder, boxes_json
from core.diagnostics.state import decision_reasons, tracker_snapshot
from core.games.base_tracker import BaseCardTracker


def build_diagnostic_context(
    *,
    request_context: tuple[int, int],
    game_name: str,
    layout_name: str,
    layout_config: Mapping[str, object],
    yolo_inferencer: object,
    config: AppConfig,
) -> dict[str, object]:
    """冻结当前选中布局、模型与运行参数供单帧诊断记录使用。

    Args:
        request_context: ``(request_id, generation)`` 请求上下文。
        game_name: 游戏标识名称。
        layout_name: 当前布局名称。
        layout_config: 当前布局配置字典。
        yolo_inferencer: 当前推理器实例。
        config: 当前不可变运行时配置快照。

    Returns:
        可 JSON 序列化的单帧上下文字典。
    """
    model = getattr(yolo_inferencer, "model", None)
    artifact = getattr(model, "model", None)
    if not isinstance(artifact, (str, Path)):
        artifact = getattr(model, "ckpt_path", None)
    model_input = getattr(yolo_inferencer, "input_description", None)
    return {
        "request_id": request_context[0],
        "generation": request_context[1],
        "game": game_name,
        "layout_name": layout_name,
        "layout": deepcopy(dict(layout_config)),
        "weight_path": config.yolo_model_path,
        "model": config.yolo_model_name,
        "artifact_path": str(artifact) if isinstance(artifact, (str, Path)) else None,
        "model_input": model_input if isinstance(model_input, dict) else None,
        "device": config.device_choice,
        "frame_length": config.frame_length,
        "reset_time": config.reset_time,
        "confidence": config.yolo_confidence_threshold,
        "iou": config.yolo_iou_threshold,
        "packed_inference": config.packed_inference,
        "class_mapping": dict(settings.YOLO_TO_CARD_MAPPING),
    }


def sync_diagnostic_round(
    recorder: DiagnosticRecorder | None,
    current_round: int,
    before_state: int,
    after_state: int,
    *,
    rolled_over: bool = False,
) -> int:
    """在活跃诊断会话期间追踪开局边界并通知录制器切换局目录。

    Args:
        recorder: 可选的诊断录制器。
        current_round: 当前局号。
        before_state: 本帧更新前的 Tracker 状态。
        after_state: 本帧更新后的 Tracker 状态。
        rolled_over: 为 True 时表示本帧发生了直接进入新一局的热切换重开。

    Returns:
        更新后的局号。
    """
    if recorder is None or recorder.status().get("state") not in ("starting", "recording", "backpressure"):
        return current_round
    if after_state != settings.WAIT_BEGIN and (
        rolled_over or before_state == settings.WAIT_BEGIN or current_round == 0
    ):
        next_round = current_round + 1
        recorder.note_round(next_round, rolled_over or before_state == settings.WAIT_BEGIN)
        return next_round
    return current_round


def capture_light_state(tracker: BaseCardTracker) -> tuple[int, dict[str, int], dict[str, int]]:
    """捕获用于判定状态是否发生变化的轻量只读摘要。

    Args:
        tracker: 当前牌局跟踪器。

    Returns:
        ``(state, remain_cards副本, 各区历史手数)`` 三元组。
    """
    return (
        tracker.state,
        dict(tracker.remain_cards),
        {key: len(value) for key, value in tracker.show_cards.items()},
    )


def prepare_diagnostic_trace(
    recorder: DiagnosticRecorder | None,
    context_builder,
    tracker: BaseCardTracker,
) -> tuple[DiagnosticFrame | None, float]:
    """尝试为当前帧开启诊断追踪并冻结前置状态快照。

    Args:
        recorder: 可选的诊断录制器。
        context_builder: 返回可序列化上下文字典的无参可调用对象。
        tracker: 当前牌局跟踪器。

    Returns:
        ``(trace, preparation_ms)`` 二元组；未开启诊断时 ``trace`` 为 ``None``。
    """
    trace = recorder.begin_frame({}) if recorder is not None else None
    started = time.perf_counter()
    if trace is not None:
        try:
            trace.payload["context"] = context_builder()
            trace.payload["before"] = tracker_snapshot(tracker)
        except Exception as exc:
            trace.owner.pause("state_snapshot_failed: " + str(exc), cast(int, trace.payload["frame_id"]))
            trace.cancel()
    return trace, (time.perf_counter() - started) * 1000


def record_diagnostic_payload(
    trace: DiagnosticFrame | None,
    *,
    region_boxes: Mapping[str, object],
    selected_regions: Sequence[str],
    source_size: tuple[int, int] | None,
    frame_data: Mapping[str, Sequence[str]],
    known_regions: set[str] | None,
    valid_frame: bool,
    raw_result: object | None,
    route: str,
    layout_status: str,
) -> None:
    """将单帧解析结果与路由信息冻结写入诊断载荷，异常时只暂停诊断不中断识别。

    Args:
        trace: 当前帧诊断对象；未开启或已取消时为空操作。
        region_boxes: 各区域检测框字典。
        selected_regions: 本帧实际参与识别的区域键列表。
        source_size: 原图 ``(宽, 高)`` 像素尺寸，未知时为 ``None``。
        frame_data: 映射后的业务牌点字典。
        known_regions: 本帧明确已知的区域集合。
        valid_frame: 本帧截图与模型结果是否有效。
        raw_result: 最终用于业务判定的结果对象。
        route: 当前识别路线说明。
        layout_status: 当前布局状态文案。
    """
    if trace is None or trace.cancelled:
        return
    try:
        trace.payload.update(
            region_boxes=deepcopy(region_boxes),
            selected_regions=list(selected_regions),
            source_size=list(source_size) if source_size is not None else None,
            frame_data=deepcopy(frame_data),
            known_regions=sorted(known_regions or []),
            valid_frame=valid_frame,
            final_boxes=boxes_json(raw_result),
            route=route,
            layout_status=layout_status,
        )
    except Exception as exc:
        trace.owner.pause("result_snapshot_failed: " + str(exc), cast(int, trace.payload["frame_id"]))
        trace.cancel()


def finalize_diagnostic_trace(
    trace: DiagnosticFrame | None,
    tracker: BaseCardTracker,
    round_id: int,
    performance: dict[str, float],
    preparation_ms: float,
    frame_length: int,
) -> None:
    """冻结后置状态、决策解释并提交单帧诊断记录。

    Args:
        trace: 当前帧诊断对象。
        tracker: 当前牌局跟踪器。
        round_id: 当前局号。
        performance: 本帧性能计时字典（会原地写入 ``diagnostic_snapshot_ms``）。
        preparation_ms: 前置快照准备耗时毫秒。
        frame_length: 当前确认帧数配置。
    """
    if trace is None or trace.cancelled:
        return
    started = time.perf_counter()
    try:
        after = tracker_snapshot(tracker)
        before = cast(dict[str, object], trace.payload["before"])
        reasons = decision_reasons(
            before,
            after,
            cast(dict[str, list[str]], trace.payload["frame_data"]),
            cast(list[str], trace.payload["known_regions"]),
            bool(trace.payload["valid_frame"]),
            frame_length,
        )
        trace.finish({
            "after": after,
            "round_id": round_id,
            "reasons": reasons,
            "performance": dict(performance),
            "error": "",
        })
    except Exception as exc:
        trace.owner.pause("state_snapshot_failed: " + str(exc), cast(int, trace.payload["frame_id"]))
        trace.cancel()
    performance["diagnostic_snapshot_ms"] = preparation_ms + trace.capture_ms + (time.perf_counter() - started) * 1000


def fail_diagnostic_trace(
    trace: DiagnosticFrame | None,
    tracker: BaseCardTracker,
    round_id: int,
    error_text: str,
) -> None:
    """在检测异常时保存故障现场快照，确保异常帧也能留证。

    Args:
        trace: 当前帧诊断对象。
        tracker: 当前牌局跟踪器。
        round_id: 当前局号。
        error_text: 格式化后的异常堆栈文本。
    """
    if trace is None:
        return
    try:
        trace.finish({
            "error": error_text,
            "after": tracker_snapshot(tracker),
            "round_id": round_id,
        })
    except Exception as exc:
        trace.owner.pause("state_snapshot_failed: " + str(exc), cast(int, trace.payload["frame_id"]))
        trace.cancel()
