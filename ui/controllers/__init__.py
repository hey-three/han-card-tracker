# -*- coding: utf-8 -*-
"""UI 状态同步与对话框生命周期控制子包。"""

from ui.controllers.capture_hide import AppWindowCaptureHider
from ui.controllers.dialog_coordinator import DialogCoordinator, is_widget_alive
from ui.controllers.layout_status import compact_layout_status
from ui.controllers.settings_sync import SettingsController

__all__ = [
    "AppWindowCaptureHider",
    "DialogCoordinator",
    "SettingsController",
    "compact_layout_status",
    "is_widget_alive",
]
