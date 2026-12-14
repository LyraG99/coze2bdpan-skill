#!/usr/bin/env python3
"""Add a hash manifest to an existing Skill ZIP or directory so upload.py can share it."""

from __future__ import annotations

import argparse
import json
import re
import stat
import sys
import zipfile
import zlib
from pathlib import Path

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from coze_bundle import (HASH_ALGORITHM, MAX_BYTES, MAX_FILES, PackageError, configure_cli_encoding, finish_package,
                         read_package, safe_path, skill_name, work_directory, write_package)
from install import verify_package

JUNK = {'.DS_Store', 'Thumbs.db', '__MACOSX', '__pycache__', '.git'}
CREDENTIAL_PATTERNS = [
    re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    re.compile(r'\b(?:sk|pat|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{20,}'),
    re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
    re.compile(r'(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*["\']?[A-Za-z0-9_\-./+=]{12,}'),
]


def _junk(relative: str) -> bool:
    return any(part in JUNK for part in relative.split('/'))


def _check_size(payload: dict[str, bytes]) -> None:
    if not payload:
        raise PackageError('没有找到任何文件')
    if len(payload) > MAX_FILES or sum(map(len, payload.values())) > MAX_BYTES:
        raise PackageError(f'文件超过 {MAX_FILES} 个，或总大小超过 50 MiB')


def _read_directory(root: Path) -> dict[str, bytes]:
    payload = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if _junk(relative):
            continue
        if path.is_symlink():
            raise PackageError(f'不支持符号链接: {relative}')
        if path.is_file():
            payload[relative] = path.read_bytes()
            _check_size(payload)
    return payload


def _read_archive(path: Path) -> dict[str, bytes]:
    payload = {}
    with zipfile.ZipFile(path) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir() and not _junk(entry.filename)]
        if len(entries) > MAX_FILES or sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise PackageError(f'文件超过 {MAX_FILES} 个，或总大小超过 50 MiB')
        for entry in entries:
            if stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG) or entry.flag_bits & 1:
                raise PackageError(f'ZIP 含符号链接、特殊文件或加密成员: {entry.filename}')
            payload[entry.filename] = archive.read(entry)
    _check_size(payload)
    return payload


def _strip_folder(payload: dict[str, bytes]) -> dict[str, bytes]:
    """Accept a Skill wrapped in one top-level folder, as most ZIP tools produce."""
    if 'SKILL.md' in payload:
        return payload
    roots = {name.split('/')[0] for name in payload}
    if len(roots) == 1 and '/' in next(iter(payload)):
        prefix = roots.pop() + '/'
        if prefix + 'SKILL.md' in payload:
            return {name[len(prefix):]: data for name, data in payload.items()}
    if any(name.rsplit('/', 1)[-1] == 'MANIFEST.yml' for name in payload):
        raise PackageError('这是扣子平台导出的工作流压缩包，不是 Skill。请先用 coze2skill 技能转换，再上传转换出的 ZIP')
    raise PackageError('没有找到 SKILL.md。本地 Skill 的 SKILL.md 应位于压缩包根目录或唯一的顶层文件夹中')


def credential_warnings(payload: dict[str, bytes]) -> list[str]:
    warnings = []
    for name, data in sorted(payload.items()):
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if any(pattern.search(line) for pattern in CREDENTIAL_PATTERNS):
                warnings.append(f'{name}:{number}')
    return warnings


def pack_skill(source: Path, out_dir: Path) -> dict:
    source = source.expanduser()
    if source.is_symlink() or not (source.is_dir() or (source.is_file() and source.suffix.lower() == '.zip')):
        raise PackageError('请提供 Skill 的 ZIP 文件或目录')
    try:
        payload = _strip_folder(_read_directory(source) if source.is_dir() else _read_archive(source))
    except (OSError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
        raise PackageError('无法读取 Skill 文件') from exc
    if 'manifest.json' in payload:
        manifest, _ = read_package(source)
        report = verify_package(source, manifest['package_hash'])
        return {'packed': False, 'already_packaged': True, 'archive': str(source.absolute()),
                'skill_name': report['skill_name'], 'package_hash': manifest['package_hash'],
                'migration_status': report['migration_status'], 'ready_for_install': report['ready_for_install']}
    invalid = sorted(name for name in payload if not safe_path(name))
    if invalid:
        raise PackageError('以下文件名需要改为英文字母、数字、下划线、点或连字符，且不能以点开头：' + '、'.join(invalid[:20]))
    name = skill_name(payload['SKILL.md'])
    manifest = {
        'compatible_agents': ['claude-code', 'codex'],
        'credential_values_included': False,
        'hash_algorithm': HASH_ALGORITHM,
        'migration_status': 'ready',
        'required_credentials': [],
        'schema_version': '1.0',
        'source': 'skill',
    }
    warnings = credential_warnings(payload)
    finish_package(payload, manifest)
    archive = write_package(manifest, payload, name, out_dir)
    report = verify_package(archive, manifest['package_hash'])
    return {'packed': True, 'already_packaged': False, 'archive': str(archive), 'skill_name': name,
            'package_hash': manifest['package_hash'], 'files': sorted(set(payload) - {'manifest.json'}),
            'possible_credentials': warnings, 'migration_status': report['migration_status'],
            'ready_for_install': report['ready_for_install']}


def main() -> int:
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('skill', type=Path, help='已有 Skill 的 ZIP 文件或目录（含 SKILL.md）')
    parser.add_argument('--out-dir', type=Path, help='输出目录，默认 ./out')
    args = parser.parse_args()
    try:
        result = pack_skill(args.skill, args.out_dir or work_directory('builds'))
    except (PackageError, OSError) as exc:
        print(json.dumps({'packed': False, 'error': str(exc)}, ensure_ascii=False, indent=2))
        return 1
    result['next'] = ('打包只是中间步骤。逐条确认 possible_credentials 后，主动问用户分享有效期并上传到百度网盘；'
                      '拿到 install_url 才算完成。')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
