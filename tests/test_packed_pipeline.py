"""手动五区拼图、规划缓存、纯拼图无回退和缓冲复用测试。"""

import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from core.packing.packed_pipeline import PackedPipeline
from core.packing.square_packing import make_square_plan
from core.types import Detection


def raw_result(cards: list[Detection]) -> Mock:
    """建立同时支持整图解析和拼图恢复的模型输出替身。

    Args:
        cards: 像素坐标检测。
    Returns:
        具备 xyxy、cls、conf 和 names 的原始结果。
    """
    result = Mock()
    names = list(dict.fromkeys(c.name for c in cards))
    result.names = dict(enumerate(names))
    boxes = np.array([c.bbox for c in cards], dtype=float).reshape((-1, 4))
    classes = np.array([names.index(c.name) for c in cards], dtype=float)
    scores = np.array([c.confidence for c in cards], dtype=float)
    for tensor, values in ((result.boxes.xyxy, boxes), (result.boxes.cls, classes), (result.boxes.conf, scores)):
        tensor.cpu.return_value.tolist.return_value = values.tolist()
        tensor.cpu.return_value.numpy.return_value = values
    return result


class PipelineTests(unittest.TestCase):
    """不使用权重，验证布局路线、完整性与当前帧语义。"""

    def setUp(self) -> None:
        """建立覆盖五区的几何规划和安全的单个目标。"""
        self.pipeline = PackedPipeline()
        self.image = Image.new("RGB", (1000, 800), (80, 80, 80))
        self.regions = [(.04, .7, .96, .85), (.04, .46, .96, .57), (.2, .25, .47, .45),
                        (.48, .25, .85, .45), (.37, 0., .55, .08)]
        self.plan = make_square_plan(self.image.size, self.regions)
        self.detector = Mock()
        self.detector.detect.return_value = ("full", 10.)
        self.detector.restore_result.return_value = "restored"
        tile = self.plan.tiles[0]
        a, b, _, _ = tile.source
        self.card = Detection("A", (a+20., b+20., a+40., b+50.))
        self.detector.detect_packed.return_value = (raw_result([Detection("A", tile.project(self.card.bbox))]), 5.)

    def test_model_canvas_change_replans_and_restores_coordinates(self) -> None:
        """矩形与方形目标均生成精确像素画布，切换尺寸不复用旧坐标变换。"""
        from core.packing.square_packing import make_rect_plan
        scales = [1.] * len(self.regions)
        with patch('core.packing.packed_pipeline.make_rect_plan', wraps=make_rect_plan) as build:
            for size in ((960, 608), (960, 960)):
                plan = make_rect_plan(self.image.size, self.regions, scales, size)
                tile = plan.tiles[0]
                a, b, _, _ = tile.source
                card = Detection('A', (a+20., b+20., a+40., b+50.))
                self.detector.detect_packed.return_value = (raw_result([Detection('A', tile.project(card.bbox))]), 5.)
                self.pipeline.detect(self.image, self.detector, self.regions, scales=scales, canvas_size=size)
                self.assertEqual(self.detector.detect_packed.call_args.args[0].size, size)
                restored = self.detector.restore_result.call_args.args[2]
                self.assertEqual(len(restored), 1)
                for actual, expected in zip(restored[0].bbox, card.bbox):
                    self.assertAlmostEqual(actual, expected)
            self.assertEqual(build.call_count, 2)

    def test_auto_always_uses_full_and_does_not_build_a_plan(self) -> None:
        """自动模式始终整图，哪怕已曾运行过手动拼图。"""
        self.pipeline.detect(self.image, self.detector, self.regions)
        self.detector.reset_mock()
        with patch("core.packing.packed_pipeline.make_square_plan") as build:
            for _ in range(8):
                self.pipeline.detect(self.image, self.detector, None)
        build.assert_not_called()
        self.detector.detect_packed.assert_not_called()
        self.assertEqual(self.detector.detect.call_count, 8)

    def test_manual_first_frame_packs_and_restores_original_coordinates(self) -> None:
        """手动首帧无需整图预热，返回原图坐标而非画布坐标。"""
        result, elapsed = self.pipeline.detect(self.image, self.detector, self.regions)
        self.assertEqual((result, elapsed), ("restored", 5.))
        self.assertEqual(self.detector.detect_packed.call_args.args[0].size, (640, 640))
        self.detector.detect.assert_not_called()
        cards = self.detector.restore_result.call_args.args[2]
        self.assertEqual(len(cards), 1)
        for actual, expected in zip(cards[0].bbox, self.card.bbox):
            self.assertAlmostEqual(actual, expected)

    def test_geometry_and_canvas_are_reused_but_model_is_called_each_frame(self) -> None:
        """固定布局只规划一次，下一帧仍重新采图和推理。"""
        with patch("core.packing.packed_pipeline.make_square_plan", wraps=make_square_plan) as build:
            self.pipeline.detect(self.image, self.detector, self.regions)
            canvas = self.detector.detect_packed.call_args.args[0]
            self.pipeline.detect(self.image.copy(), self.detector, self.regions)
        self.assertEqual(build.call_count, 1)
        self.assertIs(canvas, self.detector.detect_packed.call_args.args[0])
        self.assertEqual(self.pipeline.timings["plan_ms"], 0.)
        self.assertEqual(self.detector.detect_packed.call_count, 2)

    def test_size_or_region_changes_rebuild_geometry(self) -> None:
        """窗口尺寸或用户框变化时不能套用旧坐标。"""
        self.detector.detect_packed.return_value = (raw_result([]), 5.)
        with patch("core.packing.packed_pipeline.make_square_plan", wraps=make_square_plan) as build:
            self.pipeline.detect(self.image, self.detector, self.regions)
            self.pipeline.detect(self.image.resize((900, 700)), self.detector, self.regions)
            self.pipeline.detect(self.image, self.detector, self.regions[:-1])
        self.assertEqual(build.call_count, 3)

    def test_empty_packed_result_stays_packed_without_full_fallback(self) -> None:
        """空拼图直接返回空结果，不再同帧复查整图。"""
        self.detector.detect_packed.return_value = (raw_result([]), 5.)
        result, elapsed = self.pipeline.detect(self.image, self.detector, self.regions)
        self.assertEqual((result, elapsed), ("restored", 5.))
        self.detector.detect.assert_not_called()
        self.assertEqual(self.pipeline.timings["model_calls"], 1.)
        self.detector.restore_result.assert_called_once()
        self.assertEqual(self.detector.restore_result.call_args.args[2], [])

    def test_cross_tile_or_padding_result_is_ignored_without_dropping_frame(self) -> None:
        """灰边内的伪目标直接忽略，不回退整图，也不影响同帧其他正常牌。"""
        self.detector.detect_packed.return_value = (raw_result([Detection("A", (0., 0., 2., 2.))]), 5.)
        self.assertEqual(self.pipeline.detect(self.image, self.detector, self.regions), ("restored", 5.))
        self.detector.detect.assert_not_called()
        self.assertEqual(self.detector.restore_result.call_args.args[2], [])
        self.assertEqual(self.pipeline.timings["model_calls"], 1.)
        tile = self.plan.tiles[0]
        self.detector.detect_packed.return_value = (raw_result([
            Detection("A", (0., 0., 2., 2.)),
            Detection("A", tile.project(self.card.bbox)),
        ]), 5.)
        self.assertEqual(self.pipeline.detect(self.image, self.detector, self.regions), ("restored", 5.))
        self.assertEqual(len(self.detector.restore_result.call_args.args[2]), 1)

    def test_runtime_failure_waits_without_fallback_and_full_failure_propagates(self) -> None:
        """拼图后端失败返回None不回退原图，整图模式失败仍向上传播真实故障。"""
        self.detector.detect_packed.side_effect = RuntimeError("bad shape")
        result, _ = self.pipeline.detect(self.image, self.detector, self.regions)
        self.assertIsNone(result)
        self.detector.detect.assert_not_called()
        self.assertEqual(self.pipeline.timings["model_calls"], 1.)
        self.detector.detect.side_effect = RuntimeError("device failed")
        with self.assertRaisesRegex(RuntimeError, "device failed"):
            self.pipeline.detect(None, self.detector, self.regions)

    def test_restore_result_avoids_image_copy_and_preserves_detections(self) -> None:
        """坐标还原构造轻量零图像拷贝结果，不依赖整图 RGB/BGR 拷贝即可被后续链路读取。"""
        from core.types import build_restored_result, read_detections

        raw = raw_result([self.card])
        raw.path = "test.png"
        restored = build_restored_result(raw, (1920, 1080), [self.card])
        self.assertEqual(restored.orig_shape, (1080, 1920))
        self.assertEqual(restored.path, "test.png")
        self.assertEqual(len(restored.boxes), 1)
        parsed = read_detections(restored)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].name, self.card.name)
        self.assertEqual(parsed[0].bbox, self.card.bbox)


if __name__ == "__main__":
    unittest.main()
