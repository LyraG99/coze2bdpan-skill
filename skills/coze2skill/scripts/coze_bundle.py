"""Read, verify and archive the version 1 Coze Skill package format."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import BinaryIO

MAX_FILES = 1000
MAX_BYTES = 50 * 1024 * 1024
REQUIRED = {'SKILL.md', 'manifest.json'}
TOOL_SOURCE = 'https://github.com/LyraG99/coze2bdpan-skill.git'
TOOL_ROOT = Path(__file__).resolve().parents[1]
TOOL_ENTRIES = {'bdpan-skill-share': 'scripts/upload.py', 'bdpan-skill-installer': 'scripts/receive.py',
                'coze2skill': 'scripts/convert.py', 'coze2bdpan': 'scripts/convert.py',
                'coze2bdpan-skill': 'scripts/install.py', 'coze2cloudskill': 'scripts/install.py',
                'coze-skill-installer': 'scripts/install.py', 'coze-to-skill': 'scripts/prepare.py'}
TOOL_MANIFEST_REQUIRED = f'此工具包缺少 manifest.json，请从 {TOOL_SOURCE} 重新克隆后安装。'
REVIEW_REPORT = 'references/migration-review.json'
SKILL_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
HASH_ALGORITHM = 'sha256-length-prefixed-v1'
SHA256 = re.compile(r'[0-9a-f]{64}')
WINDOWS_DEVICES = {'con', 'prn', 'aux', 'nul'} | {
    f'{prefix}{index}' for prefix in ('com', 'lpt') for index in range(1, 10)
}


class PackageError(ValueError):
    """The package is invalid or cannot safely be read or written."""


def configure_cli_encoding() -> None:
    """Use UTF-8 for command-line diagnostics and JSON passed through pipes."""
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')


def cache_directory(name: str = TOOL_ROOT.name) -> Path:
    """Locate a tool's cache, which stays outside its manifest-checked Skill directory."""
    return Path.home() / f'.{name}'


def work_directory(kind: str) -> Path:
    """Write generated files to ./out, or to the tool's cache when run inside the installed tool."""
    cwd = Path.cwd()
    if cwd.resolve().is_relative_to(TOOL_ROOT):
        return cache_directory() / kind
    return cwd / 'out'


def json_bytes(value) -> bytes:
    """Serialize JSON in the canonical version 1 representation."""
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8')


def package_hash(payload: dict[str, bytes], manifest: dict) -> str:
    """Hash canonical records, retaining verification for original v1 manifests."""
    algorithm = manifest.get('hash_algorithm')
    if algorithm not in (None, HASH_ALGORITHM):
        raise PackageError('不支持的包哈希算法')
    digest = hashlib.sha256()
    for relative in sorted(payload):
        name = relative.encode('utf-8')
        content = json_bytes({**manifest, 'package_hash': ''}) if relative == 'manifest.json' else payload[relative]
        if algorithm is None:
            digest.update(name + b'\0')
            digest.update(content)
            digest.update(b'\0')
        else:
            digest.update(len(name).to_bytes(8, 'big'))
            digest.update(name)
            digest.update(len(content).to_bytes(8, 'big'))
            digest.update(content)
    return digest.hexdigest()


def finish_package(payload: dict[str, bytes], manifest: dict) -> str:
    """Rebuild the final manifest from the exact files to be shared."""
    payload['manifest.json'] = b''
    manifest['generated_files'] = sorted(payload)
    manifest['package_hash'] = package_hash(payload, manifest)
    payload['manifest.json'] = json_bytes(manifest)
    return manifest['package_hash']


def write_archive(path: Path | BinaryIO, payload: dict[str, bytes]) -> None:
    """Write reproducible ZIP members without relying on host timestamps or permissions."""
    with zipfile.ZipFile(path, 'w') as archive:
        for name, data in sorted(payload.items()):
            archive.writestr(zipfile.ZipInfo(name), data)


def write_once(path: Path, candidate: Path) -> None:
    """Install an artifact atomically or re-use an identical previous result."""
    if path.is_symlink():
        raise PackageError(f'产物路径是符号链接: {path}')
    try:
        os.link(candidate, path)
    except FileExistsError as exc:
        if not path.is_file() or path.read_bytes() != candidate.read_bytes():
            raise PackageError(f'产物已存在且内容不同: {path}') from exc


def write_package(manifest: dict, payload: dict[str, bytes], name: str, out_dir: Path) -> Path:
    """Write <name>-<package hash>.zip after reading the candidate back against its manifest."""
    out_dir = out_dir.expanduser().absolute()
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / f'{name}-{manifest["package_hash"]}.zip'
    with TemporaryDirectory(prefix='.skill-package-', dir=out_dir) as temporary:
        candidate = Path(temporary) / 'skill.zip'
        write_archive(candidate, payload)
        read_package(candidate, manifest['package_hash'])
        write_once(output, candidate)
    return output


def safe_path(relative: str) -> bool:
    """Check for canonical, portable relative paths."""
    if not isinstance(relative, str) or not relative or len(relative) > 240:
        return False
    return all(
        re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}', part)
        and not part.endswith('.')
        and part.split('.', 1)[0].casefold() not in WINDOWS_DEVICES
        for part in relative.split('/')
    )


def _unique_paths(paths: list[str]) -> set[str]:
    """Reject duplicate filenames and colliding path components."""
    if len(paths) > MAX_FILES or not all(map(safe_path, paths)):
        raise PackageError('包内文件路径无效，或文件数量超过上限')
    canonical = {name.casefold(): name for name in paths}
    if len(canonical) != len(paths):
        raise PackageError('包内文件路径重复')
    directories = {}
    for name in paths:
        for parent in PurePosixPath(name).parents:
            if parent == PurePosixPath('.'):
                break
            path = parent.as_posix()
            key = path.casefold()
            if key in canonical or directories.setdefault(key, path) != path:
                raise PackageError('包内文件路径冲突')
    return set(paths)


def _string_list(value) -> bool:
    """Check whether a manifest field holds strings."""
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def _read_manifest(content: bytes) -> dict:
    """Validate fields used by the reader and installer."""
    try:
        manifest = json.loads(content.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PackageError('manifest.json 不是合法 UTF-8 JSON') from exc
    if (not isinstance(manifest, dict) or manifest.get('schema_version') != '1.0'
            or manifest.get('source') not in ('coze', 'skill')):
        raise PackageError('需要 source 为 coze 或 skill、schema_version 为 1.0 的 Skill 包')
    if manifest.get('credential_values_included') is not False:
        raise PackageError('manifest 必须声明 credential_values_included 为 false')
    for key in ('compatible_agents', 'required_credentials', 'generated_files'):
        if not _string_list(manifest.get(key)):
            raise PackageError(f'manifest.{key} 必须是字符串数组')
    tools = manifest.get('required_mcp_tools', [])
    if (not isinstance(tools, list) or any(not isinstance(tool, dict) or tool.keys() != {'server', 'tool'}
                                           or not _string_list(list(tool.values())) for tool in tools)):
        raise PackageError('manifest.required_mcp_tools 需要 server 和 tool 声明')
    if not REQUIRED <= _unique_paths(manifest['generated_files']):
        raise PackageError('哈希清单必须包含 SKILL.md 和 manifest.json')
    if not isinstance(manifest.get('package_hash'), str) or not SHA256.fullmatch(manifest['package_hash']):
        raise PackageError('manifest.package_hash 必须是 SHA-256 hex')
    status = manifest.get('migration_status', 'legacy')
    points = manifest.get('review_points', [])
    if status not in ('ready', 'review', 'legacy') or not _string_list(points):
        raise PackageError('迁移状态或复核清单无效')
    if status in ('review', 'ready') and manifest.get('hash_algorithm') != HASH_ALGORITHM:
        raise PackageError('该迁移状态需要当前的包哈希算法')
    if (status == 'ready' and points) or (status == 'review' and not points):
        raise PackageError('迁移状态与复核清单不一致')
    snapshot = manifest.get('source_snapshot_sha256')
    if snapshot is not None and (not isinstance(snapshot, str) or not SHA256.fullmatch(snapshot)):
        raise PackageError('manifest.source_snapshot_sha256 应为 SHA-256')
    if 'review_evidence' in manifest and (manifest['review_evidence'] != REVIEW_REPORT
                                          or REVIEW_REPORT not in manifest['generated_files']):
        raise PackageError('复核证据字段必须指向包内复核报告')
    if 'embedded_child_skills' in manifest:
        raise PackageError('不支持含随包子 Skill 的旧版包，请用 coze2skill 技能重新转换')
    return manifest


def skill_name(content: bytes, *, legacy: bool = False) -> str:
    """Read a safe Skill name from the frontmatter."""
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise PackageError('SKILL.md 不是合法 UTF-8') from exc
    sections = text.splitlines()
    if sections and sections[0] == '---' and '---' in sections[1:]:
        end = sections.index('---', 1)
        fields = [line.partition(':')[2].strip() for line in sections[1:end] if line.startswith('name:')]
        if len(fields) == 1 and safe_path(fields[0]) and '/' not in fields[0]:
            if legacy or (len(fields[0]) <= 64 and SKILL_NAME.fullmatch(fields[0])):
                return fields[0]
    raise PackageError('SKILL.md frontmatter 缺少合法的 name 字段')


def review_report(manifest: dict, payload: dict[str, bytes]) -> dict | None:
    """Read the publisher's authenticated review summary, if present."""
    if manifest.get('review_evidence') != REVIEW_REPORT:
        return None
    try:
        report = json.loads(payload[REVIEW_REPORT])
    except (ValueError, UnicodeError) as exc:
        raise PackageError('迁移复核报告不是合法 JSON') from exc
    if not isinstance(report, dict) or report.get('schema_version') != 1:
        raise PackageError('迁移复核报告版本不受支持')
    return report


def looks_like_tool(name: str | None, files: set[str]) -> bool:
    """Identify an unverified release layout for diagnostics only."""
    entry = TOOL_ENTRIES.get(name)
    return entry is not None and {'SKILL.md', 'scripts/coze_bundle.py', entry} <= files


def _read_files(root: Path) -> tuple[dict, dict[str, bytes]]:
    """Read declared regular files from a local directory."""
    manifest_path = root / 'manifest.json'
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise PackageError('manifest.json 缺失，或是符号链接')
    if manifest_path.stat().st_size > MAX_BYTES:
        raise PackageError('包体超过 50 MiB')
    payload = {'manifest.json': manifest_path.read_bytes()}
    manifest = _read_manifest(payload['manifest.json'])
    size = len(payload['manifest.json'])
    for name in manifest['generated_files']:
        if name == 'manifest.json':
            continue
        relative = PurePosixPath(name)
        candidate = root / relative
        if candidate.is_symlink() or any((root / item).is_symlink() for item in relative.parents) or not candidate.is_file():
            raise PackageError(f'生成文件缺失或不是普通文件: {name}')
        size += candidate.stat().st_size
        if size > MAX_BYTES:
            raise PackageError('包体超过 50 MiB')
        payload[name] = candidate.read_bytes()
    return manifest, payload


def _read_zip(path: Path | BinaryIO) -> tuple[dict, dict[str, bytes]]:
    """Read a flat archive or an older archive containing one top-level Skill folder."""
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        names = [entry.orig_filename.removesuffix('/') for entry in entries]
        if len(names) > MAX_FILES or len({name.casefold() for name in names}) != len(names):
            raise PackageError('ZIP 成员数量超过上限，或路径重复')
        if not all(map(safe_path, names)):
            raise PackageError('ZIP 中存在不安全的路径')
        files = {entry.filename: entry for entry in entries if not entry.is_dir()}
        paths = _unique_paths([entry.orig_filename for entry in files.values()])
        parents = {parent.as_posix() for name in paths for parent in PurePosixPath(name).parents}
        if any(name not in parents for name, entry in zip(names, entries) if entry.is_dir()):
            raise PackageError('ZIP 中存在清单外目录')
        if not files or sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise PackageError('ZIP 不含文件，或包体超过 50 MiB')
        for entry in entries:
            mode = stat.S_IFMT(entry.external_attr >> 16)
            expected_mode = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
            if mode not in (0, expected_mode) or entry.flag_bits & 1:
                raise PackageError('ZIP 含特殊文件、符号链接或加密成员')
        prefix = ''
        if 'manifest.json' not in files:
            roots = {name.split('/')[0] for name in paths}
            if len(roots) != 1:
                raise PackageError('ZIP 要求一个包，manifest.json 位于根目录或唯一顶层目录')
            prefix = roots.pop() + '/'
        manifest_entry = f'{prefix}manifest.json'
        if manifest_entry not in files:
            if looks_like_tool(prefix.removesuffix('/'), {path.removeprefix(prefix) for path in paths}):
                raise PackageError(TOOL_MANIFEST_REQUIRED)
            raise PackageError('ZIP 缺少 manifest.json')
        content = archive.read(files[manifest_entry])
        manifest = _read_manifest(content)
        declared = {prefix + name for name in manifest['generated_files']}
        if files.keys() != declared:
            raise PackageError('ZIP 中的文件与哈希清单不一致')
        payload = {name: archive.read(files[prefix + name]) for name in manifest['generated_files'] if name != 'manifest.json'}
        payload['manifest.json'] = content
    return manifest, payload


def read_package(path: str | Path, expected_hash: str | None = None) -> tuple[dict, dict[str, bytes]]:
    """Verify a ZIP or directory package and return its manifest and declared files without extracting them."""
    path = Path(path).expanduser()
    if path.is_symlink():
        raise PackageError('包路径不能是符号链接')
    try:
        if path.is_dir():
            manifest, payload = _read_files(path)
        elif path.is_file() and path.suffix.lower() == '.zip':
            manifest, payload = _read_zip(path)
        else:
            raise PackageError('请提供已下载的 ZIP 或包目录')
        _verify_package(manifest, payload, expected_hash)
    except (OSError, RuntimeError, EOFError, UnicodeError, zipfile.BadZipFile, zlib.error) as exc:
        raise PackageError('无法读取包文件') from exc
    return manifest, payload


def _verify_package(manifest: dict, payload: dict[str, bytes], expected_hash: str | None) -> None:
    """Verify a decoded package without reopening it."""
    if package_hash(payload, manifest) != manifest['package_hash']:
        raise PackageError('package hash mismatch / 包哈希不匹配')
    if expected_hash is not None and expected_hash.strip().lower() != manifest['package_hash']:
        raise PackageError('包哈希与分享者提供的 SHA-256 不一致')
    skill_name(payload['SKILL.md'], legacy='migration_status' not in manifest)
