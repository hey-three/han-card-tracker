# -*- coding: utf-8 -*-
"""现代化桌面控制中心的明暗双主题配色令牌与样式表生成器。

基于纯 PySide6 调色板亮度自动适配 Windows 10/11 明暗双主题与高 DPI 缩放。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QWidget


@dataclass(frozen=True)
class ThemeTokens:
    """配置大厅明暗双主题的语义化配色令牌。"""

    is_dark: bool
    page_bg: str
    sidebar_bg: str
    card_bg: str
    card_hover_bg: str
    subtle_bg: str
    footer_bg: str
    border: str
    border_strong: str
    divider: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft_bg: str
    accent_soft_border: str
    accent_soft_text: str
    success_dot: str
    success_bg: str
    success_text: str
    warning_dot: str
    warning_bg: str
    warning_text: str
    danger_dot: str
    danger_bg: str
    danger_text: str
    purple_bg: str
    purple_text: str
    banner_bg: str
    banner_border: str


LIGHT_TOKENS = ThemeTokens(
    is_dark=False,
    page_bg="#F3F5F9",
    sidebar_bg="#EAEFF7",
    card_bg="#FFFFFF",
    card_hover_bg="#F8FAFC",
    subtle_bg="#EEF2F7",
    footer_bg="#FFFFFF",
    border="#E2E8F0",
    border_strong="#CBD5E1",
    divider="#EEF2F6",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_pressed="#1E40AF",
    accent_soft_bg="#EFF6FF",
    accent_soft_border="#93C5FD",
    accent_soft_text="#1D4ED8",
    success_dot="#16A34A",
    success_bg="#DCFCE7",
    success_text="#15803D",
    warning_dot="#D97706",
    warning_bg="#FEF3C7",
    warning_text="#B45309",
    danger_dot="#DC2626",
    danger_bg="#FEE2E2",
    danger_text="#B91C1C",
    purple_bg="#F3E8FF",
    purple_text="#7E22CE",
    banner_bg="#EFF6FF",
    banner_border="#BFDBFE",
)

DARK_TOKENS = ThemeTokens(
    is_dark=True,
    page_bg="#12161F",
    sidebar_bg="#171C28",
    card_bg="#1C2230",
    card_hover_bg="#232B3D",
    subtle_bg="#151A25",
    footer_bg="#171C28",
    border="#2A3245",
    border_strong="#3B4660",
    divider="#252D3E",
    text_primary="#F1F5F9",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    accent="#3B82F6",
    accent_hover="#60A5FA",
    accent_pressed="#2563EB",
    accent_soft_bg="#1B2B4B",
    accent_soft_border="#3B82F6",
    accent_soft_text="#93C5FD",
    success_dot="#22C55E",
    success_bg="#132F20",
    success_text="#86EFAC",
    warning_dot="#F59E0B",
    warning_bg="#332510",
    warning_text="#FCD34D",
    danger_dot="#EF4444",
    danger_bg="#35181C",
    danger_text="#FCA5A5",
    purple_bg="#2B1F42",
    purple_text="#D8B4FE",
    banner_bg="#17243D",
    banner_border="#284270",
)


def resolve_theme_tokens(widget: QWidget | None = None) -> ThemeTokens:
    """根据当前系统/Qt 调色板亮度自动选择浅色或深色主题令牌。

    Args:
        widget: 可选参考控件；缺省使用当前应用调色板。

    Returns:
        对应明暗模式的 ``ThemeTokens``。
    """
    palette = widget.palette() if widget is not None else QApplication.palette()
    window_color = palette.color(QPalette.ColorRole.Window)
    return DARK_TOKENS if window_color.lightness() < 128 else LIGHT_TOKENS


def build_launcher_stylesheet(tokens: ThemeTokens) -> str:
    """根据语义主题令牌生成配置大厅局部作用域 QSS 样式表。

    Args:
        tokens: 当前明暗主题配色令牌。

    Returns:
        仅作用于 ``#LauncherWindow`` 子树的样式字符串，不污染主悬浮条样式。
    """
    t = tokens
    return f"""
    QWidget#LauncherWindow {{
        background-color: {t.page_bg};
        color: {t.text_primary};
    }}
    QFrame#LauncherSidebar {{
        background-color: {t.sidebar_bg};
        border-right: 1px solid {t.border};
    }}
    QFrame#LauncherHeader {{
        background-color: transparent;
        border-bottom: 1px solid {t.border};
    }}
    QFrame#LauncherFooter {{
        background-color: {t.footer_bg};
        border-top: 1px solid {t.border};
    }}
    QScrollArea#LauncherScroll {{
        background-color: transparent;
        border: none;
    }}
    QWidget#LauncherScrollContent {{
        background-color: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 4px 2px 4px 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {t.border_strong};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {t.text_muted};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QLabel#LauncherBrandTitle {{
        font-size: 16px;
        font-weight: 700;
        color: {t.text_primary};
    }}
    QLabel#LauncherVersionPill {{
        font-size: 11px;
        font-weight: 600;
        color: {t.accent_soft_text};
        background-color: {t.accent_soft_bg};
        border: 1px solid {t.accent_soft_border};
        border-radius: 9px;
        padding: 1px 7px;
    }}
    QLabel#LauncherPageTitle {{
        font-size: 20px;
        font-weight: 700;
        color: {t.text_primary};
    }}
    QLabel#LauncherPageSubtitle {{
        font-size: 12px;
        color: {t.text_muted};
    }}
    QLabel#CardSectionTitle {{
        font-size: 13px;
        font-weight: 700;
        color: {t.text_secondary};
    }}
    QFrame#FluentCard {{
        background-color: {t.card_bg};
        border: 1px solid {t.border};
        border-radius: 12px;
    }}
    QFrame#OnboardingBanner {{
        background-color: {t.banner_bg};
        border: 1px solid {t.banner_border};
        border-radius: 12px;
    }}
    QFrame#CardDivider {{
        background-color: {t.divider};
        max-height: 1px;
        min-height: 1px;
        border: none;
    }}
    QLabel#SettingRowTitle {{
        font-size: 14px;
        font-weight: 500;
        color: {t.text_primary};
    }}
    QLabel#FooterSkipLabel {{
        font-size: 14px;
        font-weight: 500;
        color: {t.text_primary};
    }}
    QLabel#SettingRowDesc {{
        font-size: 12px;
        color: {t.text_muted};
    }}
    QLabel#SettingHelpBadge {{
        color: {t.text_muted};
        background-color: {t.subtle_bg};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#SettingHelpBadge:hover {{
        color: {t.accent};
        background-color: {t.accent_soft_bg};
        border-color: {t.accent};
    }}
    QPushButton#SidebarNavButton {{
        text-align: left;
        padding: 9px 12px 9px 14px;
        border: none;
        border-radius: 8px;
        background-color: transparent;
        color: {t.text_secondary};
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#SidebarNavButton:hover {{
        background-color: {t.card_hover_bg};
        color: {t.text_primary};
    }}
    QPushButton#SidebarNavButton:checked {{
        background-color: {t.card_bg};
        color: {t.accent};
        font-weight: 700;
        border: 1px solid {t.border};
    }}
    QFrame#SegmentedTrack {{
        background-color: {t.subtle_bg};
        border: 1px solid {t.border};
        border-radius: 8px;
    }}
    QPushButton#SegmentButton {{
        border: none;
        border-radius: 6px;
        padding: 5px 12px;
        font-size: 13px;
        font-weight: 500;
        color: {t.text_secondary};
        background-color: transparent;
    }}
    QPushButton#SegmentButton:hover {{
        color: {t.text_primary};
    }}
    QPushButton#SegmentButton:checked {{
        background-color: {t.card_bg};
        color: {t.accent};
        font-weight: 600;
        border: 1px solid {t.border};
    }}
    QPushButton#PrimaryButton {{
        background-color: {t.accent};
        color: #FFFFFF;
        border: none;
        border-radius: 9px;
        padding: 9px 22px;
        font-size: 14px;
        font-weight: 600;
    }}
    QPushButton#PrimaryButton:hover {{
        background-color: {t.accent_hover};
    }}
    QPushButton#PrimaryButton:pressed {{
        background-color: {t.accent_pressed};
    }}
    QPushButton#PrimaryButton:disabled {{
        background-color: {t.border_strong};
        color: {t.text_muted};
    }}
    QPushButton#SecondaryButton {{
        background-color: {t.card_bg};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 6px 14px;
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#SecondaryButton:hover {{
        background-color: {t.card_hover_bg};
        border-color: {t.accent};
        color: {t.accent};
    }}
    QPushButton#GhostButton {{
        background-color: transparent;
        color: {t.accent};
        border: 1px solid {t.accent_soft_border};
        border-radius: 7px;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton#GhostButton:hover {{
        background-color: {t.accent_soft_bg};
    }}
    QFrame#LayoutPresetCard {{
        background-color: {t.card_bg};
        border: 1px solid {t.border};
        border-radius: 10px;
    }}
    QFrame#LayoutPresetCard:hover {{
        background-color: {t.card_hover_bg};
        border-color: {t.border_strong};
    }}
    QFrame#LayoutPresetCard[selected="true"] {{
        background-color: {t.accent_soft_bg};
        border: 1.5px solid {t.accent};
    }}
    QToolButton#CardIconAction {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 4px;
    }}
    QToolButton#CardIconAction:hover {{
        background-color: {t.subtle_bg};
        border-color: {t.border};
    }}
    QComboBox#FluentCombo {{
        background-color: {t.card_bg};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 4px 24px 4px 10px;
        min-height: 24px;
        min-width: 64px;
        font-size: 13px;
    }}
    QComboBox#FluentCombo:hover {{
        border-color: {t.accent};
    }}
    QComboBox#FluentCombo::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox#FluentCombo::down-arrow {{
        image: none;
        width: 0px;
        height: 0px;
    }}
    QFrame#FluentStepper {{
        background-color: {t.card_bg};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
    }}
    QFrame#FluentStepper:hover {{
        border-color: {t.accent};
    }}
    QDoubleSpinBox#FluentStepperSpin {{
        background-color: transparent;
        color: {t.text_primary};
        border: none;
        padding: 3px 4px;
        font-size: 13px;
    }}
    QToolButton#FluentStepperBtn {{
        background-color: {t.subtle_bg};
        color: {t.text_primary};
        border: none;
        border-radius: 5px;
        font-size: 15px;
        font-weight: 700;
    }}
    QToolButton#FluentStepperBtn:hover {{
        background-color: {t.accent_soft_bg};
        color: {t.accent};
    }}
    QToolButton#FluentStepperBtn:pressed {{
        background-color: {t.accent};
        color: #FFFFFF;
    }}
    QFrame#SidebarStatusCard {{
        background-color: {t.card_bg};
        border: 1px solid {t.border};
        border-radius: 10px;
    }}
    QFrame#EditorHeader {{
        background-color: {t.card_bg};
        border-bottom: 1px solid {t.border};
    }}
    QLineEdit#FluentLineEdit {{
        background-color: {t.card_bg};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 5px 10px;
        min-height: 22px;
        font-size: 13px;
    }}
    QLineEdit#FluentLineEdit:hover {{
        border-color: {t.accent};
    }}
    QLineEdit#FluentLineEdit:focus {{
        border: 1.5px solid {t.accent};
    }}
    QScrollArea#CanvasScroll {{
        background-color: {t.subtle_bg};
        border: 1px solid {t.border};
        border-radius: 10px;
    }}
    QPushButton#RegionItemButton {{
        text-align: left;
        padding: 8px 10px;
        border: 1px solid {t.border};
        border-radius: 8px;
        background-color: {t.subtle_bg};
        color: {t.text_primary};
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#RegionItemButton:hover {{
        background-color: {t.card_hover_bg};
        border-color: {t.border_strong};
    }}
    QPushButton#RegionItemButton:checked {{
        background-color: {t.accent_soft_bg};
        border: 1.5px solid {t.accent};
        color: {t.accent_soft_text};
        font-weight: 600;
    }}
    QPushButton#DangerGhostButton {{
        background-color: transparent;
        color: {t.danger_text};
        border: 1px solid {t.border_strong};
        border-radius: 7px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton#DangerGhostButton:hover {{
        background-color: {t.danger_bg};
        border-color: {t.danger_dot};
    }}
    QPushButton#DangerGhostButton:disabled {{
        color: {t.text_muted};
        border-color: {t.border};
    }}
    """
