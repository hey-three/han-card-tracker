"""保存手动布局的本机多张参考截图，与推理诊断材料和运行时布局配置独立。"""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from config import settings
from config.app_config import ConfigStore


def _validate_identity(layout_name: str, window_title: str) -> None:
    """验证参考图绑定的布局名称与目标标题。

    Args:
        layout_name: 已保存或即将保存的布局名称。
        window_title: 该截图对应的目标窗口标题。

    Raises:
        TypeError: 参数不是字符串。
        ValueError: 参数为空或只有空白。
    """
    for value in (layout_name, window_title):
        if not isinstance(value, str):
            raise TypeError('布局名称和窗口标题必须为字符串')
        if not value.strip():
            raise ValueError('布局名称和窗口标题不能为空')


def _validate_layout_name(layout_name: str) -> None:
    """验证布局名称为非空字符串。

    Args:
        layout_name: 布局名称。

    Raises:
        TypeError: 名称不是字符串。
        ValueError: 名称为空或只有空白。
    """
    if not isinstance(layout_name, str):
        raise TypeError('布局名称必须为字符串')
    if not layout_name.strip():
        raise ValueError('布局名称不能为空')


def _resolve_limit(max_count: int | None, config_store: ConfigStore | None = None) -> int:
    """解析并校验单个布局允许保留的参考图上限。

    Args:
        max_count: 可选上限；None 时读取配置管家的 ``layout_reference_limit``。
        config_store: 可选配置管家。

    Returns:
        大于等于 1 的整数上限。

    Raises:
        TypeError: 上限不是整数。
        ValueError: 上限小于 1。
    """
    store = config_store if config_store is not None else settings.get_store()
    limit = store.current.layout_reference_limit if max_count is None else max_count
    if type(limit) is not int:
        raise TypeError('参考图保留张数必须是整数')
    if limit < 1:
        raise ValueError('参考图保留张数必须大于等于 1')
    return limit


def _preview_root(config_store: ConfigStore | None = None) -> Path:
    """返回本机参考图缓存根目录。

    Args:
        config_store: 可选配置管家；优先使用其绑定配置文件所在目录。

    Returns:
        位于配置文件同级的 ``layout_previews`` 目录路径。
    """
    store = config_store if config_store is not None else settings.get_store()
    base_path = store.config_path or settings.CONFIG_PATH
    return Path(base_path).resolve().parent / 'layout_previews'


def _layout_digest(layout_name: str) -> str:
    """将已验证的布局名称映射为安全文件名哈希。

    Args:
        layout_name: 非空布局名称。

    Returns:
        SHA-256 十六进制摘要。
    """
    return hashlib.sha256(layout_name.encode('utf-8')).hexdigest()


def _reference_dir(layout_name: str, config_store: ConfigStore | None = None) -> Path:
    """返回指定布局的多张参考图目录路径。

    Args:
        layout_name: 已经验证的非空布局名称。
        config_store: 可选配置管家。

    Returns:
        该布局专属的参考图目录路径。
    """
    return _preview_root(config_store) / _layout_digest(layout_name)


def _legacy_reference_path(layout_name: str, config_store: ConfigStore | None = None) -> Path:
    """返回旧版本单张参考图的 PNG 路径，用于平滑兼容。

    Args:
        layout_name: 已经验证的非空布局名称。
        config_store: 可选配置管家。

    Returns:
        旧版单张 PNG 路径。
    """
    return _preview_root(config_store) / f'{_layout_digest(layout_name)}.png'


def _read_reference_file(path: Path, layout_name: str, window_title: str) -> Image.Image | None:
    """读取单张参考图并核对内嵌身份信息。

    Args:
        path: PNG 文件路径。
        layout_name: 期望的布局名称。
        window_title: 期望的目标窗口标题。

    Returns:
        身份匹配时返回独立的 RGB 图像，不匹配返回 None。

    Raises:
        ValueError: 文件不是合法 PNG 或元数据损坏。
        OSError: 图像损坏或无法读取。
    """
    with Image.open(path) as image:
        metadata = image.info.get('han-layout-reference')
        if image.format != 'PNG' or not isinstance(metadata, str):
            raise ValueError('布局参考图格式或元数据无效')
        identity = json.loads(metadata)
        if not isinstance(identity, dict) or identity.get('schema') != 'han-layout-reference/v1':
            raise ValueError('布局参考图元数据损坏')
        if identity.get('layout_name') != layout_name or identity.get('window_title') != window_title:
            return None
        return image.convert('RGB')


def _replace_with_retry(source: Path, target: Path) -> None:
    """原子替换参考图，遇到 Windows 杀软或索引短暂占用时有界重试。

    Args:
        source: 已完整写入的临时 PNG 文件路径。
        target: 目标参考图文件路径。

    Raises:
        OSError: 非 Windows 短暂占用错误，或重试耗尽后仍无法替换。
    """
    delays = (0.02, 0.05, 0.1, 0.2, 0.4)
    for attempt in range(len(delays) + 1):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == len(delays):
                raise
            time.sleep(delays[attempt])


def _write_reference_file(target: Path, layout_name: str, window_title: str, image: Image.Image) -> None:
    """将单张参考图及身份元数据原子写入指定路径。

    Args:
        target: 目标 PNG 路径。
        layout_name: 布局名称。
        window_title: 截图目标窗口标题。
        image: 原始参考截图。

    Raises:
        TypeError: image 不是 PIL 图像。
        ValueError: 图像尺寸无效。
        OSError: 写入或替换失败，且不保留临时文件。
    """
    if not isinstance(image, Image.Image):
        raise TypeError('参考截图必须为PIL图像')
    if min(image.size) <= 0:
        raise ValueError('参考截图尺寸必须为正')
    target.parent.mkdir(parents=True, exist_ok=True)
    metadata = PngInfo()
    metadata.add_text('han-layout-reference', json.dumps({
        'schema': 'han-layout-reference/v1',
        'layout_name': layout_name,
        'window_title': window_title,
    }, ensure_ascii=True))
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, prefix=target.stem + '-', suffix='.tmp', delete=False,
        ) as handle:
            temporary = Path(handle.name)
        image.save(temporary, format='PNG', pnginfo=metadata)
        _replace_with_retry(temporary, target)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _list_sorted_pngs(directory: Path) -> list[Path]:
    """按拍摄顺序返回目录内所有 PNG 文件路径。

    Args:
        directory: 单个布局的参考图目录。

    Returns:
        按文件名升序排列的 PNG 路径列表。
    """
    if not directory.is_dir():
        return []
    return sorted(
        (path for path in directory.iterdir() if path.is_file() and path.suffix.lower() == '.png'),
        key=lambda item: item.name,
    )


def _next_sequence_number(paths: Sequence[Path]) -> int:
    """根据已有编号文件计算下一张参考图序号。

    Args:
        paths: 目录内现有的 PNG 路径列表。

    Returns:
        严格大于现有数字编号的递增序号。
    """
    highest = 0
    for path in paths:
        if path.stem.isdigit():
            highest = max(highest, int(path.stem))
    return highest + 1


def _matches_identity(path: Path, layout_name: str, window_title: str) -> bool:
    """判断已有缓存文件是否属于同一布局与窗口。

    Args:
        path: 待检查的 PNG 文件。
        layout_name: 布局名称。
        window_title: 窗口标题。

    Returns:
        元数据有效且名称与窗口标题完全一致时为 True。
    """
    try:
        with Image.open(path) as image:
            metadata = image.info.get('han-layout-reference')
            if image.format != 'PNG' or not isinstance(metadata, str):
                return False
            identity = json.loads(metadata)
            return (
                isinstance(identity, dict)
                and identity.get('schema') == 'han-layout-reference/v1'
                and identity.get('layout_name') == layout_name
                and identity.get('window_title') == window_title
            )
    except (OSError, ValueError):
        return False


def load_reference_images(
    layout_name: str,
    window_title: str,
    max_count: int | None = None,
    *,
    config_store: ConfigStore | None = None,
) -> list[Image.Image]:
    """按拍摄先后顺序读取指定布局及窗口的全部可用参考图（兼容旧版单张缓存）。

    Args:
        layout_name: 布局名称。
        window_title: 布局当前保存的窗口标题。
        max_count: 最多返回的最新张数；None 时使用配置管家的 ``layout_reference_limit``。
        config_store: 可选配置管家。

    Returns:
        按从早到晚排序的独立 RGB 图像列表；无匹配缓存时返回空列表。

    Raises:
        TypeError: 参数类型错误。
        ValueError: 身份为空、上限非法或缓存元数据损坏。
        OSError: 缓存图像损坏或无法读取。
    """
    _validate_identity(layout_name, window_title)
    limit = _resolve_limit(max_count, config_store)
    directory = _reference_dir(layout_name, config_store)
    files = _list_sorted_pngs(directory)
    images: list[Image.Image] = []
    if files:
        for file_path in reversed(files):
            loaded = _read_reference_file(file_path, layout_name, window_title)
            if loaded is not None:
                images.append(loaded)
                if len(images) >= limit:
                    break
        images.reverse()
        return images

    legacy = _legacy_reference_path(layout_name, config_store)
    if legacy.is_file():
        loaded = _read_reference_file(legacy, layout_name, window_title)
        if loaded is not None:
            return [loaded]
    return []


def load_reference_image(
    layout_name: str,
    window_title: str,
    *,
    config_store: ConfigStore | None = None,
) -> Image.Image | None:
    """读取对应布局及窗口的最新一张原始参考图，兼容既有单图调用方。

    Args:
        layout_name: 布局名称。
        window_title: 布局当前保存的窗口标题。
        config_store: 可选配置管家。

    Returns:
        最新的独立 RGB 图像；没有缓存或目标标题不匹配时为 None。

    Raises:
        TypeError: 身份参数类型错误。
        ValueError: 身份为空或缓存元数据损坏。
        OSError: 缓存图像损坏或无法读取。
    """
    images = load_reference_images(layout_name, window_title, max_count=1, config_store=config_store)
    return images[-1] if images else None


def append_reference_image(
    layout_name: str,
    window_title: str,
    image: Image.Image,
    max_count: int | None = None,
    *,
    config_store: ConfigStore | None = None,
) -> None:
    """向指定布局追加一张参考图，超过上限时删除最早的一张；换窗口时清理旧窗口图片。

    Args:
        layout_name: 布局名称。
        window_title: 实际截图目标标题。
        image: 原始参考截图，不包含编辑器叠加的五区边框。
        max_count: 最多保留张数；None 时使用配置管家的 ``layout_reference_limit``。
        config_store: 可选配置管家。

    Raises:
        TypeError: 参数类型错误。
        ValueError: 参数无效或图片尺寸非法。
        OSError: 写入失败；已有有效缓存保持不变。
    """
    _validate_identity(layout_name, window_title)
    limit = _resolve_limit(max_count, config_store)
    directory = _reference_dir(layout_name, config_store)
    legacy = _legacy_reference_path(layout_name, config_store)

    existing_files = _list_sorted_pngs(directory)
    migrated_legacy: Image.Image | None = None
    if not existing_files and legacy.is_file():
        try:
            migrated_legacy = _read_reference_file(legacy, layout_name, window_title)
        except (OSError, ValueError):
            migrated_legacy = None

    matching = [path for path in existing_files if _matches_identity(path, layout_name, window_title)]
    mismatched = [path for path in existing_files if path not in matching]
    next_seq = _next_sequence_number(existing_files)

    written_paths: list[Path] = []
    try:
        if migrated_legacy is not None and limit > 1:
            migrated_target = directory / f'{next_seq:06d}.png'
            _write_reference_file(migrated_target, layout_name, window_title, migrated_legacy)
            written_paths.append(migrated_target)
            matching.append(migrated_target)
            next_seq += 1

        new_target = directory / f'{next_seq:06d}.png'
        _write_reference_file(new_target, layout_name, window_title, image)
        written_paths.append(new_target)
        matching.append(new_target)
    except Exception:
        for path in written_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    # 新图写入成功后，再移除换窗残留、旧版单张及超出上限的最早文件。
    overflow = matching[:-limit] if len(matching) > limit else []
    for stale in (*mismatched, *overflow):
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass
    if legacy.is_file():
        try:
            legacy.unlink(missing_ok=True)
        except OSError:
            pass


def save_reference_images(
    layout_name: str,
    window_title: str,
    images: Sequence[Image.Image],
    max_count: int | None = None,
    *,
    config_store: ConfigStore | None = None,
) -> None:
    """用给定参考图序列原子更新一个布局的本机缓存，最多保留最新上限张数。

    Args:
        layout_name: 布局名称。
        window_title: 目标窗口标题。
        images: 按从早到晚排序的原始截图序列。
        max_count: 最多保留张数；None 时使用配置管家的 ``layout_reference_limit``。
        config_store: 可选配置管家。

    Raises:
        TypeError: 参数类型错误。
        ValueError: 身份无效、序列为空或包含非法图片。
        OSError: 写入失败；已有缓存文件保持不变。
    """
    _validate_identity(layout_name, window_title)
    limit = _resolve_limit(max_count, config_store)
    if not images:
        raise ValueError('参考截图列表不能为空')
    selected = list(images)[-limit:]
    directory = _reference_dir(layout_name, config_store)
    legacy = _legacy_reference_path(layout_name, config_store)
    existing_files = _list_sorted_pngs(directory)
    next_seq = _next_sequence_number(existing_files)

    written_paths: list[Path] = []
    try:
        for offset, image in enumerate(selected):
            target = directory / f'{next_seq + offset:06d}.png'
            _write_reference_file(target, layout_name, window_title, image)
            written_paths.append(target)
    except Exception:
        for path in written_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    for stale in existing_files:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass
    if legacy.is_file():
        try:
            legacy.unlink(missing_ok=True)
        except OSError:
            pass


def save_reference_image(
    layout_name: str,
    window_title: str,
    image: Image.Image,
    *,
    config_store: ConfigStore | None = None,
) -> None:
    """保存单张参考图的兼容入口，按当前配置上限追加并自动淘汰最早旧图。

    Args:
        layout_name: 布局名称。
        window_title: 实际截图目标标题。
        image: 原始参考截图，不包含编辑器叠加的五区边框。
        config_store: 可选配置管家。

    Raises:
        TypeError: 身份参数或图片类型错误。
        ValueError: 身份为空或图片尺寸无效。
        OSError: 创建目录、编码或替换文件失败；已有文件保持不变。
    """
    append_reference_image(layout_name, window_title, image, config_store=config_store)


def prune_all_reference_images(max_count: int, *, config_store: ConfigStore | None = None) -> None:
    """按新的张数上限裁剪本机所有布局的参考图目录，仅删除最早的超额文件。

    Args:
        max_count: 新的单布局最多保留张数。
        config_store: 可选配置管家。

    Raises:
        TypeError: max_count 不是整数。
        ValueError: max_count 小于 1。
    """
    limit = _resolve_limit(max_count, config_store)
    root = _preview_root(config_store)
    if not root.is_dir():
        return
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        files = _list_sorted_pngs(entry)
        for stale in files[:-limit]:
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass


def delete_reference_images(layout_name: str, *, config_store: ConfigStore | None = None) -> None:
    """删除指定布局关联的全部本机参考图缓存。

    Args:
        layout_name: 已删除的布局名称。
        config_store: 可选配置管家。

    Raises:
        TypeError: 名称不是字符串。
        ValueError: 名称为空。
    """
    _validate_layout_name(layout_name)
    directory = _reference_dir(layout_name, config_store)
    if directory.is_dir():
        shutil.rmtree(directory, ignore_errors=True)
    legacy = _legacy_reference_path(layout_name, config_store)
    if legacy.is_file():
        try:
            legacy.unlink(missing_ok=True)
        except OSError:
            pass
