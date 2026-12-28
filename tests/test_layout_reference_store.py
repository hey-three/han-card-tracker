"""本机多张布局参考图的隔离存储、FIFO淘汰、身份校验、兼容旧单张与原子写入测试。"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo
import json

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
    """仅使用工作区临时目录和合成图，不访问个人参考截图。"""

    def setUp(self) -> None:
        """将参考图存储定位到当前测试独立的临时配置目录。"""
        directory = self.enterContext(tempfile.TemporaryDirectory(dir='tests/.tmp'))
        self.directory = Path(directory)
        self.enterContext(patch.object(settings, 'CONFIG_PATH', str(self.directory / 'config.yaml')))
        self.enterContext(patch.object(settings, 'LAYOUT_REFERENCE_LIMIT', 5))

    def test_reference_images_are_isolated_and_keep_fifo_within_limit(self) -> None:
        """含路径符号的名称安全隔离；未满上限全部保留，超过上限自动删除最早一张。"""
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255)]
        for color in colors:
            append_reference_image('../布局甲', 'Game', Image.new('RGB', (30, 20), color), max_count=5)
        append_reference_image('布局乙', 'Game', Image.new('RGB', (40, 25), (10, 20, 30)), max_count=5)

        first_list = load_reference_images('../布局甲', 'Game')
        second_list = load_reference_images('布局乙', 'Game')
        self.assertEqual(len(first_list), 5)
        self.assertEqual([img.getpixel((0, 0)) for img in first_list], colors[1:])
        self.assertEqual(len(second_list), 1)
        self.assertEqual(second_list[0].size, (40, 25))
        latest = load_reference_image('../布局甲', 'Game')
        assert latest is not None
        self.assertEqual(latest.getpixel((0, 0)), colors[-1])

    def test_missing_or_mismatched_target_does_not_load_another_image(self) -> None:
        """缺少缓存或窗口标题变化时不错误加载旧窗口画面，换窗追加后清理旧窗图。"""
        self.assertIsNone(load_reference_image('甲', 'Game'))
        self.assertEqual(load_reference_images('甲', 'Game'), [])
        save_reference_image('甲', 'Game', Image.new('RGB', (30, 20), (1, 2, 3)))
        self.assertIsNone(load_reference_image('甲', 'Other'))
        append_reference_image('甲', 'Other', Image.new('RGB', (50, 40), (4, 5, 6)))
        self.assertEqual(load_reference_images('甲', 'Game'), [])
        loaded = load_reference_images('甲', 'Other')
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].size, (50, 40))

    def test_failed_replace_keeps_old_reference_and_removes_temporary_file(self) -> None:
        """最终替换失败时保留已有可用图，不留下半张PNG或临时文件。"""
        save_reference_image('甲', 'Game', Image.new('RGB', (30, 20), 'red'))
        with patch('utils.layout_editor.reference_store.os.replace', side_effect=OSError('read only')):
            with self.assertRaises(OSError):
                save_reference_image('甲', 'Game', Image.new('RGB', (60, 35), 'blue'))
        images = load_reference_images('甲', 'Game')
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].size, (30, 20))
        self.assertEqual(images[0].getpixel((0, 0)), (255, 0, 0))
        layout_dir = next((self.directory / 'layout_previews').iterdir())
        self.assertEqual(len(list(layout_dir.iterdir())), 1)

    def test_corrupted_cache_is_reported(self) -> None:
        """损坏图片可定位为读取错误，调用方可以提示用户重新截图。"""
        save_reference_image('甲', 'Game', Image.new('RGB', (30, 20)))
        target = next((self.directory / 'layout_previews').rglob('*.png'))
        target.write_bytes(b'not an image')
        with self.assertRaises(OSError):
            load_reference_images('甲', 'Game')

    def test_legacy_single_png_is_loaded_and_migrated_on_append(self) -> None:
        """兼容读取旧版单张缓存文件，追加新图时保留旧图并迁移到多图目录。"""
        legacy = _legacy_reference_path('旧布局')
        legacy.parent.mkdir(parents=True, exist_ok=True)
        info = PngInfo()
        info.add_text('han-layout-reference', json.dumps({
            'schema': 'han-layout-reference/v1', 'layout_name': '旧布局', 'window_title': 'Game',
        }))
        Image.new('RGB', (30, 20), (11, 22, 33)).save(legacy, format='PNG', pnginfo=info)

        loaded = load_reference_images('旧布局', 'Game')
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].getpixel((0, 0)), (11, 22, 33))

        append_reference_image('旧布局', 'Game', Image.new('RGB', (30, 20), (44, 55, 66)))
        self.assertFalse(legacy.exists())
        migrated = load_reference_images('旧布局', 'Game')
        self.assertEqual([img.getpixel((0, 0)) for img in migrated], [(11, 22, 33), (44, 55, 66)])

    def test_prune_and_delete_manage_multi_reference_cache(self) -> None:
        """下调保留上限时按最早顺序裁剪，删除布局时一并清理参考图目录。"""
        imgs = [Image.new('RGB', (20, 20), (i * 20, 0, 0)) for i in range(8)]
        save_reference_images('甲', 'Game', imgs, max_count=8)
        self.assertEqual(len(load_reference_images('甲', 'Game', max_count=10)), 8)
        prune_all_reference_images(5)
        kept = load_reference_images('甲', 'Game', max_count=10)
        self.assertEqual(len(kept), 5)
        self.assertEqual([img.getpixel((0, 0))[0] for img in kept], [60, 80, 100, 120, 140])
        delete_reference_images('甲')
        self.assertEqual(load_reference_images('甲', 'Game'), [])
