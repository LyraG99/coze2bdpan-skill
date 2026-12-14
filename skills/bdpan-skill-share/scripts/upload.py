#!/usr/bin/env python3
"""Upload a verified Skill ZIP to the user's Baidu Netdisk and create a versioned install link."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from baidu_drive import (DRIVE_DIR, BaiduDrive, DriveError, DriveSetupRequired, add_drive_arguments, downloaded_file,
                         drive_from_arguments, skill_share_link)
from coze_bundle import TOOL_SOURCE, PackageError, configure_cli_encoding, read_package, write_archive
from install import verify_package

SHARE_DAYS = (0, 1, 7, 30)


def install_step(*skills: str) -> str:
    """First step of every copyable prompt; the extension's prompts.js uses the same wording."""
    if len(skills) == 1:
        heading = f'1. 先从 git 仓库安装或更新 {skills[0]} 技能（已是最新版会自动跳过），完成后删除临时目录：'
    else:
        heading = f'1. 先从 git 仓库安装或更新 {"、".join(skills)} 技能（已是最新版会自动跳过），完成后删除临时目录：'
    return '\n'.join([
        heading,
        f'   git clone --depth 1 {TOOL_SOURCE} "<临时目录>"',
        *(f'   python3 "<临时目录>/skills/{skill}/scripts/install.py" install "<临时目录>/skills/{skill}" --targets claude --overwrite'
          for skill in skills),
        '   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"（WorkBuddy 为 ~/.workbuddy/skills）。',
        '   Windows 用 py -3 代替 python3。',
    ])


def install_prompt(name: str, install_url: str) -> str:
    """Text the user can paste into another AI to install the shared Skill."""
    return '\n'.join([
        f'请用 bdpan-skill-installer 技能从百度网盘安装 Skill「{name}」。',
        f'安装链接是 {install_url}（请完整保留，不要改动）。',
        '',
        install_step('bdpan-skill-installer'),
        '2. 按 bdpan-skill-installer 技能 SKILL.md 中「1. 从网盘链接安装」的步骤，用其中的 receive.py 完成下载和安装，'
        '不要直接用 bdpan 下载这个链接。需要我确认的事项逐一问我。',
        '3. 最后告诉我安装路径，以及运行前还需要准备的模型、工具或凭据。',
    ])


def upload_package(package: Path, drive: BaiduDrive, *, expected_hash: str | None = None, share_days: int | None = 7,
                   allow_review: bool = False, readback: bool = True) -> dict:
    """Verify, upload to a content-addressed path, read back the bytes and optionally share them."""
    report = verify_package(package, expected_hash)
    if not report['ready_for_install'] and not allow_review:
        raise PackageError('包仍需复核或修正脚本，接收方无法直接安装。复核后重新转换，或显式使用 --allow-review')
    manifest, payload = read_package(package, report['package_hash'])
    name, digest = report['skill_name'], report['package_hash']
    filename = f'{name}-{digest}.zip'
    remote = f'{DRIVE_DIR}/{filename}'
    drive.require_authorization()
    drive.ensure_parent(remote)
    with TemporaryDirectory(prefix='coze-upload-') as temporary:
        local = Path(temporary) / filename
        if package.is_file():
            local.write_bytes(package.read_bytes())
        else:
            write_archive(local, payload)
        uploaded = drive.upload(local, remote)
        verified = False
        if readback:
            staging = Path(temporary) / 'readback'
            staging.mkdir()
            drive.download(remote, staging / filename)
            verify_package(downloaded_file(staging, '.zip'), digest)
            verified = True
    result = {'uploaded': True, 'skill_name': name, 'package_hash': digest,
              'migration_status': report['migration_status'], 'package_kind': report.get('package_kind', 'workflow'),
              'remote_path': uploaded['path'], 'upload_action': uploaded['action'], 'readback_verified': verified}
    if share_days is not None:
        share = drive.share(remote, share_days)
        link = skill_share_link(share['url'], digest, share.get('code'))
        result.update(share=share, install_url=link, install_prompt=install_prompt(name, link))
    return result


def main() -> int:
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path, help='已验证的 Skill ZIP 或目录')
    parser.add_argument('--expected-hash', help='可选，核对包 SHA-256')
    parser.add_argument('--share-days', type=int, choices=SHARE_DAYS, default=7, help='分享有效期天数，0 为永久，默认 7')
    parser.add_argument('--no-share', action='store_true', help='只上传，不创建分享链接')
    parser.add_argument('--allow-review', action='store_true', help='允许上传仍需复核的包')
    parser.add_argument('--skip-readback', action='store_true', help='跳过上传后的回读校验')
    add_drive_arguments(parser)
    args = parser.parse_args()
    try:
        result = upload_package(args.package.expanduser(), drive_from_arguments(args),
                                expected_hash=args.expected_hash, share_days=None if args.no_share else args.share_days,
                                allow_review=args.allow_review, readback=not args.skip_readback)
    except DriveSetupRequired as exc:
        print(json.dumps({'uploaded': False, 'error': str(exc), 'next_action': 'authorize_baidu_drive',
                          'hint': '按官方 baidu-drive Skill 安装 bdpan 并在浏览器完成授权后重试。'},
                         ensure_ascii=False, indent=2))
        return 1
    except DriveError as exc:
        print(json.dumps({'uploaded': False, 'error': str(exc), 'service_errno': exc.errno}, ensure_ascii=False, indent=2))
        return 1
    except (PackageError, OSError) as exc:
        print(json.dumps({'uploaded': False, 'error': str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
