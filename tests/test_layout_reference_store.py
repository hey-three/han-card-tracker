# -*- coding: utf-8 -*-
"""本机多张布局参考图的隔离存储、FIFO 淘汰、身份校验、兼容旧单张与原子写入测试。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from config import settings
from utils.layout_editor.reference_store import (
    _legacy_reference_path,
    append_reference_image,
    delete_reference_images,
    load_reference_image,
    load_reference_images,
    prune_all_reference_images,
    save_reference_image,
    save_reference_images,
)


class LayoutReferenceStoreTests(unittest.TestCase):
    """使用隔离 ConfigStore 与工作区临时目录，不访问个人参考截图。"""

    def setUp(self) -> None:
        """创建指向独立临时配置目录的 ConfigStore。"""
        directory = self.enterContext(tempfile.TemporaryDirectory(dir='tests/.tmp'))
        self.directory = Path(directory)
        cfg_file = self.directory / 'config.yaml'
        cfg_file.write_text('layout_reference_limit: 5\n', encoding='utf-8')
        self.store = settings.create_file_store(str(cfg_file), default_config_path=str(cfg_file))

    def test_reference_images_are_isolated_and_keep_fifo_within_limit(self) -> None:
        """含路径符号的名称安全隔离；未满上限全部保留，超过上限自动删除最早一张。"""
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255)]
        for color in colors:
            append_reference_image('../布局甲', 'Game', Image.new('RGB', (30, 20), color), max_count=5, config_store=self.store)
        append_reference_image('布局乙', 'Game', Image.new('RGB', (40, 25), (10, 20, 30)), max_count=5, config_store=self.store)

        first_list = load_reference_images('../布局甲', 'Game', config_store=self.store)
        second_list = load_reference_images('布局乙', 'Game', config_store=self.store)
        self.assertEqual(len(first_list), 5)
        self.assertEqual([img.getpixel((0, 0)) for img in first_list], colors[1:])
        self.assertEqual(len(second_list), 1)
        self.assertEqual(second_list[0].size, (40, 25))
        latest = load_reference_image('../布局甲', 'Game', config_store=self.store)
        assert latest is not None
        self.assertEqual(latest.getpixel((0, 0)), colors[-1])

    def test_missing_or_mismatched_target_does_not_load_another_image(self) -> None:
        """缺少缓存或窗口标题变化时不错误加载旧窗口画面，换窗追加后清理旧窗图。"""
        self.assertIsNone(load_reference_image('甲', 'Game', config_store=self.store))
        self.assertEqual(load_reference_images('甲', 'Game', config_store=self.store), [])
        save_reference_image('甲', 'Game', Image.new('RGB', (30, 20), (1, 2, 3)), config_store=self.store)
        self.assertIsNone(load_reference_image('甲', 'Other', config_store=self.store))
        append_reference_image('甲', 'Other', Image.new('RGB', (50, 40), (4, 5, 6)), config_store=self.store)
        self.assertEqual(load_reference_images('甲', 'Game', config_store=self.store), [])
        loaded = load_reference_images('甲', 'Other', config_store=self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].size, (50, 40))

    def test_failed_replace_keeps_old_reference_and_removes_temporary_file(self) -> None:
        """最终替换失败时保留已有可用图，不留下半张 PNG 或临时文件。"""
        save_reference_image('甲', 'Game', Image.new('RGB', (30, 20), 'red'), config_store=self.store)
        with patch('utils.layout_editor.reference_store.os.replace', side_effect=OSError('read only')):
            with self.assertRaises(OSError):
                save_reference_image('甲', 'Game', Image.new('RGB', (60, 35), 'blue'), config_store=self.store)
        images = load_reference_images('甲', 'Game', config_store=self.store)
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].size, (30, 20))
        self.assertEqual(images[0].getpixel((0, 0)), (255, 0, 0))
        layout_dir = next((self.directory / 'layout_previews').iterdir())
        self.assertEqual(len(list(layout_dir.iterdir())), 1)

    def test_corrupted_cache_is_reported(self) -> None:
        """损坏图片可定位为读取错误，调用方可以提示用户重新截图。"""
        save_reference_image('甲', 'Game', Image.new('RGB', (30, 20)), config_store=self.store)
        target = next((self.directory / 'layout_previews').rglob('*.png'))
        target.write_bytes(b'not an image')
        with self.assertRaises(OSError):
            load_reference_images('甲', 'Game', config_store=self.store)

    def test_legacy_single_png_is_loaded_and_migrated_on_append(self) -> None:
        """兼容读取旧版单张缓存文件，追加新图时保留旧图并迁移到多图目录。"""
        legacy = _legacy_reference_path('旧布局', self.store)
        legacy.parent.mkdir(parents=True, exist_ok=True)
        info = PngInfo()
        info.add_text('han-layout-reference', json.dumps({
            'schema': 'han-layout-reference/v1', 'layout_name': '旧布局', 'window_title': 'Game',
        }))
        Image.new('RGB', (30, 20), (11, 22, 33)).save(legacy, format='PNG', pnginfo=info)

        loaded = load_reference_images('旧布局', 'Game', config_store=self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].getpixel((0, 0)), (11, 22, 33))

        append_reference_image('旧布局', 'Game', Image.new('RGB', (30, 20), (44, 55, 66)), config_store=self.store)
        self.assertFalse(legacy.exists())
        migrated = load_reference_images('旧布局', 'Game', config_store=self.store)
        self.assertEqual([img.getpixel((0, 0)) for img in migrated], [(11, 22, 33), (44, 55, 66)])

    def test_prune_and_delete_manage_multi_reference_cache(self) -> None:
        """下调保留上限时按最早顺序裁剪，删除布局时一并清理参考图目录。"""
        imgs = [Image.new('RGB', (20, 20), (i * 20, 0, 0)) for i in range(8)]
        save_reference_images('甲', 'Game', imgs, max_count=8, config_store=self.store)
        self.assertEqual(len(load_reference_images('甲', 'Game', max_count=10, config_store=self.store)), 8)
        prune_all_reference_images(5, config_store=self.store)
        kept = load_reference_images('甲', 'Game', max_count=10, config_store=self.store)
        self.assertEqual(len(kept), 5)
        self.assertEqual([img.getpixel((0, 0))[0] for img in kept], [60, 80, 100, 120, 140])
        delete_reference_images('甲', config_store=self.store)
        self.assertEqual(load_reference_images('甲', 'Game', config_store=self.store), [])

    def test_transient_windows_lock_retries_replace_and_succeeds(self) -> None:
        """Windows 杀软短暂占用参考图文件时自动重试替换并成功保存。"""
        import os

        real_replace = os.replace
        remaining = {'count': 2}

        def flaky_replace(src, dst) -> None:
            if remaining['count'] > 0:
                remaining['count'] -= 1
                err = PermissionError('locked by scanner')
                err.winerror = 32
                raise err
            real_replace(src, dst)

        with patch('utils.layout_editor.reference_store.os.replace', side_effect=flaky_replace), \
                patch('utils.layout_editor.reference_store.time.sleep') as sleep:
            save_reference_image('甲', 'Game', Image.new('RGB', (30, 20), (7, 8, 9)), config_store=self.store)
        self.assertEqual(sleep.call_count, 2)
        loaded = load_reference_images('甲', 'Game', config_store=self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].getpixel((0, 0)), (7, 8, 9))

    def test_load_reference_image_and_limited_load_decode_only_tail_files(self) -> None:
        """仅取最新 1 张或小于总数的张数时，只倒序解码尾部必需文件，不白解码多余旧图。"""
        from utils.layout_editor import reference_store

        imgs = [Image.new('RGB', (20, 20), (i * 25, 0, 0)) for i in range(6)]
        save_reference_images('甲', 'Game', imgs, max_count=6, config_store=self.store)

        real_read = reference_store._read_reference_file
        with patch.object(reference_store, '_read_reference_file', wraps=real_read) as spy:
            latest = load_reference_image('甲', 'Game', config_store=self.store)
        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual(latest.getpixel((0, 0)), (125, 0, 0))
        self.assertEqual(spy.call_count, 1)

        with patch.object(reference_store, '_read_reference_file', wraps=real_read) as spy2:
            tail_two = load_reference_images('甲', 'Game', max_count=2, config_store=self.store)
        self.assertEqual([img.getpixel((0, 0))[0] for img in tail_two], [100, 125])
        self.assertEqual(spy2.call_count, 2)
