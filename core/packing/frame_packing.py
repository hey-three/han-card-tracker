"""独立于模型和 Qt 的重叠切分、画布规划及原图坐标恢复。"""

from __future__ import annotations

from collections.abc import Sequence

from core.types import Box, Detection, Rect, overlap

PACKED_CANVAS_SIZE = (640, 640)


class Tile:
    """记录原图裁片及其在统一缩放画布上的位置。

    Attributes:
        source: Rect，原图整数矩形。
        x: int，图块在画布的横向偏移。
        y: int，图块在画布的纵向偏移。
        render_size: tuple[int, int]，整数绘制尺寸，用于严格恢复坐标。
        source_region: 原始用户框的像素边界；None沿用旧整图切口判定。
    """

    def __init__(self, source: Rect, x: int, y: int, render_size: tuple[int, int] | None = None,
                 source_region: Rect | None = None) -> None:
        """保存规划器生成的坐标。

        Args:
            source: 非空、非负整数矩形。
            x: 画布非负横向偏移。
            y: 画布非负纵向偏移。
            render_size: 实际绘制宽高；None 保留原尺寸，固定画布使用统一比例缩放后的整数尺寸。
            source_region: 完整用户框；必须包含本裁片，用于区分人工边界和内部切口。

        Raises:
            TypeError: 坐标、绘制尺寸或用户框边界不是整数元组。
            ValueError: 矩形为空、偏移为负、绘制尺寸非正或用户框未包含裁片。
        """
        if not isinstance(source, tuple) or len(source) != 4:
            raise TypeError("图块矩形必须是四元组")
        if any(type(v) is not int for v in (*source, x, y)):
            raise TypeError("图块坐标必须是整数")
        if min(*source, x, y) < 0 or source[0] >= source[2] or source[1] >= source[3]:
            raise ValueError("图块坐标无效")
        if source_region is not None:
            if (not isinstance(source_region, tuple) or len(source_region) != 4
                    or any(type(v) is not int for v in source_region)):
                raise TypeError('用户框边界必须是整数四元组')
            a, b, c, d = source_region
            if not (0 <= a <= source[0] < source[2] <= c and 0 <= b <= source[1] < source[3] <= d):
                raise ValueError('用户框必须完整包含本裁片')
        self.source_region = source_region
        if render_size is None:
            render_size = source[2]-source[0], source[3]-source[1]
        if (not isinstance(render_size, tuple) or len(render_size) != 2
                or any(type(v) is not int for v in render_size)):
            raise TypeError("绘制尺寸必须是整数二元组")
        if min(render_size) <= 0:
            raise ValueError("绘制尺寸必须为正")
        self.source, self.x, self.y = source, x, y
        self.render_size = render_size

    @property
    def bounds(self) -> Rect:
        """返回画布边界。

        Returns:
            缩放和偏移后的画布整数矩形。
        """
        return self.x, self.y, self.x + self.render_size[0], self.y + self.render_size[1]

    def project(self, box: Box) -> Box:
        """把原图检测框映射到当前裁片在画布上的位置，供训练标注和验证复用。

        Args:
            box: 已校验且位于 source 内的原图像素框。

        Returns:
            画布像素框；使用实际取整后的绘制尺寸，与恢复公式严格互逆。
        """
        a, b, c, d = self.source
        sx, sy = self.render_size[0]/(c-a), self.render_size[1]/(d-b)
        return ((box[0]-a)*sx+self.x, (box[1]-b)*sy+self.y,
                (box[2]-a)*sx+self.x, (box[3]-b)*sy+self.y)

    def unproject(self, box: Box) -> Box:
        """把当前裁片的画布框恢复为原图像素坐标。

        Args:
            box: 已确认落在该裁片内部的画布像素框。

        Returns:
            原图坐标；不会把缩放后的坐标直接当作原图坐标。
        """
        a, b, c, d = self.source
        sx, sy = (c-a)/self.render_size[0], (d-b)/self.render_size[1]
        return ((box[0]-self.x)*sx+a, (box[1]-self.y)*sy+b,
                (box[2]-self.x)*sx+a, (box[3]-self.y)*sy+b)


def _covers_fragment(whole: Detection, fragment: Detection) -> bool:
    """判断完整框是否覆盖残片自身至少85%的面积。

    Args:
        whole: 原坐标完整检测。
        fragment: 原坐标切边检测。
    Returns:
        是否可由完整框替代残片，不能用较小框面积替代残片作分母。
    """
    a, b, c, d = fragment.bbox
    x, y, z, w = whole.bbox
    return max(0., min(c, z)-max(a, x))*max(0., min(d, w)-max(b, y)) >= .85*(c-a)*(d-b)


class PackingPlan:
    """保存单帧的切片和恢复关系。

    Attributes:
        size: tuple[int, int]，原图宽高。
        tiles: tuple[Tile, ...]，不可变图块序列。
        canvas_size: tuple[int, int]，画布宽高。
    """

    def __init__(self, size: tuple[int, int], tiles: Sequence[Tile], canvas_size: tuple[int, int] | None = None) -> None:
        """持有规划结果。

        Args:
            size: 原图正整数宽高。
            tiles: 非空图块序列，源矩形必须位于原图内部。
            canvas_size: 明确的固定画布宽高；None 使用图块边界包围框。

        Raises:
            TypeError: 原图/画布尺寸或图块类型错误。
            ValueError: 尺寸非正、图块为空、源裁片越界或目标图块超出固定画布。
        """
        if not isinstance(size, tuple) or len(size) != 2 or any(type(v) is not int for v in size):
            raise TypeError("原图尺寸必须是整数二元组")
        if min(size) <= 0 or not tiles:
            raise ValueError("拼图至少需要一个图块")
        if any(not isinstance(tile, Tile) for tile in tiles):
            raise TypeError("图块必须是 Tile")
        if any(t.source[2] > size[0] or t.source[3] > size[1] for t in tiles):
            raise ValueError("裁片超出原图")
        self.size, self.tiles = size, tuple(tiles)
        enclosing = (max(t.bounds[2] for t in tiles), max(t.bounds[3] for t in tiles))
        if canvas_size is not None:
            if (not isinstance(canvas_size, tuple) or len(canvas_size) != 2
                    or any(type(v) is not int for v in canvas_size)):
                raise TypeError("画布尺寸必须是整数二元组")
            if min(canvas_size) <= 0 or any(a > b for a, b in zip(enclosing, canvas_size)):
                raise ValueError("图块超出固定画布")
        self.canvas_size = enclosing if canvas_size is None else canvas_size

    def restore(self, detections: Sequence[Detection]) -> tuple[list[Detection], str]:
        """还原检测并消除跨块同类副本；忽略灰缝伪框和内部切口残片，绝不整帧作废。

        Args:
            detections: 当前画布的像素检测；同一原始帧，不跨帧合并。
        Returns:
            (原图检测, 空字符串)；异类同位置候选交由下游统一过滤器处理。
        """
        safe: list[tuple[Detection, int]] = []
        user_border: list[tuple[Detection, int]] = []
        for detection in detections:
            a, b, c, d = detection.bbox
            owners = [(i, t) for i, t in enumerate(self.tiles)
                      if t.bounds[0] <= (a+c)/2 < t.bounds[2] and t.bounds[1] <= (b+d)/2 < t.bounds[3]]
            if len(owners) != 1:
                # 忽略落在图块间隔或留白区域的伪框，不影响同帧其余正常牌面。
                continue
            index, tile = owners[0]
            x1, y1, x2, y2 = tile.bounds
            crossing = a < x1 or b < y1 or c > x2 or d > y2
            a, b, c, d = max(a, x1), max(b, y1), min(c, x2), min(d, y2)
            sx, sy, ex, ey = tile.source
            # 紧贴算法内部切口线的半截牌由相邻重叠裁片里的完整画面负责识别，此处直接忽略。
            outer = tile.source_region or (0, 0, *self.size)
            cut = ((crossing and tile.source_region is None)
                   or (sx > outer[0] and a <= x1+2) or (sy > outer[1] and b <= y1+2)
                   or (ex < outer[2] and c >= x2-2) or (ey < outer[3] and d >= y2-2))
            if cut:
                continue
            restored = Detection(detection.name, tile.unproject((a, b, c, d)), detection.confidence)
            if tile.source_region is not None and (a <= x1+2 or b <= y1+2 or c >= x2-2 or d >= y2-2):
                user_border.append((restored, index))
            else:
                safe.append((restored, index))
        kept: list[tuple[Detection, int]] = []
        for detection, index in sorted(safe, key=lambda item: -item[0].confidence):
            duplicate = False
            for old, old_index in kept:
                if index == old_index:
                    continue
                iou = overlap(detection.bbox, old.bbox)
                if iou >= .65 and detection.name == old.name:
                    duplicate = True
                    break
            if not duplicate:
                kept.append((detection, index))
        # 人工边缘的小残片优先由完整副本替代；位置高度重叠的完整候选交统一过滤器，
        # 避免此处按先后顺序提前丢掉更高分结果或大小王候选。
        for detection, index in sorted(user_border, key=lambda item: -item[0].confidence):
            if not any(old_index != index and _covers_fragment(old, detection)
                       and overlap(old.bbox, detection.bbox) < .65 for old, old_index in kept):
                kept.append((detection, index))
        return [d for d, _ in kept], ""
