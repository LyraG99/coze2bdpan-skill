#!/usr/bin/env python3
"""Download and verify a single migrated Skill from Baidu Netdisk."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from baidu_drive import (DRIVE_DIR, LEGACY_DRIVE_DIRS, BaiduDrive, DriveError, DriveSetupRequired, add_drive_arguments,
                         downloaded_file, drive_from_arguments, split_skill_share_link)
from coze_bundle import MAX_BYTES, PackageError, SHA256, configure_cli_encoding, safe_path, work_directory
from install import (export_package, export_skill_archive, install_package, parse_targets, plan_installation,
                     verify_package)
from replay import add_replay_arguments, read_invocation, replay_installations, run_invocation


class ShareDownloadUnavailable(DriveError):
    """The provider denied automatic share listing or download."""


def _versioned_filename(filename: str, digest: str) -> bool:
    """Check the actual upload convention including the full supported Skill name length."""
    suffix = f'-{digest}.zip'
    name = filename.removesuffix(suffix)
    return filename != name and '/' not in name and safe_path(name)


def _own_version(shared: dict, digest: str, drive: BaiduDrive) -> str | None:
    """Resolve the same owned object when Netdisk rejects self-transfer."""
    filename = shared['name']
    if not _versioned_filename(filename, digest):
        return None
    shared_id = shared.get('fs_id', shared.get('fsid'))
    if shared_id is None:
        return None
    def same_file(remote: str) -> bool:
        try:
            item = drive.remote_file(remote)
        except DriveError:
            return False
        return bool(item) and str(item.get('fs_id', item.get('fsid'))) == str(shared_id)

    for folder in (DRIVE_DIR, *LEGACY_DRIVE_DIRS):
        if same_file(f'{folder}/{filename}'):
            return f'{folder}/{filename}'
    try:
        candidates = drive.list_entries('coze-migration')
    except DriveError:
        return None
    # Uploads before 0.3.0 used coze-migration/<snapshot SHA-256>/packages/<package SHA-256>/<filename>.
    for entry in candidates:
        if (isinstance(entry, dict) and entry.get('isdir') is True
                and isinstance(entry.get('server_filename'), str) and SHA256.fullmatch(entry['server_filename'])):
            remote = f'coze-migration/{entry["server_filename"]}/packages/{digest}/{filename}'
            if same_file(remote):
                return remote
    return None


def filename_digest(filename: str) -> str | None:
    """Read the package SHA-256 from the upload naming convention <skill name>-<SHA-256>.zip."""
    if not filename.lower().endswith('.zip'):
        return None
    _, separator, value = filename[:-4].rpartition('-')
    value = value.lower()
    return value if separator and SHA256.fullmatch(value) else None


def _require_digest(digest: str | None, filename: str | None = None) -> str:
    """Accept a plain share link when the shared file still carries the uploaded version in its name."""
    digest = digest or (filename_digest(filename) if filename else None)
    if not digest:
        raise PackageError('链接里没有 #coze-skill-sha256=，分享的文件名也不是「<Skill 名称>-<SHA-256>.zip」，无法确认版本。'
                           '请向分享者索要完整的安装链接，或通过 --expected-hash 传入完整包 SHA-256')
    return digest


def share_version(url: str, expected_hash: str | None) -> tuple[str, str | None, str | None]:
    """Resolve the supplied version; a plain share link leaves it to the shared file name."""
    url, link_hash = split_skill_share_link(url)
    digest = expected_hash.strip().lower() if expected_hash is not None else link_hash
    if link_hash and digest != link_hash:
        raise PackageError('安装链接版本与另行提供的 SHA-256 不一致')
    if digest is not None and not SHA256.fullmatch(digest):
        raise PackageError('--expected-hash 需要完整的包 SHA-256')
    return url, link_hash, digest


def receive_local(url: str, archive: Path, expected_hash: str | None) -> dict:
    """Verify a ZIP obtained manually against the same link and optional independent pin."""
    _, _, digest = share_version(url, expected_hash)
    archive = archive.expanduser().absolute()
    if archive.suffix.lower() != '.zip' or not archive.is_file():
        raise PackageError('请选择手动下载到本地的 ZIP 文件')
    digest = _require_digest(digest, archive.name)
    return {**verify_package(archive, digest), 'archive': str(archive), 'reused_local': True,
            'receive_route': 'manual_zip'}


def receive_setup_report(url: str, expected_hash: str | None, error: DriveError, *, require_transfer: bool) -> dict:
    """Report authorization or manual download guidance for the selected receive mode."""
    _, _, digest = share_version(url, expected_hash)
    report = {'valid': False, 'error': str(error), **({'expected_package_hash': digest} if digest else {})}
    if error.errno is not None:
        report['service_errno'] = error.errno
    if require_transfer:
        return {**report, 'next_action': 'authorize_baidu_drive',
                'hint': '按 baidu-drive Skill 的说明安装工具并用接收方网盘账号完成浏览器授权，再重试。'}
    return {**report, 'next_action': 'use_downloaded_zip',
            'hint': '用原分享链接在百度网盘下载 ZIP，不要改文件名，再加 --downloaded-zip 指定本地文件。'}


def _share_listing(drive: BaiduDrive, url: str, code: str | None, require_transfer: bool) -> dict:
    drive.require_authorization()
    try:
        shared = drive.share_listing(url, code)
    except DriveError as exc:
        if exc.errno == 20013 and not require_transfer:
            raise ShareDownloadUnavailable(str(exc), exc.errno) from exc
        raise
    filename = shared['name']
    if any(char in filename for char in '/\\') or any(ord(char) < 32 for char in filename):
        raise PackageError('网盘分享返回了无效的 ZIP 文件名')
    return shared


def receive(url: str, output: Path | None, expected_hash: str | None, drive: BaiduDrive, code: str | None = None,
            *, require_transfer: bool = False) -> dict:
    """Keep the local destination free of unverified or unrelated share content."""
    url, link_hash, digest = share_version(url, expected_hash)
    started = monotonic()
    shared = None
    if digest is None:
        shared = _share_listing(drive, url, code, require_transfer)
        digest = _require_digest(None, shared['name'])
    if output is None:
        output = work_directory('downloads') / f'coze-skill-{digest}.zip'
    output = output.expanduser().absolute()
    if output.suffix.lower() != '.zip' or output.is_symlink():
        raise PackageError('请选择本地 .zip 输出路径')
    if output.exists():
        if require_transfer:
            raise PackageError('转存验收需要新的本地 ZIP 路径，当前路径已存在。')
        if not output.is_file():
            raise PackageError('输出路径已存在，请选择本地 ZIP 文件路径')
        return {**verify_package(output, digest), 'archive': str(output), 'reused_local': True,
                'receive_route': 'local_reuse', 'duration_ms': 0}
    if shared is None:
        shared = _share_listing(drive, url, code, require_transfer)
    size = shared.get('size')
    if type(size) is int and size > MAX_BYTES + 1024 * 1024:
        raise PackageError('分享文件超过迁移工具支持的大小')
    filename_hash = filename_digest(shared['name'])
    if link_hash and filename_hash and filename_hash != digest:
        raise PackageError('分享文件名与安装链接版本不一致，请向分享者核对链接。')
    output.parent.mkdir(parents=True, exist_ok=True)
    transfer_dir = f'{DRIVE_DIR}/inbox/{digest}'
    with TemporaryDirectory(prefix='.coze-receive-', dir=output.parent) as temp:
        staging = Path(temp) / 'download'
        staging.mkdir()
        try:
            bdpan_output = drive.download(url, staging, transfer_dir, code)
        except DriveError as exc:
            if exc.errno == 20013 and not require_transfer:
                raise ShareDownloadUnavailable(str(exc), exc.errno) from exc
            if exc.errno != 13045:
                raise
            if require_transfer:
                raise DriveError('百度网盘拒绝转存自己的分享（13045）。请用接收方账号授权后重试。', 13045) from exc
            match = _own_version(shared, digest, drive)
            if match is None:
                raise ShareDownloadUnavailable(f'这是你自己分享的链接，百度网盘不允许转存，而且在「我的应用数据/bdpan/'
                                               f'{DRIVE_DIR}/」里没有找到同一个文件。', 13045) from exc
            drive.download(match, staging / 'owned.zip')
            bdpan_output = {'owned_version': '/apps/bdpan/' + match}
        file = downloaded_file(staging, '.zip')
        report = verify_package(file, digest)
        try:
            os.link(file, output)
        except FileExistsError:
            if require_transfer or output.is_symlink() or not output.is_file():
                raise PackageError('输出路径已存在，请选择本地 ZIP 文件路径') from None
            verify_package(output, digest)
    result = {**report, 'archive': str(output), 'reused_local': False,
              'duration_ms': round((monotonic() - started) * 1000)}
    if 'owned_version' in bdpan_output:
        result['receive_route'] = 'publisher_same_file'
        result['owned_version'] = bdpan_output['owned_version']
    else:
        result['receive_route'] = 'transfer'
        result['requested_transfer_dir'] = '/apps/bdpan/' + transfer_dir
    if isinstance(bdpan_output.get('saved_path'), str):
        result['saved_path'] = bdpan_output['saved_path']
    return result


def export_received(received: dict, output: Path) -> dict:
    """Keep a verified download available even when the requested export fails."""
    try:
        handoff = export_skill_archive(Path(received['archive']), output, received['package_hash'])
    except (PackageError, OSError) as exc:
        return {**received, 'import_zip_error': str(exc)}
    return {**received, 'import_zip': handoff}


def main() -> int:
    """Verify the received package before making it available for installation."""
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url', help='发布者提供的安装链接，或百度网盘单文件分享链接')
    parser.add_argument('output', type=Path, nargs='?', help='本地接收路径，默认在 ./out 按完整包哈希命名')
    parser.add_argument('--share-code', help='分享者另外提供的提取码')
    add_drive_arguments(parser)
    parser.add_argument('--expected-hash', help='普通分享链接的文件名不带包 SHA-256 时，另行提供完整包 SHA-256')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--downloaded-zip', type=Path, help='用原分享链接校验已手动下载的 ZIP，不调用网盘 CLI')
    source.add_argument('--require-transfer', action='store_true', help='要求走网盘转存接收，使用尚未存在的本地 ZIP 路径')
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument('--install-targets', help='下载后安装到指定 Agent，例如 codex,claude')
    destination.add_argument('--skills-dir', type=Path, help='下载后导出到其他 Agent 的 Skills 父目录')
    destination.add_argument('--export-zip', type=Path, help='校验后生成可手动导入的 Skill ZIP')
    parser.add_argument('--target-root', type=Path, help='与 --install-targets 一起使用的预览或测试目录')
    parser.add_argument('--plan-only', action='store_true', help='接收后仅检查指定 Agent 的安装目标')
    parser.add_argument('--input-file', type=Path, help='接收并校验后直接运行一次，读取含 input 或续跑内容的 JSON')
    add_replay_arguments(parser)
    args = parser.parse_args()
    if args.downloaded_zip is not None and args.output is not None:
        parser.error('--downloaded-zip 和本地下载输出路径不可同时使用')
    if args.downloaded_zip is not None and args.bdpan_config is not None:
        parser.error('--downloaded-zip 只进行本地校验，无需 --bdpan-config')
    if args.target_root and args.install_targets is None:
        parser.error('--target-root 需要 --install-targets')
    export_output = args.export_zip
    if export_output is not None:
        if args.run_local_code or args.input_file is not None or args.plan_only:
            parser.error('导出文件不能同时运行或预览安装')
        if export_output.suffix.lower() != '.zip' or export_output.expanduser().is_symlink():
            parser.error('导出需要普通 .zip 输出路径')
        input_zip = args.downloaded_zip or args.output
        if input_zip is not None and input_zip.expanduser().resolve() == export_output.expanduser().resolve():
            parser.error('导出和接收需要不同的文件路径')
    if args.input_file is not None and (not args.run_local_code or args.install_targets is not None
                                        or args.skills_dir is not None or args.cases is not None or args.plan_only):
        parser.error('--input-file 需要 --run-local-code，用于直接运行一次，且不可同时安装、预览或回放用例')
    if args.run_local_code and args.install_targets is None and args.skills_dir is None and args.input_file is None:
        parser.error('--run-local-code 需要 --install-targets、--skills-dir 或 --input-file')
    if args.plan_only and (args.run_local_code or (args.install_targets is None and args.skills_dir is None)):
        parser.error('--plan-only 需要指定安装目标，且不可同时回放')
    if not args.run_local_code and args.cases is not None:
        parser.error('--cases 需要 --run-local-code')
    try:
        invocation = read_invocation(args.input_file) if args.input_file is not None else None
        targets = parse_targets(args.install_targets) if args.install_targets is not None else None
        if args.downloaded_zip is not None:
            result = receive_local(args.url, args.downloaded_zip, args.expected_hash)
        else:
            drive = drive_from_arguments(args)
            result = receive(args.url, args.output, args.expected_hash, drive, args.share_code,
                             require_transfer=args.require_transfer)
    except (DriveSetupRequired, ShareDownloadUnavailable) as exc:
        report = receive_setup_report(args.url, args.expected_hash, exc, require_transfer=args.require_transfer)
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        return 1
    except DriveError as exc:
        print(json.dumps({'valid': False, 'error': str(exc), 'service_errno': exc.errno}, ensure_ascii=False), file=sys.stderr)
        return 1
    except (ValueError, OSError, RecursionError) as exc:
        print(json.dumps({'valid': False, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    if export_output is not None:
        result = export_received(result, export_output)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int('import_zip_error' in result)
    if invocation is not None:
        try:
            if not result['ready_for_install']:
                raise PackageError('包仍需复核或修正脚本。已保留通过完整性校验的本地 ZIP。')
            result['workflow_run'] = run_invocation(Path(result['archive']), result['package_hash'], invocation)
        except subprocess.TimeoutExpired:
            result['workflow_run'] = {'status': 'error', 'error': '运行超过 60 秒，请核对已执行的步骤。'}
        except (ValueError, OSError, RecursionError) as exc:
            result['workflow_run'] = {'status': 'error', 'error': str(exc)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result['workflow_run']['status'] == 'error')
    if args.plan_only:
        try:
            plan = plan_installation(Path(result['archive']), result['package_hash'], targets=targets,
                                     target_root=args.target_root, skills_dir=args.skills_dir)
            result.update(installation_plan=plan['installation_plan'], can_install=plan['can_install'])
        except (PackageError, OSError) as exc:
            result.update(can_install=False, installation_error=str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(not result['can_install'])
    if targets is not None or args.skills_dir is not None:
        if not result['ready_for_install']:
            result['installation_error'] = '包仍需复核或修正脚本。已保留通过完整性校验的本地 ZIP。'
        else:
            archive = Path(result['archive'])
            digest = result['package_hash']
            try:
                if targets is not None:
                    installed = install_package(archive, targets, False, expected_hash=digest,
                                                target_root=args.target_root)
                else:
                    installed = export_package(archive, args.skills_dir, expected_hash=digest)
                result.update({key: installed[key] for key in ('installed', 'unchanged', 'skipped', 'warnings')
                               if key in installed})
                if installed['skipped']:
                    result['installation_error'] = '至少一个安装目标需要处理。请查看 skipped。'
            except (PackageError, OSError) as exc:
                result['installation_error'] = str(exc)
    if args.run_local_code and 'installation_error' not in result:
        result['replay'] = replay_installations(result, args.cases)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    replay_report = result.get('replay')
    return int('installation_error' in result or (replay_report is not None and not replay_report['passed']))


if __name__ == '__main__':
    sys.exit(main())
