"""后台完整诊断子包：有界快照队列、只读牌局状态解释与限量磁盘存储。"""

from core.diagnostics.recorder import (
    DiagnosticFrame,
    DiagnosticLimits,
    DiagnosticRecorder,
    boxes_json,
)

__all__ = [
    "DiagnosticFrame",
    "DiagnosticLimits",
    "DiagnosticRecorder",
    "boxes_json",
]
