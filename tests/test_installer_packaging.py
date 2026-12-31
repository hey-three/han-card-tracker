"""Inno Setup 安装向导脚本编译与发布文件过滤回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

from scripts import build_release


class InstallerPackagingTests(unittest.TestCase):
    """验证安装向导的干净文件过滤、ISCC 参数构造与真实编译可用性。"""

    def setUp(self) -> None:
        """在 tests/.tmp 下创建隔离的模拟构建目录。"""
        root = Path(__file__).resolve().parent / ".tmp"
        self.temp_dir = root / f"installer_{uuid4().hex}"
        self.temp_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.temp_dir, ignore_errors=True)

    def _make_mock_bundle(self) -> Path:
        """创建包含正常产物及应被过滤的运行缓存的模拟构建目录。

        Returns:
            模拟的 dist/HanCardTracker 目录路径。
        """
        bundle = self.temp_dir / "dist" / "HanCardTracker"
        (bundle / "_internal" / "yolo" / "weights" / "demo").mkdir(parents=True)
        (bundle / "HanCardTracker.exe").write_bytes(b"MZ-dummy-exe")
        (bundle / "_internal" / "yolo" / "weights" / "demo" / "best.pt").write_bytes(b"pt")
        (bundle / "_internal" / "yolo" / "weights" / "demo" / "model_config.yaml").write_text("input: {}", encoding="utf-8")
        # 以下均为运行/验收产物，不应打入安装包或压缩包
        (bundle / "_internal" / "yolo" / "weights" / "demo" / "best.onnx").write_bytes(b"onnx")
        (bundle / "_internal" / "yolo" / "weights" / "demo" / "best.onnx.meta.json").write_text("{}", encoding="utf-8")
        (bundle / "config").mkdir()
        (bundle / "config" / "config.yaml").write_text("personal: true\n", encoding="utf-8")
        (bundle / "logs").mkdir()
        (bundle / "logs" / "runtime.jsonl").write_text("{}\n", encoding="utf-8")
        (bundle / "diagnostics").mkdir()
        (bundle / "diagnostics" / "session.json").write_text("{}", encoding="utf-8")
        (bundle / "Ultralytics").mkdir()
        (bundle / "Ultralytics" / "settings.json").write_text("{}", encoding="utf-8")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=build_release.ROOT, text=True).strip()
        (bundle / "build-info.json").write_text(
            json.dumps({"version": "v0.5.2", "flavor": "cpu", "source_head": head, "models": []}),
            encoding="utf-8",
        )
        return bundle

    def test_collect_release_files_excludes_runtime_data_and_exported_caches(self) -> None:
        """干净发布文件列表必须排除个人配置、日志、诊断及导出缓存。"""
        bundle = self._make_mock_bundle()
        rel_paths = {path.relative_to(bundle).as_posix() for path in build_release._collect_release_files(bundle)}
        self.assertIn("HanCardTracker.exe", rel_paths)
        self.assertIn("_internal/yolo/weights/demo/best.pt", rel_paths)
        self.assertIn("_internal/yolo/weights/demo/model_config.yaml", rel_paths)
        self.assertNotIn("config/config.yaml", rel_paths)
        self.assertNotIn("logs/runtime.jsonl", rel_paths)
        self.assertNotIn("diagnostics/session.json", rel_paths)
        self.assertNotIn("Ultralytics/settings.json", rel_paths)
        self.assertNotIn("_internal/yolo/weights/demo/best.onnx", rel_paths)
        self.assertNotIn("_internal/yolo/weights/demo/best.onnx.meta.json", rel_paths)

    def test_find_iscc_rejects_missing_explicit_path(self) -> None:
        """显式指定不存在的 ISCC.exe 路径时明确报 FileNotFoundError。"""
        with self.assertRaises(FileNotFoundError):
            build_release.find_iscc(self.temp_dir / "missing_iscc.exe")

    def test_inno_setup_chinese_scripts_keep_utf8_bom(self) -> None:
        """Inno Setup 中文脚本和语言文件必须带 UTF-8 BOM，避免安装界面乱码。"""
        for rel in ("scripts/packaging/han_tracker.iss", "scripts/packaging/ChineseSimplified.isl"):
            raw = (build_release.ROOT / rel).read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), f"{rel} 缺少 UTF-8 BOM")

    def test_prepare_inputs_writes_expected_default_release_config(self) -> None:
        """打包默认配置开启置顶、左右排列、置信度 0.55 与手动拼图检测。"""
        import yaml
        inputs_dir = self.temp_dir / "inputs"
        build_release.prepare_inputs(inputs_dir)
        cfg = yaml.safe_load((inputs_dir / "config" / "config.yaml").read_text(encoding="utf-8"))
        self.assertTrue(cfg["always_on_top"])
        self.assertEqual(cfg["panel_arrangement"], "horizontal")
        self.assertAlmostEqual(cfg["yolo_confidence_threshold"], 0.55)
        self.assertTrue(cfg["packed_inference"])
        default_name = cfg["current_layout"]
        self.assertEqual(default_name, "请新建布局")
        self.assertEqual(cfg["window_layouts"][default_name]["mode"], "manual")
        self.assertEqual(len(cfg["window_layouts"][default_name]["layout"]), 5)

    def test_real_iscc_compiles_chinese_installer_when_installed(self) -> None:
        """本机装有 Inno Setup 6 时，真实编译 han_tracker.iss 与中文语言包生成 Setup.exe。"""
        try:
            iscc = build_release.find_iscc()
        except FileNotFoundError:
            self.skipTest("本机未安装 Inno Setup 6")
        bundle = self._make_mock_bundle()
        with patch.object(build_release, "_sync_bundle_docs_and_metadata"):
            try:
                installer = build_release.build_installer(bundle, "v0.5.2", "cpu", iscc=iscc)
            except OSError as exc:
                if getattr(exc, "winerror", None) == 623:
                    self.skipTest("受限沙箱无法启动 32 位 ISCC.exe（WinError 623）")
                raise
        self.assertTrue(installer.is_file())
        self.assertEqual(installer.name, "HanCardTracker-v0.5.2-Windows-CPU-Setup.exe")
        self.assertGreater(installer.stat().st_size, 100_000)
        self.assertFalse((self.temp_dir / "installer-staging").exists())


if __name__ == "__main__":
    unittest.main()
