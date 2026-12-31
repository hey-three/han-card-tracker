# -*- coding: utf-8 -*-
"""首次启动及旧模型目录移除后的默认选择回归，不加载真实权重。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from config import settings
from config.paths import resolve_model_path, select_startup_model


class StartupModelTests(unittest.TestCase):
    """仅在 tests/.tmp 建立模型占位文件，验证路径与主/子进程快照一致。"""

    def setUp(self) -> None:
        """建立独立权重目录，保留用户配置与真实权重原样。"""
        directory = tempfile.TemporaryDirectory(dir='tests/.tmp')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.weights = self.root / 'yolo' / 'weights'
        self.weights.mkdir(parents=True)

    def add_model(self, name: str) -> str:
        """建立仅用于目录发现的权重占位文件。

        Args:
            name: 模型子目录名。

        Returns:
            建立的模型名。
        """
        folder = self.weights / name
        folder.mkdir()
        (folder / 'best.pt').touch()
        return name

    def test_existing_choice_is_kept_even_when_another_sorts_first(self) -> None:
        """已有有效选择保持原样，不因新增更靠前的目录切模型。"""
        self.add_model('a_model')
        self.add_model('z_model')
        self.assertEqual(select_startup_model('z_model', str(self.weights)), 'z_model')

    def test_missing_or_unset_choice_uses_first_directory_with_weight(self) -> None:
        """旧目录移除或 best.pt 缺失，与未选模型一样回退首个有效目录。"""
        self.add_model('z_model')
        self.add_model('b_model')
        (self.weights / 'a_incomplete').mkdir()
        (self.weights / 'a_file').touch()
        for choice in ('deleted', 'a_incomplete', '', None):
            with self.subTest(choice=choice), patch('builtins.print'):
                self.assertEqual(select_startup_model(choice, str(self.weights)), 'b_model')

    def test_no_weights_does_not_invent_a_working_model(self) -> None:
        """无权重时保留明确失败路径，不把空目录当成加载成功。"""
        self.assertEqual(select_startup_model('deleted', str(self.weights)), 'deleted')
        self.assertEqual(select_startup_model(None, str(self.weights)), '')
        self.assertFalse(Path(resolve_model_path(select_startup_model('deleted', str(self.weights)), str(self.weights))).exists())
        self.assertEqual(select_startup_model('deleted', str(self.root / 'absent')), 'deleted')

    def test_invalid_name_type_is_not_silently_defaulted(self) -> None:
        """损坏的名称类型仍明确报错。"""
        for value in (True, 123, []):
            with self.subTest(value=value), self.assertRaises(TypeError):
                select_startup_model(value, str(self.weights))  # type: ignore[arg-type]

    def test_actual_startup_publishes_same_model_name_path_and_snapshot(self) -> None:
        """通过隔离 ConfigStore 加载，确认 UI 和子进程快照使用实际回退名且不写盘。"""
        self.add_model('z_model')
        self.add_model('a_model')
        config_dir = self.root / 'config'
        config_dir.mkdir()
        config_file = config_dir / 'config.yaml'
        original = b'yolo_model_name: deleted\ncustom_key: retained\n'
        config_file.write_bytes(original)
        with patch('builtins.print'):
            store = settings.create_file_store(
                str(config_file),
                default_config_path=str(config_file),
                weights_dir=str(self.weights),
            )
        self.assertEqual(store.current.yolo_model_name, 'a_model')
        self.assertEqual(store.current.yolo_model_path, str(self.weights / 'a_model' / 'best.pt'))
        self.assertEqual(store.runtime_snapshot()['YOLO_MODEL_NAME'], 'a_model')
        self.assertEqual(config_file.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
