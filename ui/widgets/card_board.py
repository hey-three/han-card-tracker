# -*- coding: utf-8 -*-
"""主窗口余牌统计与出牌历史复合面板模块。

封装剩余牌两行网格、上/本/下三家出牌记录、增量样式刷新及上下/左右
排列重排逻辑，与主窗口原生标题栏、推理调度和设置编排解耦。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

import config.settings as settings
from utils.trans_yolo_names_to_string import trans_yolo_names_to_string

HORIZONTAL_WINDOW_WIDTH = 900
HORIZONTAL_PANEL_MIN_WIDTH = 440
PLAYED_ZONE_TITLES: dict[str, str] = {"left": "上", "self": "本", "right": "下"}


class CardBoardPanel:
    """管理主窗口中央的余牌计数区与出牌历史区。

    Attributes:
        card_order: 展示牌点顺序（按 ``TOTAL_CARDS`` 逆序）。
        grid: 两行余牌网格布局。
        content_layout: 容纳余牌区与出牌区的可转向盒布局。
        card_panel: 余牌区容器。
        card_panel_layout: 余牌区内部垂直布局。
        played_panel: 出牌历史区容器。
        second_row_layout: 出牌区内部垂直布局。
        played_cards_labels: 出牌区键到 ``QLabel`` 的映射。
        name_labels: 牌点到牌名 ``QLabel`` 的映射。
        count_labels: 牌点到余牌数 ``QLabel`` 的映射。
    """

    def __init__(self, parent: QWidget, total_cards: Mapping[str, int]) -> None:
        """构建余牌网格与三家出牌历史面板。

        Args:
            parent: 承载面板的父控件（通常为 ``CardUI.central_widget``）。
            total_cards: 整副牌各牌点初始张数映射。
        """
        self._total_cards = total_cards
        self.card_order: list[str] = list(total_cards.keys())
        self.card_order.reverse()

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(4)
        self.grid.setVerticalSpacing(4)

        self.content_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.content_layout.setContentsMargins(4, 1, 4, 0)
        self.content_layout.setSpacing(5)

        self.card_panel = QFrame(parent)
        self.card_panel.setObjectName("CardCountPanel")
        self.card_panel.setAccessibleName("剩余牌数")
        self.card_panel_layout = QVBoxLayout(self.card_panel)
        self.card_panel_layout.setContentsMargins(5, 4, 5, 4)
        self.card_panel_layout.addLayout(self.grid)
        self.content_layout.addWidget(self.card_panel)

        self.played_panel = QFrame(parent)
        self.played_panel.setObjectName("PlayedCardsPanel")
        self.played_panel.setAccessibleName("出牌记录")
        self.second_row_layout = QVBoxLayout(self.played_panel)
        self.second_row_layout.setContentsMargins(4, 4, 4, 4)
        self.second_row_layout.setSpacing(3)
        self.content_layout.addWidget(self.played_panel)

        self.played_cards_labels: dict[str, QLabel] = {}
        for zone in settings.PLAYED_ZONES:
            key = zone["key"]
            label = zone["label"]
            lbl = QLabel(f"{PLAYED_ZONE_TITLES.get(key, label[:1])}  ")
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            lbl.setObjectName("InfoLabel")
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setMinimumWidth(0)
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.played_cards_labels[key] = lbl

        self.name_labels: dict[str, QLabel] = {}
        self.count_labels: dict[str, QLabel] = {}
        for col, card in enumerate(self.card_order):
            name = QLabel(str(card))
            name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name.setObjectName("CardNameLabel")
            name.setProperty("depleted", False)
            self.grid.addWidget(name, 0, col)
            self.name_labels[card] = name

            cnt = QLabel(str(total_cards.get(card, 0)))
            cnt.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cnt.setObjectName("CardCountLabel")
            cnt.setProperty("depleted", False)
            self.grid.addWidget(cnt, 1, col)
            self.count_labels[card] = cnt

        self._last_count_values: dict[str, int] = {}
        self._last_depleted_values: dict[str, bool] = {}
        self._last_played_signature: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] | None = None

    def update_played_visibility(self, visible: bool) -> None:
        """保留出牌标签布局归属，仅切换可见性。

        Args:
            visible: 是否显示出牌历史区。
        """
        for label in self.played_cards_labels.values():
            if self.second_row_layout.indexOf(label) < 0:
                self.second_row_layout.addWidget(label)
            label.setVisible(visible)
        self.played_panel.setVisible(visible)

    def apply_arrangement(self, arrangement: str, show_played_cards: bool) -> None:
        """按上下或左右排列重排两块区域与分隔线方向。

        Args:
            arrangement: ``vertical`` 或 ``horizontal``。
            show_played_cards: 当前是否显示出牌历史区。
        """
        horizontal = arrangement == "horizontal"
        self.played_panel.setProperty("arrangement", arrangement)
        self.played_panel.style().unpolish(self.played_panel)
        self.played_panel.style().polish(self.played_panel)
        self.played_panel.update()
        self.content_layout.setDirection(
            QBoxLayout.Direction.LeftToRight if horizontal else QBoxLayout.Direction.TopToBottom,
        )
        paired = horizontal and show_played_cards
        panel_minimum = max(HORIZONTAL_PANEL_MIN_WIDTH, self.grid.minimumSize().width() + 10) if paired else 0
        self.card_panel.setMinimumWidth(panel_minimum)
        self.played_panel.setMinimumWidth(panel_minimum)
        self.content_layout.setStretch(0, 1 if horizontal else 0)
        self.content_layout.setStretch(1, 1 if horizontal else 0)
        self.card_panel_layout.setContentsMargins(5, 1 if horizontal else 4, 5, 1 if horizontal else 4)
        self.second_row_layout.setContentsMargins(4, 1 if horizontal else 4, 4, 1 if horizontal else 4)
        self.second_row_layout.setSpacing(0 if horizontal else 3)
        self.grid.setVerticalSpacing(2 if horizontal else 4)

    def update_state(
        self,
        remain_cards: Mapping[str, int],
        zone_cards: Mapping[str, Sequence[Sequence[str]]],
    ) -> None:
        """增量更新剩余牌数与各家出牌历史，仅在值变化时重刷样式。

        Args:
            remain_cards: 各牌点当前剩余张数。
            zone_cards: 各出牌区域已确认历史列表。
        """
        played_signature = tuple(
            (key, tuple(tuple(x) if isinstance(x, list) else x for x in zone_cards.get(key, [])))
            for zone in settings.PLAYED_ZONES
            for key in [zone["key"]]
        )
        if played_signature != self._last_played_signature:
            for zone in settings.PLAYED_ZONES:
                key = zone["key"]
                label = zone["label"]
                lbl = self.played_cards_labels.get(key)
                if lbl is not None:
                    history = trans_yolo_names_to_string(zone_cards.get(key, []))
                    lbl.setText(f"{PLAYED_ZONE_TITLES.get(key, label[:1])}  {history}")
                    lbl.setToolTip(f"{label}：{history.strip()}")
            self._last_played_signature = played_signature

        for card in self.card_order:
            v = remain_cards.get(card, 0)
            prev_v = self._last_count_values.get(card)
            depleted = v <= 0
            prev_depleted = self._last_depleted_values.get(card)
            name_style_dirty = prev_depleted != depleted
            count_style_dirty = name_style_dirty or (prev_v is None) or ((v == 4) != (prev_v == 4))

            if prev_v != v:
                self.count_labels[card].setText(str(v))
                self.count_labels[card].setProperty("count", str(v))
            if name_style_dirty:
                self.name_labels[card].setProperty("depleted", depleted)
                self.count_labels[card].setProperty("depleted", depleted)
            self._last_count_values[card] = v
            self._last_depleted_values[card] = depleted
            if name_style_dirty:
                self.name_labels[card].style().unpolish(self.name_labels[card])
                self.name_labels[card].style().polish(self.name_labels[card])
            if count_style_dirty:
                self.count_labels[card].style().unpolish(self.count_labels[card])
                self.count_labels[card].style().polish(self.count_labels[card])

    def reset_to_total(self) -> None:
        """将所有牌数恢复整副初始值并清空出牌历史文本。"""
        for card in self.card_order:
            v = self._total_cards.get(card, 0)
            self.count_labels[card].setText(str(v))
            self.name_labels[card].setProperty("depleted", False)
            self.count_labels[card].setProperty("depleted", False)
            self.count_labels[card].setProperty("count", str(v))
            self.name_labels[card].style().unpolish(self.name_labels[card])
            self.name_labels[card].style().polish(self.name_labels[card])
            self.count_labels[card].style().unpolish(self.count_labels[card])
            self.count_labels[card].style().polish(self.count_labels[card])
            self._last_count_values[card] = v
            self._last_depleted_values[card] = False

        self._last_played_signature = None
        for zone in settings.PLAYED_ZONES:
            label = self.played_cards_labels.get(zone["key"])
            if label is not None:
                label.setText(f"{PLAYED_ZONE_TITLES.get(zone['key'], zone['label'][:1])}  ")
                label.setToolTip("")
