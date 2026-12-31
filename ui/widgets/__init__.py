# -*- coding: utf-8 -*-
"""可复用纯 UI 控件子包。"""

from ui.widgets.card_board import (
    HORIZONTAL_PANEL_MIN_WIDTH,
    HORIZONTAL_WINDOW_WIDTH,
    PLAYED_ZONE_TITLES,
    CardBoardPanel,
)
from ui.widgets.fluent_controls import (
    BrandMarkWidget,
    FluentComboBox,
    FluentDoubleStepper,
    LayoutPresetCard,
    SegmentedControl,
    SettingsCard,
    SidebarNavButton,
    StatusBadge,
)
from ui.widgets.rect_canvas import REGION_NAME_CN, RectCanvas
from ui.widgets.responsive_image import ResponsiveImageLabel
from ui.widgets.switch_control import SwitchControl
from ui.widgets.title_bar import (
    ElidingCaption,
    MainTitleBar,
    clip_native_title_overlay,
    native_caption_button_width,
)

__all__ = [
    "BrandMarkWidget",
    "CardBoardPanel",
    "ElidingCaption",
    "FluentComboBox",
    "FluentDoubleStepper",
    "HORIZONTAL_PANEL_MIN_WIDTH",
    "HORIZONTAL_WINDOW_WIDTH",
    "LayoutPresetCard",
    "MainTitleBar",
    "PLAYED_ZONE_TITLES",
    "REGION_NAME_CN",
    "RectCanvas",
    "ResponsiveImageLabel",
    "SegmentedControl",
    "SettingsCard",
    "SidebarNavButton",
    "StatusBadge",
    "SwitchControl",
    "clip_native_title_overlay",
    "native_caption_button_width",
]
