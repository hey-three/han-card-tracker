# -*- coding: utf-8 -*-
"""UI 状态同步与窗口控制子包。"""

from ui.controllers.capture_hide import AppWindowCaptureHider
from ui.controllers.layout_status import compact_layout_status
from ui.controllers.settings_sync import SettingsController

__all__ = [
    "AppWindowCaptureHider",
    "SettingsController",
    "compact_layout_status",
]
