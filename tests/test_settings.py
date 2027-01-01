# -*- coding: utf-8 -*-
"""ConfigStore 原子保存、不可变快照、订阅推送、校验与故障回滚回归测试。"""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from config import settings
from config.app_config import AppConfig
from config.store import read_config
from config.validation import SETTING_FIELDS


class SettingsTests(unittest.TestCase):
    """完全使用隔离的 ConfigStore 实例与临时 YAML，零全局配置污染。"""

    def setUp(self) -> None:
        """创建指向独立临时文件的 ConfigStore，不再需要备份和还原全局变量。"""
        root = Path(__file__).resolve().parent / ".tmp"
        self.directory = root / uuid4().hex
        self.directory.mkdir(parents=True)
        assert self.directory.resolve().is_relative_to(root.resolve())
        self.addCleanup(shutil.rmtree, self.directory)
        self.path = self.directory / "config.yaml"
        self.path.write_text("frame_length: 3\ncustom_key: retained\n", encoding="utf-8")
        self.store = settings.create_file_store(str(self.path), default_config_path=str(self.path))

    def test_app_config_is_immutable_and_store_notifies_subscribers(self) -> None:
        """AppConfig 为只读不可变快照，ConfigStore 原子更新后向订阅者推送新引用。"""
        received: list[AppConfig] = []
        self.store.subscribe(received.append)
        before = self.store.current
        with self.assertRaises(FrozenInstanceError):
            before.frame_length = 5  # type: ignore[misc]
        after = self.store.update_setting("frame_length", 5)
        self.assertIsNot(after, before)
        self.assertEqual(before.frame_length, 3)
        self.assertEqual(after.frame_length, 5)
        self.assertEqual(received, [after])

    def test_per_mode_layout_memory_survives_reload_and_deletion(self) -> None:
        """旧配置切换时记住原模式，重载后仍可恢复，删除清理失效历史。"""
        keys = ('player_hand', 'player_played', 'opponent_left', 'opponent_right', 'landlord_cards')
        manual = {'window_title': 'Manual', 'layout': {key: [.1, .1, .4, .3] for key in keys}}
        layouts = {'M1': manual, 'M2': manual, 'A': {'window_title': 'Auto', 'mode': 'auto', 'layout': {}}}
        self.store.apply_runtime_updates({"WINDOW_LAYOUTS": layouts})
        self.store.commit_runtime_config(replace(self.store.current, current_layout="M2"))
        self.store.save_current_layout('A')
        saved = read_config(str(self.path))
        self.assertEqual(saved['last_layouts'], {'manual': 'M2', 'auto': 'A'})
        self.assertEqual(self.store.preferred_layout('manual'), 'M2')
        self.assertEqual(self.store.preferred_layout('auto'), 'A')
        self.store.delete_window_layout('M2')
        self.assertEqual(self.store.preferred_layout('manual'), 'M1')
        self.assertNotIn('manual', read_config(str(self.path))['last_layouts'])

    def test_layout_memory_save_failure_preserves_selection_and_history(self) -> None:
        """原子保存失败时当前选择和分模式历史一起保留。"""
        name = next(iter(self.store.current.window_layouts))
        before = self.store.current
        with patch('config.app_config.write_config', side_effect=PermissionError('locked')):
            with self.assertRaises(PermissionError):
                self.store.save_current_layout(name)
        self.assertIs(self.store.current, before)

    def test_panel_arrangement_persists_and_rejects_invalid_values(self) -> None:
        """排列偏好原子保存并保留其他配置，拒绝非法枚举及类型。"""
        for value in ('horizontal', 'vertical'):
            self.store.update_setting('panel_arrangement', value)
            self.assertEqual(read_config(str(self.path))['panel_arrangement'], value)
            self.assertEqual(self.store.current.panel_arrangement, value)
        for value in ('auto', '', 'left'):
            with self.assertRaises(ValueError):
                self.store.update_setting('panel_arrangement', value)
        with self.assertRaises(TypeError):
            self.store.update_setting('panel_arrangement', True)
        original = self.path.read_bytes()
        with patch('config.store.os.replace', side_effect=OSError('read only')):
            with self.assertRaises(OSError):
                self.store.update_setting('panel_arrangement', 'horizontal')
        self.assertEqual(self.store.current.panel_arrangement, 'vertical')
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(read_config(str(self.path))['custom_key'], 'retained')

    def test_diagnostic_disk_quota_validates_and_persists(self) -> None:
        """磁盘额度严格校验并原子持久化，支持两位小数和旧配置缺省值。"""
        self.assertEqual(SETTING_FIELDS['diagnostic_disk_gib'][0], 'DIAGNOSTIC_DISK_GIB')
        for invalid in (True, '2', None):
            with self.assertRaises(TypeError):
                self.store.update_setting('diagnostic_disk_gib', invalid)
        for invalid in (0, -.1, .09, 1024.01, float('nan'), float('inf'), 1.234):
            with self.assertRaises(ValueError):
                self.store.update_setting('diagnostic_disk_gib', invalid)
        self.store.update_setting('diagnostic_disk_gib', 2.25)
        self.assertEqual(read_config(str(self.path))['diagnostic_disk_gib'], 2.25)
        self.assertEqual(self.store.diagnostic_disk_bytes(), int(2.25 * 1024**3))
        self.assertEqual(self.store.runtime_snapshot()['DIAGNOSTIC_DISK_GIB'], 2.25)

    def test_diagnostic_disk_save_failure_keeps_old_value(self) -> None:
        """替换文件失败时磁盘和内存保留旧额度。"""
        previous = self.store.current.diagnostic_disk_gib
        original = self.path.read_bytes()
        with patch('config.store.os.replace', side_effect=OSError('read only')):
            with self.assertRaises(OSError):
                self.store.update_setting('diagnostic_disk_gib', 5.)
        self.assertEqual(self.store.current.diagnostic_disk_gib, previous)
        self.assertEqual(self.path.read_bytes(), original)

    def test_save_preserves_unknown_fields_and_updates_memory(self) -> None:
        """单项保存保留其他配置，并同步快照。"""
        self.store.update_setting("frame_length", 1)
        self.assertEqual(read_config(str(self.path)), {"frame_length": 1, "custom_key": "retained"})
        self.assertEqual(self.store.current.frame_length, 1)

    def test_packed_route_persists_and_rejects_fake_booleans(self) -> None:
        """试验路线通过原子保存和快照传递，拒绝字符串或数字冒充开关。"""
        self.store.update_setting("packed_inference", True)
        self.assertIs(read_config(str(self.path))["packed_inference"], True)
        self.assertIs(self.store.runtime_snapshot()["PACKED_INFERENCE"], True)
        for value in ('true', 1, None):
            with self.subTest(value=value), self.assertRaises(TypeError):
                self.store.update_setting("packed_inference", value)

    def test_packed_route_save_failure_retains_previous_value(self) -> None:
        """磁盘保存失败不发布新的拼图偏好。"""
        previous = self.store.current.packed_inference
        with patch("config.store.os.replace", side_effect=PermissionError("locked")), self.assertRaises(PermissionError):
            self.store.update_setting("packed_inference", not previous)
        self.assertEqual(self.store.current.packed_inference, previous)

    def test_corrupt_config_is_not_overwritten(self) -> None:
        """损坏配置必须报错，不能降级为空字典再覆盖。"""
        original = "broken: [\n"
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.update_setting("frame_length", 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_replace_failure_preserves_file_and_memory(self) -> None:
        """磁盘替换失败时，旧配置与运行值都保留。"""
        original = self.path.read_bytes()
        previous = self.store.current.frame_length
        with patch("config.store.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.store.update_setting("frame_length", 1)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.store.current.frame_length, previous)
        self.assertEqual(list(self.path.parent.glob(".config-*.tmp")), [])

    def test_invalid_frame_length_is_rejected(self) -> None:
        """拒绝零、负数、浮点数和 bool 帧长度。"""
        for value, error in ((0, ValueError), (-1, ValueError), (1.5, TypeError), (True, TypeError)):
            with self.subTest(value=value), self.assertRaises(error):
                self.store.update_setting("frame_length", value)

    def test_opening_trigger_validation_and_persistence(self) -> None:
        """校验并持久化仅底牌/仅手牌开局触发方式，拒绝非字符串、已移除旧值或未知模式。"""
        self.store.update_setting("opening_trigger", "hand_only")
        self.assertEqual(self.store.current.opening_trigger, "hand_only")
        self.assertEqual(read_config(str(self.path))["opening_trigger"], "hand_only")
        self.store.update_setting("opening_trigger", "bottom_only")
        self.assertEqual(self.store.current.opening_trigger, "bottom_only")
        for bad, error in (("invalid", ValueError), ("bottom_or_hand", ValueError),
                           ("", ValueError), (True, TypeError), (1, TypeError)):
            with self.subTest(bad=bad), self.assertRaises(error):
                self.store.update_setting("opening_trigger", bad)

    def test_auto_layout_saves_without_any_region_coordinates(self) -> None:
        """自动模式仅保存窗口标题，进程快照仍能完整校验。"""
        self.store.save_window_layout("Auto", "Game", {}, mode="auto")
        saved = read_config(str(self.path))["window_layouts"]["Auto"]
        self.assertEqual(saved, {"window_title": "Game", "layout": {}, "mode": "auto"})
        child = settings.create_runtime_store(self.store.runtime_snapshot())
        self.assertEqual(child.current.window_layouts["Auto"], saved)

    def test_layout_mode_is_validated(self) -> None:
        """自动模式不放松手动模式校验，且拒绝未知模式。"""
        for mode, error in (("other", ValueError), (True, TypeError), ("manual", ValueError)):
            with self.subTest(mode=mode), self.assertRaises(error):
                self.store.validate_layout({"window_title": "Game", "layout": {}, "mode": mode})

    def test_runtime_update_validates_whole_batch(self) -> None:
        """后续字段无效时不发布前面的有效修改。"""
        previous = self.store.current.frame_length
        with self.assertRaises(ValueError):
            self.store.apply_runtime_updates({"FRAME_LENGTH": 1, "BASE_DIR": "unexpected"})
        self.assertEqual(self.store.current.frame_length, previous)

    def test_layout_save_failure_is_visible_to_caller(self) -> None:
        """布局写入失败会抛异常，编辑器不会报告成功。"""
        existing = next(iter(self.store.current.window_layouts.values()))
        with patch("config.store.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.store.save_window_layout("new", "Window", existing["layout"])
        self.assertNotIn("new", self.store.current.window_layouts)

    def test_cpu_bundle_rejects_gpu_without_changing_saved_device(self) -> None:
        """CPU 发布版本拒绝 GPU 配置，持久化和运行时都不留下伪 GPU 选择。"""
        cpu_store = settings.create_file_store(
            str(self.path), default_config_path=str(self.path), cpu_only_build=True,
        )
        cpu_store.update_setting('device_choice', 'cpu')
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'CPU版'):
            cpu_store.update_setting('device_choice', 'cuda')
        with self.assertRaisesRegex(ValueError, 'CPU版'):
            cpu_store.apply_runtime_updates({'DEVICE_CHOICE': 'cuda'})
        self.assertEqual(cpu_store.current.device_choice, 'cpu')
        self.assertEqual(self.path.read_bytes(), before)

    def test_new_layout_roundtrip_and_delete(self) -> None:
        """保存完整布局后，删除它会选择仍存在的布局。"""
        existing = next(iter(self.store.current.window_layouts.values()))
        self.store.save_window_layout("new", "Window", existing["layout"])
        saved = read_config(str(self.path))
        self.assertEqual(saved["current_layout"], "new")
        self.assertEqual(self.store.current.window_layouts["new"]["window_title"], "Window")
        current, _ = self.store.delete_window_layout("new")
        self.assertIn(current, self.store.current.window_layouts)
        self.assertNotIn("new", self.store.current.window_layouts)

    def test_empty_config_file_falls_back_to_default_on_load(self) -> None:
        """空配置文件加载时回退内置默认配置，不返回 None 引发启动崩溃。"""
        self.path.write_text("", encoding="utf-8")
        with patch("builtins.print"):
            loaded_store = settings.create_file_store(str(self.path), default_config_path=str(self.path))
        self.assertIsInstance(loaded_store.current, AppConfig)
        self.assertTrue(loaded_store.current.window_layouts)

    def test_runtime_snapshot_skips_unused_corrupt_layout_but_keeps_selected_corrupt(self) -> None:
        """未选中的历史损坏布局不阻塞子进程快照应用，当前选中布局损坏仍明确报错。"""
        valid = {"window_title": "Auto", "mode": "auto", "layout": {}}
        broken = {"window_title": "", "mode": "manual", "layout": {}}
        ok_store = settings.create_memory_store(
            AppConfig(window_layouts={"好布局": valid, "坏旧布局": broken}, current_layout="好布局")
        )
        snap = ok_store.runtime_snapshot()
        self.assertEqual(list(snap["WINDOW_LAYOUTS"].keys()), ["好布局"])
        settings.create_runtime_store(snap)

        bad_store = settings.create_memory_store(
            AppConfig(window_layouts={"好布局": valid, "坏当前": broken}, current_layout="坏当前")
        )
        snap_bad = bad_store.runtime_snapshot()
        with self.assertRaises(ValueError):
            settings.create_runtime_store(snap_bad)

    def test_layout_persistence_reads_disk_only_once_per_operation(self) -> None:
        """保存、切换、删除布局每次仅读盘一次，消除二次重复读盘。"""
        existing = next(iter(self.store.current.window_layouts.values()))
        with patch("config.app_config.read_config", wraps=read_config) as spy_read:
            self.store.save_window_layout("单次读盘测试", "Game", existing["layout"])
            self.assertEqual(spy_read.call_count, 1)
            spy_read.reset_mock()
            self.store.save_current_layout("单次读盘测试")
            self.assertEqual(spy_read.call_count, 1)
            spy_read.reset_mock()
            self.store.delete_window_layout("单次读盘测试")
            self.assertEqual(spy_read.call_count, 1)

    def test_invalid_scalar_fields_on_startup_fallback_safely_without_crashing(self) -> None:
        """启动配置中存在非法标量字段时，逐项安全回退默认值而不崩溃，且不改写原文件。"""
        raw_text = (
            "frame_length: 0\n"
            "detect_interval_sec: -0.5\n"
            "panel_arrangement: invalid_mode\n"
            "layout_reference_limit: 99\n"
            "opening_trigger: bottom_or_hand\n"
            "device_choice: gpu\n"
        )
        self.path.write_text(raw_text, encoding="utf-8")
        with patch("builtins.print"):
            loaded = settings.create_file_store(str(self.path), default_config_path=str(self.path))
        cfg = loaded.current
        self.assertEqual(cfg.frame_length, 3)
        self.assertEqual(cfg.detect_interval_sec, 0.2)
        self.assertEqual(cfg.panel_arrangement, "vertical")
        self.assertEqual(cfg.layout_reference_limit, 10)
        self.assertEqual(cfg.opening_trigger, "hand_only")
        self.assertEqual(cfg.device_choice, "cuda")
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw_text)

    def test_write_config_creates_missing_parent_and_retries_transient_winerror(self) -> None:
        """保存配置时父目录缺失自动创建，遇 Windows 瞬态锁文件错误自动短重试成功。"""
        from config.store import write_config

        nested = self.directory / "new_subdir" / "config.yaml"
        write_config(str(nested), {"frame_length": 4})
        self.assertEqual(read_config(str(nested)), {"frame_length": 4})

        transient = PermissionError("sharing violation")
        transient.winerror = 32  # type: ignore[attr-defined]
        real_replace = __import__("os").replace
        calls = {"n": 0}

        def flaky_replace(src: str, dst: str) -> None:
            calls["n"] += 1
            if calls["n"] < 2:
                raise transient
            real_replace(src, dst)

        with patch("config.store.os.replace", side_effect=flaky_replace), patch("config.store.time.sleep"):
            write_config(str(nested), {"frame_length": 5})
        self.assertEqual(calls["n"], 2)
        self.assertEqual(read_config(str(nested)), {"frame_length": 5})


if __name__ == "__main__":
    unittest.main()
