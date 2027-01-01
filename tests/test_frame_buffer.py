"""双线程单槽覆盖异步采集与拼图缓冲区回归测试。"""

from __future__ import annotations

import time
import unittest
from unittest.mock import Mock

from PIL import Image

from core.packing.packed_pipeline import PackedPipeline
from core.types import Detection
from core.vision.frame_buffer import AsyncFrameBuffer, CaptureSpec
from test_packed_pipeline import raw_result


class _FakeCapture:
    """按调用序号返回不同底色图像的可控截图替身。"""

    def __init__(self, _title: str, *, delay_sec: float = 0.0) -> None:
        """初始化递增帧计数。

        Args:
            _title: 目标窗口标题。
            delay_sec: 可选的模拟截图延迟秒数。
        """
        self.count = 0
        self.delay_sec = delay_sec
        self.last_capture_method = "window"

    def capture_window(self) -> Image.Image:
        """生成带当前计数像素标记的 1000×800 RGB 图。

        Returns:
            像素 (0, 0) 的红色通道等于当前帧序号的图像。
        """
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        self.count += 1
        return Image.new("RGB", (1000, 800), (min(255, self.count), 40, 80))


class FrameBufferTests(unittest.TestCase):
    """验证单槽覆写丢弃旧未读帧、独立画布防竞争、代次失效与线程安全回收。"""

    def _manual_spec(self, *, pace_sec: float = 0.01) -> CaptureSpec:
        """构造 4 区手动拼图采集规格。

        Args:
            pace_sec: 槽位刷新节拍秒数。

        Returns:
            合法的 CaptureSpec。
        """
        return CaptureSpec(
            window_title="Game",
            packed_mode=True,
            region_names=("player_hand", "opponent_left", "opponent_right", "player_played"),
            regions=(
                (0.04, 0.70, 0.96, 0.85),
                (0.20, 0.25, 0.47, 0.45),
                (0.48, 0.25, 0.85, 0.45),
                (0.04, 0.46, 0.96, 0.57),
            ),
            scales=(0.7, 1.0, 1.0, 0.85),
            canvas_size=(768, 480),
            pace_sec=pace_sec,
        )

    def test_single_slot_overwrites_unread_old_frames_and_returns_latest(self) -> None:
        """YOLO 忙碌期间采集线程持续覆盖单槽，丢弃旧未读帧，取帧直接拿到最新一帧。"""
        capture_holder: list[_FakeCapture] = []

        def factory(title: str) -> _FakeCapture:
            cap = _FakeCapture(title)
            capture_holder.append(cap)
            return cap

        buf = AsyncFrameBuffer(self._manual_spec(pace_sec=0.01), capture_factory=factory)
        buf.start()
        self.addCleanup(buf.stop)

        first = buf.take_latest(timeout=2.0)
        self.assertIsNotNone(first)
        assert first is not None
        self.assertIsNotNone(first.packed_canvas)
        self.assertIsNotNone(first.plan)

        # 模拟 YOLO 推理耗时期间，后台采集线程产生多帧并持续覆写同一单槽
        deadline = time.monotonic() + 2.0
        while buf.dropped_frames < 2 and time.monotonic() < deadline:
            time.sleep(0.015)
        self.assertGreaterEqual(buf.dropped_frames, 2)

        latest = buf.take_latest(timeout=2.0)
        self.assertIsNotNone(latest)
        assert latest is not None
        assert first.image is not None and latest.image is not None
        self.assertGreater(latest.image.getpixel((0, 0))[0], first.image.getpixel((0, 0))[0])
        # 两帧拥有各自独立的画布对象，避免跨线程读写冲突
        self.assertIsNot(first.packed_canvas, latest.packed_canvas)

    def test_invalidate_discards_stale_slot_and_serves_fresh_generation(self) -> None:
        """重置或切换布局调用 invalidate 后，旧代次槽位被丢弃，只返回新代次帧。"""
        buf = AsyncFrameBuffer(self._manual_spec(pace_sec=0.01), capture_factory=_FakeCapture)
        buf.start()
        self.addCleanup(buf.stop)

        first = buf.take_latest(timeout=2.0)
        self.assertIsNotNone(first)
        assert first is not None
        time.sleep(0.05)

        buf.invalidate()
        second = buf.take_latest(timeout=2.0)
        self.assertIsNotNone(second)
        assert second is not None
        self.assertGreater(second.generation, first.generation)

    def test_detect_prepared_reuses_prepacked_canvas_and_restores_coordinates(self) -> None:
        """PackedPipeline.detect_prepared 直接消费预拼图画布并正确还原原图坐标与尺度学习。"""
        buf = AsyncFrameBuffer(self._manual_spec(pace_sec=0.05), capture_factory=_FakeCapture)
        buf.start()
        self.addCleanup(buf.stop)

        prepared = buf.take_latest(timeout=2.0)
        self.assertIsNotNone(prepared)
        assert prepared is not None and prepared.plan is not None and prepared.packed_canvas is not None
        tile = prepared.plan.tiles[0]
        a, b, _, _ = tile.source
        card = Detection("A", (a + 20.0, b + 20.0, a + 40.0, b + 50.0))

        detector = Mock()
        detector.detect_packed.return_value = (raw_result([Detection("A", tile.project(card.bbox))]), 4.5)
        detector.restore_result.return_value = "restored_ok"

        pipeline = PackedPipeline()
        result, elapsed = pipeline.detect_prepared(prepared, detector)
        self.assertEqual((result, elapsed), ("restored_ok", 4.5))
        self.assertIs(detector.detect_packed.call_args.args[0], prepared.packed_canvas)
        self.assertIs(pipeline.last_input, prepared.packed_canvas)
        self.assertIs(pipeline.last_input_plan, prepared.plan)
        self.assertEqual(pipeline.timings["region_count"], 4.0)
        restored = detector.restore_result.call_args.args[2]
        self.assertEqual(len(restored), 1)
        for actual, expected in zip(restored[0].bbox, card.bbox):
            self.assertAlmostEqual(actual, expected)

    def test_stop_joins_background_thread_cleanly(self) -> None:
        """停止缓冲区后后台采集线程干净退出，不留孤儿线程。"""
        buf = AsyncFrameBuffer(self._manual_spec(), capture_factory=_FakeCapture)
        buf.start()
        self.assertTrue(buf.is_running)
        buf.stop(timeout=2.0)
        self.assertFalse(buf.is_running)

    def test_transient_capture_exception_does_not_kill_background_thread(self) -> None:
        """截图瞬态抛异常时当作空帧回传，不阻塞超时且后台线程持续存活自动恢复。"""
        calls = {"n": 0}

        class _FlakyCapture(_FakeCapture):
            def capture_window(self) -> Image.Image:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("transient GDI lock")
                return super().capture_window()

        buf = AsyncFrameBuffer(self._manual_spec(pace_sec=0.01), capture_factory=_FlakyCapture)
        buf.start()
        self.addCleanup(buf.stop)

        first = buf.take_latest(timeout=1.0)
        self.assertIsNotNone(first)
        assert first is not None
        self.assertIsNone(first.image)
        self.assertEqual(first.capture_method, "unavailable")
        self.assertTrue(buf.is_running)

        recovered = buf.take_latest(timeout=1.0)
        self.assertIsNotNone(recovered)
        assert recovered is not None
        self.assertIsNotNone(recovered.image)
        self.assertTrue(buf.is_running)


if __name__ == "__main__":
    unittest.main()
