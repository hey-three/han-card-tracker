"""核心层共用的零依赖几何与视觉检测基础类型。

集中定义矩形坐标、YOLO 张量读取协议、像素检测框及重叠计算，
使视觉（vision）、拼图（packing）、布局（layout）和诊断（diagnostics）
保持单向依赖，无需反向耦合具体业务分析器。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Protocol, cast

Box = tuple[float, float, float, float]
Rect = tuple[int, int, int, int]


class BoxTensor(Protocol):
    """检测坐标张量的最小读取接口。"""

    def cpu(self) -> BoxTensor:
        """返回 CPU 张量。"""
        ...

    def tolist(self) -> list[list[float]]:
        """返回二维坐标列表。"""
        ...


class ClassTensor(Protocol):
    """类别及置信度张量的最小读取接口。"""

    def cpu(self) -> ClassTensor:
        """返回 CPU 张量。"""
        ...

    def tolist(self) -> list[float]:
        """返回一维数值列表。"""
        ...


class YoloBoxes(Protocol):
    """YOLO 检测框读取接口。

    Attributes:
        xyxy: 原始像素坐标张量。
        cls: 类别编号张量。
    """

    xyxy: BoxTensor
    cls: ClassTensor


class YoloResult(Protocol):
    """YOLO 单帧结果读取接口。

    Attributes:
        boxes: 检测框，未检测到目标时可以为 None。
        names: 类别编号到 YOLO 标签的映射。
    """

    boxes: YoloBoxes | None
    names: Mapping[int, str]


class _CpuListTensor:
    """兼容 YOLO 张量 ``.cpu().tolist()`` 调用链的纯 Python 轻量包装。"""

    def __init__(self, data: list[list[float]] | list[float]) -> None:
        """保存已构造好的坐标或标量列表。

        Args:
            data: 二维坐标列表或一维数值列表。
        """
        self._data = data

    def cpu(self) -> _CpuListTensor:
        """返回自身，无需张量拷贝或设备迁移。

        Returns:
            当前轻量包装实例。
        """
        return self

    def tolist(self) -> list[list[float]] | list[float]:
        """返回底层 Python 列表。

        Returns:
            二维坐标或一维数值列表。
        """
        return self._data


class RestoredBoxes:
    """零拷贝原图检测框容器，满足 ``YoloBoxes`` 读取协议。

    Attributes:
        xyxy: 像素边界列表包装。
        cls: 类别索引列表包装。
        conf: 置信度列表包装。
    """

    def __init__(self, xyxy: list[list[float]], cls: list[float], conf: list[float]) -> None:
        """按检测框顺序构造轻量坐标与分数容器。

        Args:
            xyxy: 每个目标的 ``[x1, y1, x2, y2]`` 像素坐标列表。
            cls: 每个目标对应的类别编号列表。
            conf: 每个目标对应的置信度列表。

        Raises:
            ValueError: 三个列表长度不一致。
        """
        if not len(xyxy) == len(cls) == len(conf):
            raise ValueError("坐标、类别与置信度数量必须一致")
        self.xyxy = _CpuListTensor(xyxy)
        self.cls = _CpuListTensor(cls)
        self.conf = _CpuListTensor(conf)

    def __len__(self) -> int:
        """返回检测框数量。"""
        return len(self.cls._data)


class RestoredResult:
    """零图像拷贝的原图坐标还原结果，避免构造整图 BGR 数组。

    Attributes:
        names: 类别编号到 YOLO 标签的映射。
        boxes: 轻量检测框容器。
        orig_shape: 原图高宽 ``(height, width)``。
        path: 原始结果路径元数据。
    """

    def __init__(
        self,
        names: Mapping[int, str],
        boxes: RestoredBoxes,
        orig_shape: tuple[int, int] = (0, 0),
        path: str = "",
    ) -> None:
        """初始化零图像拷贝结果对象。

        Args:
            names: 类别编号到名称映射。
            boxes: 已还原的原图坐标框容器。
            orig_shape: 原图 ``(高, 宽)``。
            path: 可选路径元数据。
        """
        self.names: dict[int, str] = {int(k): str(v) for k, v in names.items()}
        self.boxes: RestoredBoxes = boxes
        self.orig_shape: tuple[int, int] = orig_shape
        self.path: str = path


def build_restored_result(raw: object, image_size: tuple[int, int], cards: Sequence[Detection]) -> RestoredResult:
    """构造零图像拷贝的原图检测结果，供拼图还原与同位置去重复用。

    Args:
        raw: 当前模型画布结果，须提供 ``names`` 类别映射。
        image_size: 原图 ``(width, height)`` 像素尺寸。
        cards: 已恢复或过滤后的原图像素检测框序列。

    Returns:
        零图像拷贝的轻量 ``RestoredResult`` 对象。

    Raises:
        TypeError: ``raw`` 缺少合法的 ``names`` 类别映射。
    """
    raw_names = getattr(raw, "names", None)
    if not isinstance(raw_names, Mapping):
        raise TypeError("原始结果必须提供类别名称映射")
    names: dict[int, str] = {int(k): str(v) for k, v in raw_names.items()}
    indices = {name: index for index, name in names.items()}
    xyxy: list[list[float]] = []
    cls_ids: list[float] = []
    confs: list[float] = []
    for card in cards:
        xyxy.append([card.bbox[0], card.bbox[1], card.bbox[2], card.bbox[3]])
        cls_ids.append(float(indices[card.name]))
        confs.append(float(card.confidence))
    orig_shape = (int(image_size[1]), int(image_size[0]))
    return RestoredResult(
        names=names,
        boxes=RestoredBoxes(xyxy, cls_ids, confs),
        orig_shape=orig_shape,
        path=str(getattr(raw, "path", "") or ""),
    )


class Detection:
    """保存像素坐标下的模型检测结果。

    Attributes:
        name: 模型类别名。
        bbox: 像素边界 (left, top, right, bottom)。
        confidence: 0~1 置信度。
    """

    def __init__(self, name: str, bbox: Box, confidence: float = 1.0) -> None:
        """校验并构造检测框。

        Args:
            name: 非空模型类别名。
            bbox: 四个有限数字组成的非空像素矩形。
            confidence: 0~1 置信度，默认 1.0。

        Raises:
            TypeError: 参数类型错误。
            ValueError: 坐标非有限、矩形为空或置信度越界。

        Examples:
            >>> Detection('A', (1., 2., 3., 4.)).name
            'A'
        """
        if not isinstance(name, str) or not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
            raise TypeError("检测必须包含类别和四个坐标")
        if any(type(v) not in (int, float) for v in (*bbox, confidence)):
            raise TypeError("检测坐标及置信度必须是数字")
        if not name or not all(isfinite(v) for v in (*bbox, confidence)):
            raise ValueError("检测必须有限且类别非空")
        if not (bbox[0] < bbox[2] and bbox[1] < bbox[3] and 0 <= confidence <= 1):
            raise ValueError("检测矩形或置信度无效")
        self.name = name
        self.bbox: Box = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        self.confidence = float(confidence)


def read_detections(raw: object | None) -> list[Detection]:
    """读取模型画布坐标和置信度，跳过退化框并容忍浮点舍入误差。

    Args:
        raw: 当前帧 YOLO 兼容结果，None 表示未取得结果。

    Returns:
        已校验的有效检测列表；无结果时为空。

    Raises:
        ValueError: 模型框、类别及置信度数量不一致。

    Examples:
        >>> read_detections(None)
        []
    """
    if raw is None:
        return []
    result = cast(YoloResult, raw)
    if result.boxes is None:
        return []
    boxes = result.boxes.xyxy.cpu().tolist()
    classes = result.boxes.cls.cpu().tolist()
    confidence_tensor = getattr(result.boxes, "conf", None)
    scores = confidence_tensor.cpu().tolist() if confidence_tensor is not None else [1.0] * len(boxes)
    if not len(boxes) == len(classes) == len(scores):
        raise ValueError("检测输出长度不一致")
    detections: list[Detection] = []
    for box, class_id, score in zip(boxes, classes, scores):
        if (not isinstance(box, (tuple, list)) or len(box) != 4
                or any(type(v) not in (int, float) or not isfinite(v) for v in (*box, class_id, score))):
            continue
        x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
        conf = float(score)
        if not (x1 < x2 and y1 < y2 and -1e-6 <= conf <= 1.0 + 1e-6):
            continue
        label = result.names.get(int(class_id), "") if isinstance(result.names, dict) else result.names[int(class_id)]
        if not isinstance(label, str) or not label:
            continue
        detections.append(Detection(label, (x1, y1, x2, y2), min(1.0, max(0.0, conf))))
    return detections


def overlap(a: Box, b: Box, *, smaller: bool = False) -> float:
    """计算两个非空矩形的 IoU 或交集/较小面积比。

    Args:
        a: 已校验的非空像素矩形。
        b: 已校验的非空像素矩形。
        smaller: 为 True 时使用较小面积作分母，默认计算 IoU。

    Returns:
        0~1 的重叠比例。

    Examples:
        >>> overlap((0., 0., 2., 2.), (0., 0., 2., 2.))
        1.0
    """
    intersection = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    aa = (a[2] - a[0]) * (a[3] - a[1])
    bb = (b[2] - b[0]) * (b[3] - b[1])
    return intersection / (min(aa, bb) if smaller else aa + bb - intersection)
