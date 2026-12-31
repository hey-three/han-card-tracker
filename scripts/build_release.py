"""在项目内创建Windows CPU或CPU/GPU发布目录及可复核的压缩包。"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.version import APP_VERSION_TAG


def digest(path: Path) -> str:
    """流式计算文件摘要。

    Args:
        path: 待读取文件。
    Returns:
        SHA-256十六进制值。
    """
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            result.update(block)
    return result.hexdigest()


def prepare_inputs(directory: Path) -> list[dict[str, object]]:
    """复制发布资源，生成独立默认配置，不读取或修改个人配置。

    Args:
        directory: 当前版本及类型专属暂存目录。
    Returns:
        打包模型文件的相对路径和摘要。
    Raises:
        ValueError: 没有可发布模型，或模型缺少尺寸配置。
    """
    models = sorted((ROOT/'yolo/weights').glob('*/best.pt'))
    if not models:
        raise ValueError('没有可发布的best.pt')
    for name in ('config/games', 'ui/theme', 'images', 'yolo/weights'):
        (directory/name).mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT/'images/QR.png', directory/'images/QR.png')
    shutil.copy2(ROOT/'ui/theme/ui.qss', directory/'ui/theme/ui.qss')
    shutil.copy2(ROOT/'config/games/doudizhu.yaml', directory/'config/games/doudizhu.yaml')
    from utils.layout_editor.coord import DEFAULT_MANUAL_LAYOUT_TEMPLATE
    default_manual = {k: list(v) for k, v in DEFAULT_MANUAL_LAYOUT_TEMPLATE.items()}
    config = {'device_choice': 'cpu', 'yolo_model_name': models[0].parent.name,
              'current_layout': '请新建布局', 'last_layouts': {'manual': '请新建布局'},
              'window_layouts': {'请新建布局': {'mode': 'manual', 'layout': default_manual,
                                            'window_title': '请在设置中选择游戏窗口'}},
              'always_on_top': True, 'panel_arrangement': 'horizontal',
              'yolo_confidence_threshold': 0.55, 'packed_inference': True,
              'skip_launcher': False,
              'frame_length': 3, 'detect_interval_sec': .25,
              'full_diagnostics': False, 'show_current_screenshot': False, 'debug_mode': False,
              'show_timing': True, 'show_layout_status': True, 'diagnostic_disk_gib': 1.0}
    (directory/'config/config.yaml').write_text(yaml.safe_dump(config, allow_unicode=True), encoding='utf-8')
    recorded = []
    for weight in models:
        target = directory/'yolo/weights'/weight.parent.name
        target.mkdir(exist_ok=True)
        if not (weight.parent/'model_config.yaml').is_file():
            raise ValueError(f'{weight.parent}缺少model_config.yaml')
        for name in ('best.pt', 'model_config.yaml'):
            source = weight.parent/name
            if source.is_file():
                shutil.copy2(source, target/name)
                recorded.append({'file': str(source.relative_to(ROOT)), 'sha256': digest(source)})
    return recorded


def _collect_release_files(bundle: Path) -> list[Path]:
    """收集可发布的干净文件，过滤验收产生的个人配置、日志和机器缓存。

    Args:
        bundle: 含 EXE 及 _internal 的构建目录。

    Returns:
        按路径排序的干净发布文件列表。
    """
    return [
        path for path in sorted(bundle.rglob('*')) if path.is_file()
        and path.relative_to(bundle).parts[0] not in ('config', 'logs', 'diagnostics', 'Ultralytics')
        and not (
            path.relative_to(bundle).parts[:3] == ('_internal', 'yolo', 'weights')
            and path.suffix in ('.onnx', '.engine')
        )
        and not path.name.endswith('.meta.json')
        and '.model-export-' not in str(path)
    ]


def _sync_bundle_docs_and_metadata(bundle: Path, flavor: str) -> None:
    """将说明文档与校验信息同步进构建目录，并校验源码未在构建后发生漂移。

    Args:
        bundle: 含 EXE 及 _internal 的构建目录。
        flavor: cpu 或 cpu-gpu。

    Raises:
        ValueError: 应用源码自构建后已改变。
    """
    for name in ('README.md', 'LICENSE', 'SUPPORT.md'):
        shutil.copy2(ROOT/name, bundle/name)
    shutil.copytree(ROOT/'docs', bundle/'docs', dirs_exist_ok=True)
    shutil.copytree(ROOT/'images', bundle/'images', dirs_exist_ok=True)
    (bundle/'启动说明.txt').write_text(
        '完整解压或安装后双击HanCardTracker.exe，请勿只复制单个EXE；7z包可用7-Zip解压。\n'
        'CPU版仅使用CPU；CPU-GPU版可在基本设置选择CPU或兼容CUDA的NVIDIA GPU。\n'
        '默认关闭完整诊断和预览，首次使用请在基本设置新建自己的游戏布局。\n'
        '模型在_internal/yolo/weights/；使用说明见docs/使用说明.md或设置→关于。\n', encoding='utf-8-sig')
    info_path = bundle/'build-info.json'
    info = json.loads(info_path.read_text(encoding='utf-8'))
    changed = subprocess.check_output(['git', 'diff', '--name-only', str(info['source_head']), 'HEAD',
        '--', 'main.py', 'core', 'ui', 'config', 'utils', 'scripts/packaging'], cwd=ROOT, text=True).strip()
    if changed:
        raise ValueError('应用源码自构建后已改变，须重建再封装：'+changed)
    info['release_source_head'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    info['source_models'] = info.pop('models', info.get('source_models', []))
    info['bundled_models'] = [
        {'file': path.relative_to(bundle).as_posix(), 'sha256': digest(path)}
        for path in sorted((bundle/'_internal/yolo/weights').glob('*/*'))
        if path.name in ('best.pt', 'model_config.yaml')]
    info['flavor'] = flavor
    info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')


def find_iscc(explicit: Path | None = None) -> Path:
    """查找本机 Inno Setup 6 编译器 ISCC.exe。

    Args:
        explicit: 可选的用户指定 ISCC.exe 路径。

    Returns:
        存在的 ISCC.exe 绝对路径。

    Raises:
        FileNotFoundError: 指定路径无效或未检测到 Inno Setup 6。
    """
    if explicit is not None:
        resolved = explicit.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f'指定的 ISCC.exe 不存在: {resolved}')
        return resolved
    found = shutil.which('ISCC') or shutil.which('iscc')
    if found:
        return Path(found).resolve()
    candidates = (
        Path(r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'),
        Path(r'C:\Program Files\Inno Setup 6\ISCC.exe'),
        Path(r'D:\tools\Inno Setup 6\ISCC.exe'),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError('未找到 Inno Setup 6 的 ISCC.exe，请安装 Inno Setup 6 或通过 --iscc 指定路径')


def build_installer(bundle: Path, version: str, flavor: str, iscc: Path | None = None) -> Path:
    """使用 Inno Setup 6 将干净发布目录打包为带安装向导的 Windows Setup.exe。

    Args:
        bundle: 含 EXE 及 _internal 的已构建目录。
        version: 发布版本标签（如 v0.5.2）。
        flavor: cpu 或 cpu-gpu。
        iscc: 可选的 ISCC.exe 路径。

    Returns:
        生成的安装向导 .exe 路径。

    Raises:
        FileNotFoundError: 未找到 ISCC.exe 或安装脚本。
        ValueError: 源码变更或安装包超过 GitHub 2 GiB 单资产限制。
        subprocess.CalledProcessError: Inno Setup 编译失败。
    """
    compiler = find_iscc(iscc)
    iss_path = ROOT/'scripts/packaging/han_tracker.iss'
    isl_path = ROOT/'scripts/packaging/ChineseSimplified.isl'
    if not iss_path.is_file():
        raise FileNotFoundError(f'缺少 Inno Setup 脚本: {iss_path}')
    for script_file in (iss_path, isl_path):
        if script_file.is_file() and not script_file.read_bytes().startswith(b'\xef\xbb\xbf'):
            raise ValueError(f'Inno Setup 中文脚本必须使用 UTF-8 BOM 编码以防乱码: {script_file}')
    _sync_bundle_docs_and_metadata(bundle, flavor)
    files = _collect_release_files(bundle)
    output_dir = bundle.parents[1]
    staging = output_dir/'installer-staging'
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        for path in files:
            target = staging/path.relative_to(bundle)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        label = 'CPU' if flavor == 'cpu' else 'CPU-GPU'
        base_name = f'HanCardTracker-{version}-Windows-{label}-Setup'
        app_version = version.lstrip('v')
        cmd = [
            str(compiler),
            f'/DAppVersion={app_version}',
            f'/DAppVersionTag={version}',
            f'/DFlavorLabel={label}',
            f'/DSourceDir={staging}',
            f'/DOutputDir={output_dir}',
            f'/DOutputBaseName={base_name}',
            str(iss_path),
        ]
        with (output_dir/'installer-build.log').open('w', encoding='utf-8') as log:
            subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    installer = output_dir/f'{base_name}.exe'
    if not installer.is_file():
        raise FileNotFoundError(f'未生成预期安装包: {installer}')
    if installer.stat().st_size >= 2*1024**3:
        raise ValueError('安装包达到2GiB，不能作为单个GitHub资产上传')
    print(json.dumps({'installer': str(installer), 'bytes': installer.stat().st_size,
                      'sha256': digest(installer)}, ensure_ascii=False), flush=True)
    return installer


def archive_bundle(bundle: Path, version: str, flavor: str, sevenzip: Path | None = None) -> Path:
    """压缩干净发布目录，排除验收产生的日志、用户配置及机器缓存。

    Args:
        bundle: 含EXE及_internal的已构建目录。
        version: 发布版本。
        flavor: cpu或cpu-gpu。
        sevenzip: GPU版使用的7zr或7z程序路径。
    Returns:
        可上传Release的ZIP或7z路径。
    Raises:
        ValueError: 压缩包超过GitHub单资产限制。
    """
    _sync_bundle_docs_and_metadata(bundle, flavor)
    label = 'CPU' if flavor == 'cpu' else 'CPU-GPU'
    suffix = '.zip' if flavor == 'cpu' else '.7z'
    archive = bundle.parents[1]/f'HanCardTracker-{version}-Windows-{label}{suffix}'
    prefix = f'HanCardTracker-{version}-{label}'
    files = _collect_release_files(bundle)
    if flavor == 'cpu':
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
            for path in files:
                relative = path.relative_to(bundle)
                zipped.write(path, f'{prefix}/{relative.as_posix()}')
    else:
        if sevenzip is None or not sevenzip.is_file():
            raise ValueError('CPU/GPU包需要--sevenzip指定官网7zr.exe或7z.exe')
        # 用明确文件清单避免把验收时生成的本机材料带入7z。
        listing = bundle.parents[1]/'7z-files.txt'
        listing.write_text('\n'.join(f'{bundle.name}/{p.relative_to(bundle).as_posix()}' for p in files)+'\n', encoding='utf-8')
        if archive.exists():
            archive.unlink()  # 只替换本版本专属的自动生成压缩包。
        with (bundle.parents[1]/'7z.log').open('w', encoding='utf-8') as log:
            subprocess.run([str(sevenzip.resolve()), 'a', '-t7z', '-mx=7', '-md=128m', '-mmt=4',
                            '-ms=256m', '-scsUTF-8', '-bsp0', str(archive), '@'+str(listing)],
                           cwd=bundle.parent, stdout=log, stderr=subprocess.STDOUT, check=True)
    if archive.stat().st_size >= 2*1024**3:
        raise ValueError('ZIP达到2GiB，不能作为单个GitHub资产上传')
    print(json.dumps({'archive': str(archive), 'bytes': archive.stat().st_size,
                      'sha256': digest(archive)}, ensure_ascii=False), flush=True)
    return archive


def main() -> None:
    """在当前Python环境构建对应版本；可单独重新生成验收后的压缩包。

    Raises:
        ValueError: 版本、环境类型或输出路径不匹配。
        subprocess.CalledProcessError: PyInstaller构建失败。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--flavor', choices=('cpu', 'cpu-gpu'), required=True)
    parser.add_argument('--version', default=APP_VERSION_TAG)
    parser.add_argument('--archive-only', action='store_true')
    parser.add_argument('--installer-only', action='store_true',
                        help='将已构建目录直接打包为带安装向导的 Setup.exe（需 Inno Setup 6）')
    parser.add_argument('--installer', action='store_true',
                        help='构建完成后同步生成带安装向导的 Setup.exe（需 Inno Setup 6）')
    parser.add_argument('--sevenzip', type=Path)
    parser.add_argument('--iscc', type=Path, help='可选，显式指定 Inno Setup 6 的 ISCC.exe 路径')
    args = parser.parse_args()
    if not re.fullmatch(r'v\d+\.\d+\.\d+', args.version):
        raise ValueError('版本须为v数字.数字.数字')
    output = (ROOT/'artifacts/packaging'/args.version/args.flavor).resolve()
    if not output.is_relative_to((ROOT/'artifacts/packaging').resolve()):
        raise ValueError('构建路径越界')
    output.mkdir(parents=True, exist_ok=True)
    bundle = output/'dist/HanCardTracker'
    if args.archive_only or args.installer_only:
        if args.archive_only:
            archive_bundle(bundle, args.version, args.flavor, args.sevenzip)
        if args.installer_only:
            build_installer(bundle, args.version, args.flavor, args.iscc)
        return
    import torch
    if (torch.version.cuda is None) != (args.flavor == 'cpu'):
        raise ValueError('CPU版必须用CPU轮子，CPU/GPU版必须用CUDA轮子')
    inputs = output/'inputs'
    model_files = prepare_inputs(inputs)
    environment = dict(os.environ, HAN_BUNDLE_INPUTS=str(inputs), HAN_BUNDLE_FLAVOR=args.flavor)
    environment.update(PYINSTALLER_CONFIG_DIR=str(output/'pyinstaller-cache'),
                       YOLO_CONFIG_DIR=str(output/'ultralytics-config'), YOLO_AUTOINSTALL='false')
    (output/'ultralytics-config').mkdir(exist_ok=True)
    temporary = output/'temp'
    temporary.mkdir(exist_ok=True)
    environment.update(TEMP=str(temporary), TMP=str(temporary))
    with (output/'build.log').open('w', encoding='utf-8') as log:
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm',
                        '--distpath', str(output/'dist'), '--workpath', str(output/'work'),
                        str(ROOT/'scripts/packaging/han_tracker.spec')], cwd=ROOT, env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    packages = {name: importlib.metadata.version(name) for name in
                ('torch', 'torchvision', 'ultralytics', 'onnxruntime', 'PySide6', 'pyinstaller')}
    (bundle/'build-info.json').write_text(json.dumps({'version': args.version, 'flavor': args.flavor,
        'source_head': revision, 'python': sys.version, 'packages': packages, 'models': model_files},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'构建完成：{bundle}', flush=True)
    if args.installer:
        build_installer(bundle, args.version, args.flavor, args.iscc)


if __name__ == '__main__':
    main()
