"""生成只供UI绘制的预览区域元数据，不改变模型输入像素。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from io import BytesIO
import time
from typing import TYPE_CHECKING, cast

from core.layout.auto_layout import AutoLayoutAnalyzer, CardBox, LayoutObservation
from core.packing.frame_packing import PackingPlan
from core.packing.square_packing import _source_rects
from core.types import Box, Rect

if TYPE_CHECKING:
    from PIL import Image


PACKED_PREVIEW_PREFIX = 'packed:'
SEARCH_PREVIEW_PREFIX = 'search:'


def preview_regions(
    layout: Mapping[str, Sequence[float]], *, plan: PackingPlan | None = None,
    observed: Mapping[str, Sequence[CardBox]] | None = None,
    search: Mapping[str, Box] | None = None,
    fixed: Mapping[str, Box] | None = None,
) -> dict[str, Box]:
    """返回本次实际输入坐标中的区域，区分整图边框和拼图文字标签。

    Args:
        layout: 已验证的手动布局；拼图传本阶段选区，原图传全部五区，自动模式为空。
        plan: 最后一次模型调用实际使用的拼图规划；整图或同帧回退必须为None。
        observed: 自动模式本帧已确认归属的牌组；空或未知区域不猜测边界。
        search: 自动校准前的宽泛搜索带，仅用于预览，非空时优先显示。
        fixed: 实际用于业务判断的区域，覆盖同名观测包围框，空区也持续显示。
    Returns:
        归一化矩形。普通键表示原图整体牌区，packed:序号:区域键表示只标名称的裁片。
        相同人工框具有多个归属时以加号组合区域键，避免任意选一个错误名称。
    Raises:
        TypeError: 拼图使用的人工选区坐标类型错误。
        ValueError: 拼图人工选区非法或不足一个完整像素。
    """
    if plan is None:
        if search:
            result = {SEARCH_PREVIEW_PREFIX+key: bounds for key, bounds in search.items()}
        elif observed is None:
            result = {key: cast(Box, tuple(float(value) for value in bounds)) for key, bounds in layout.items()}
        else:
            result = {
                key: (min(card.bbox[0] for card in cards), min(card.bbox[1] for card in cards),
                      max(card.bbox[2] for card in cards), max(card.bbox[3] for card in cards))
                for key, cards in observed.items() if cards
            }
        result.update(fixed or {})
        return result
    if not layout:
        return {}
    names = list(layout)
    rects = _source_rects(plan.size, [cast(Box, tuple(layout[key])) for key in names])
    by_rect: dict[Rect, list[str]] = {}
    for name, rect in zip(names, rects):
        by_rect.setdefault(rect, []).append(name)
    width, height = plan.canvas_size
    overlays: dict[str, Box] = {}
    for index, tile in enumerate(plan.tiles):
        if tile.source_region is not None:
            matches = by_rect.get(tile.source_region, [])
        else:
            a, b, c, d = tile.source
            matches = [name for rect, labels in by_rect.items()
                       if rect[0] <= a < c <= rect[2] and rect[1] <= b < d <= rect[3] for name in labels]
        if not matches:
            continue
        left, top, right, bottom = tile.bounds
        key = f'{PACKED_PREVIEW_PREFIX}{index}:{"+".join(matches)}'
        overlays[key] = (left/width, top/height, right/width, bottom/height)
    return overlays


def encode_preview_jpeg(image: Image.Image | None, *, quality: int = 75) -> tuple[bytes | None, float]:
    """将实际送检图像编码为 JPEG 预览字节流并返回编码耗时毫秒。

    Args:
        image: 最近一次模型输入图像；为 ``None`` 时不编码。
        quality: JPEG 压缩质量，默认 75。

    Returns:
        ``(jpeg_bytes, elapsed_ms)`` 二元组。
    """
    if image is None:
        return None, 0.0
    started = time.perf_counter()
    image_buffer = BytesIO()
    rgb_image = image if image.mode == "RGB" else image.convert("RGB")
    rgb_image.save(image_buffer, format="JPEG", quality=quality)
    return image_buffer.getvalue(), (time.perf_counter() - started) * 1000


def build_preview_regions(
    layout_analyzer: object,
    layout_config: Mapping[str, object],
    names: Sequence[str],
    observation: LayoutObservation | None,
    last_input_plan: PackingPlan | None,
) -> tuple[dict[str, Box], float]:
    """按当前布局模式与实际输入构建只读预览区域边界，并返回构建耗时毫秒。

    Args:
        layout_analyzer: 当前手动或自动布局分析器。
        layout_config: 已验证的布局配置。
        names: 手动布局本帧实际参与的区域键序列。
        observation: 自动布局本帧观测结果；手动布局为 ``None``。
        last_input_plan: 最近一次实际拼图规划；整图或回退为 ``None``。

    Returns:
        ``(regions, elapsed_ms)`` 二元组。
    """
    started = time.perf_counter()
    if isinstance(layout_analyzer, AutoLayoutAnalyzer) and observation is not None:
        regions = preview_regions(
            {},
            observed=observation.regions,
            search=layout_analyzer.preview_search_regions,
            fixed={"landlord_cards": layout_analyzer.bottom_region},
        )
    else:
        raw_layout = cast(Mapping[str, Sequence[float]], layout_config["layout"])
        preview_layout = (
            raw_layout
            if last_input_plan is None
            else {key: raw_layout[key] for key in names}
        )
        regions = preview_regions(preview_layout, plan=last_input_plan)
    return regions, (time.perf_counter() - started) * 1000
