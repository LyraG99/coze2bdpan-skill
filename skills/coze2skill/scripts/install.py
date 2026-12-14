#!/usr/bin/env python3
"""Verify, install and uninstall converted workflow Skills and the tool Skills from this repository."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from coze_bundle import (SKILL_NAME, TOOL_ENTRIES, PackageError, cache_directory, configure_cli_encoding, read_package,
                         review_report, safe_path, skill_name, write_archive, write_once)
from replay import add_replay_arguments, replay_installations, workflow_entry

TARGET_DIRS = {
    'claude': ('claude-code', Path.home() / '.claude' / 'skills'),
    'codex': ('codex', Path.home() / '.agents' / 'skills'),
    'comate': ('comate', Path.home() / '.comate' / 'skills'),
}
TARGET_ALIASES = {'claude-code': 'claude'}


def parse_targets(value: str) -> list[str]:
    """Resolve command-line aliases and reject invalid targets before an install."""
    targets = [TARGET_ALIASES.get(name, name) for item in value.split(',') if (name := item.strip())]
    if not targets or set(targets) - TARGET_DIRS.keys():
        raise PackageError(f'请指定安装目标：{", ".join(TARGET_DIRS)}')
    return targets


def _required_mcp_tools(manifest: dict, contract: dict) -> list[dict]:
    """Read declared tools or infer them from the checked plan in an older Skill."""
    if 'required_mcp_tools' in manifest:
        return manifest['required_mcp_tools']
    if manifest.get('runtime') != 'agent-dag-v1':
        return []
    try:
        nodes = contract.get('nodes', [])
        tools = {(node['mcp_server'], node['mcp_tool']) for node in nodes if node.get('type') == 'plugin'
                 and all(isinstance(node.get(key), str) and node[key] for key in ('mcp_server', 'mcp_tool'))}
    except (AttributeError, KeyError, TypeError, ValueError):
        return []
    return [{'server': server, 'tool': tool} for server, tool in sorted(tools)]


def _workflow_contract(payload: dict[str, bytes]) -> dict:
    """Read declared metadata for the report, including older packages without a contract."""
    try:
        contract = json.loads(payload.get('references/workflow.json', b'null'))
    except (ValueError, RecursionError):
        return {}
    return contract if isinstance(contract, dict) else {}


def _run_requirements(contract: dict, payload: dict[str, bytes], ready: bool) -> dict:
    """Describe the known runtime and public input shape without executing a workflow."""
    nodes = contract.get('nodes')
    if not isinstance(nodes, list) or not nodes or not all(isinstance(node, dict) for node in nodes):
        return {'local_runner_available': False}
    start = next((node for node in nodes if node.get('type') == 'start'), {})
    fields = start.get('input_schema', contract.get('inputs'))
    result = {'local_runner_available': False, 'model_required': any(node.get('type') == 'llm' for node in nodes)}
    if isinstance(fields, dict):
        result['input_fields'] = fields
    example = contract.get('example')
    if isinstance(example, dict) and isinstance(example.get('input'), dict) and len(json.dumps(example['input'])) <= 16384:
        result['example_input'] = example['input']
    if ready:
        try:
            workflow_entry(contract, payload)
        except PackageError:
            pass
        else:
            result['local_runner_available'] = True
    return result


def _report(manifest: dict, payload: dict[str, bytes]) -> dict:
    """Summarize compatibility, migration status and syntax of declared Python scripts."""
    compiled, failures = [], []
    for name, content in sorted(payload.items()):
        if not name.startswith('scripts/') or not name.endswith('.py'):
            continue
        try:
            compile(content, name, 'exec')
        except (SyntaxError, ValueError) as exc:
            line = getattr(exc, 'lineno', None)
            failures.append(f'{name}:{line or 1}: {getattr(exc, "msg", "invalid Python source")}')
        else:
            compiled.append(name)
    status = manifest.get('migration_status', 'legacy')
    contract = _workflow_contract(payload)
    ready = status == 'ready' and not failures
    tool_fields = {}
    if manifest.get('package_kind') == 'tool':
        tool_fields['package_kind'] = 'tool'
        if isinstance(manifest.get('release_version'), str):
            tool_fields['release_version'] = manifest['release_version']
    else:
        tool_fields['run_requirements'] = _run_requirements(
            contract, payload, ready and contract.get('runtime') == manifest.get('runtime'))
    return {
        'valid': True,
        'skill_name': skill_name(payload['SKILL.md'], legacy='migration_status' not in manifest),
        **tool_fields,
        'package_hash': manifest['package_hash'],
        'source_workflow_id': manifest.get('source_workflow_id', ''),
        'captured_at': manifest.get('captured_at', ''),
        'compatible_agents': manifest['compatible_agents'],
        'required_credentials': manifest['required_credentials'],
        'required_mcp_tools': _required_mcp_tools(manifest, contract),
        'credential_values_included': manifest['credential_values_included'],
        'node_count': manifest.get('node_count'),
        'runtime': manifest.get('runtime'),
        'migration_status': status,
        'review_points': manifest.get('review_points', []),
        'review_evidence': review_report(manifest, payload),
        'scripts_compiled': compiled,
        'scripts_compile_failures': failures,
        'ready_for_install': ready,
    }


def verify_package(package: Path, expected_hash: str | None = None) -> dict:
    """Verify a local package and report readiness without modifying it."""
    return _report(*read_package(package, expected_hash))


def _existing_digest(destination: Path) -> str | None:
    """Read an installed package version if its declared files remain intact."""
    try:
        manifest, payload = read_package(destination)
        present = {entry.relative_to(destination).as_posix() for entry in destination.rglob('*')
                   if entry.is_symlink() or not entry.is_dir()}
        return manifest['package_hash'] if present == payload.keys() else None
    except PackageError:
        return None


@contextmanager
def _install_lock(base: Path, name: str):
    """Protect one installed name until all writes finish."""
    guard = base / f'.{name}.coze-install-lock'
    try:
        guard.mkdir()
    except FileExistsError as exc:
        raise PackageError(f'安装目标正在使用或上次中断，请检查 {guard}') from exc
    previous = guard / 'previous'
    try:
        yield guard
    finally:
        if not previous.exists():
            guard.rmdir()


def _target_status(destination: Path, digest: str, overwrite: bool) -> str:
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise PackageError(f'目标路径不是普通目录: {destination}')
    if not destination.exists():
        return 'pending'
    if _existing_digest(destination) == digest:
        return 'unchanged'
    return 'pending' if overwrite else 'conflict'


def _write_target(destination: Path, guard: Path, payload: dict[str, bytes]) -> None:
    """Publish verified bytes with a staged rename and restore the previous version on failure."""
    previous = guard / 'previous'
    with TemporaryDirectory(prefix='stage-', dir=guard) as temp:
        staging = Path(temp) / 'new'
        staging.mkdir()
        for relative, content in payload.items():
            entry = staging / relative
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_bytes(content)
        if destination.exists():
            destination.rename(previous)
        try:
            staging.rename(destination)
        except OSError:
            if previous.exists():
                previous.rename(destination)
            raise
    if previous.exists():
        shutil.rmtree(previous)


def _require_installable(report: dict, allow_review: bool) -> None:
    """Apply the shared review and syntax requirements before any install."""
    if report['scripts_compile_failures']:
        raise PackageError('Python 脚本语法未通过；运行 verify 查看详情')
    if not report['ready_for_install'] and not allow_review:
        raise PackageError('此包仍需复核；先运行 verify，复核后可显式使用 --allow-review')


def _install_inputs(package: Path, expected_hash: str | None, allow_review: bool, *,
                    preview: bool = False) -> tuple[dict, dict[str, bytes]]:
    """Read the package once so every destination receives the same verified bytes."""
    manifest, payload = read_package(package, expected_hash)
    report = _report(manifest, payload)
    if not preview:
        _require_installable(report, allow_review)
    return report, payload


def _target_blockers(base: Path, agent_id: str | None, report: dict) -> list[str]:
    """Check compatibility and the destination path before creating its directory."""
    if agent_id and agent_id not in report['compatible_agents']:
        return [f'manifest 未声明兼容 {agent_id}']
    for parent in (base, *base.parents):
        if (parent.exists() or parent.is_symlink()) and not parent.is_dir():
            return [f'安装路径经过非目录位置: {parent}']
    return []


def _plan_target(base: Path, report: dict, overwrite: bool) -> dict:
    path = base / report['skill_name']
    status = _target_status(path, report['package_hash'], overwrite)
    if status == 'conflict':
        return {'skipped': [f'{path} 已存在，需显式传入 --overwrite']}
    return {'status': status}


def _preview_target(base: Path, agent_id: str | None, report: dict) -> dict:
    """Report visible locks while leaving lock ownership to actual installation."""
    reasons = _target_blockers(base, agent_id, report)
    if reasons:
        return {'skipped': reasons}
    lock = base / f'.{report["skill_name"]}.coze-install-lock'
    if lock.exists() or lock.is_symlink():
        return {'skipped': [f'安装目标正在使用或上次中断，请检查 {lock}']}
    return _plan_target(base, report, False)


def _install_target(base: Path, agent_id: str | None, report: dict, payload: dict, overwrite: bool) -> dict:
    blocked = _target_blockers(base, agent_id, report)
    if blocked:
        return {'skipped': blocked}
    base.mkdir(parents=True, exist_ok=True)
    name = report['skill_name']
    path = base / name
    with _install_lock(base, name) as guard:
        plan = _plan_target(base, report, overwrite)
        if 'skipped' in plan:
            return plan
        if plan['status'] == 'pending':
            _write_target(path, guard, payload)
            return {'installed': [str(path)]}
    return {'unchanged': [str(path)]}


def _installation_report(report: dict, results: list[tuple[str | None, dict]]) -> dict:
    combined = {'installed': [], 'unchanged': [], 'skipped': []}
    for target, result in results:
        combined['installed'].extend(result.get('installed', []))
        combined['unchanged'].extend(result.get('unchanged', []))
        combined['skipped'].extend(f'{target}: {reason}' if target else reason for reason in result.get('skipped', []))
    return {**report, **combined}


def export_package(package: Path, skills_dir: Path, *, expected_hash: str | None = None,
                   overwrite: bool = False, allow_review: bool = False) -> dict:
    """Export verified Skill files for hosts that let the user select their own skills directory."""
    report, payload = _install_inputs(package, expected_hash, allow_review)
    return _installation_report(report, [(None, _install_target(skills_dir.expanduser(), None, report, payload,
                                                                overwrite))])


def export_skill_archive(package: Path, output: Path, expected_hash: str | None = None) -> dict:
    """Wrap verified Skill files in the declared directory without changing the pinned version."""
    report, payload = _install_inputs(package, expected_hash, False)
    name = report['skill_name']
    digest = report['package_hash']
    output = output.expanduser().absolute()
    if output.suffix.lower() != '.zip' or output.is_symlink():
        raise PackageError('请选择普通 ZIP 输出文件')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.coze-portable-', dir=output.parent) as temporary:
        candidate = Path(temporary) / 'skill.zip'
        write_archive(candidate, {f'{name}/{relative}': content for relative, content in payload.items()})
        read_package(candidate, digest)
        write_once(output, candidate)
    return {'archive': str(output), 'skill_name': name, 'package_hash': digest}


def _target_locations(targets: list[str], root: Path | None) -> list[tuple[str, str, Path]]:
    """Resolve the named host destinations shared by planning and installation."""
    if not targets or set(targets) - TARGET_DIRS.keys():
        raise PackageError(f'请指定安装目标：{", ".join(TARGET_DIRS)}')
    locations = []
    for target in dict.fromkeys(targets):
        agent_id, default_base = TARGET_DIRS[target]
        locations.append((target, agent_id, root.expanduser() / target if root else default_base))
    return locations


def install_package(package: Path, targets: list[str], overwrite: bool, *, expected_hash: str | None = None,
                    allow_review: bool = False, target_root: Path | None = None) -> dict:
    """Install into the selected Agent directories using the bytes already verified."""
    destinations = _target_locations(targets, target_root)
    report, payload = _install_inputs(package, expected_hash, allow_review)
    results = [(target, _install_target(base, agent_id, report, payload, overwrite))
               for target, agent_id, base in destinations]
    return _installation_report(report, results)


def _locations(targets: list[str] | None, target_root: Path | None,
               skills_dir: Path | None) -> list[tuple[str | None, str | None, Path]]:
    if skills_dir is None:
        return _target_locations(targets or ['claude', 'codex'], target_root)
    if targets is not None or target_root is not None:
        raise PackageError('请在指定 Agent 与自定义 Skills 目录中选择一种方式')
    return [(None, None, skills_dir.expanduser())]


def plan_installation(package: Path, expected_hash: str | None = None, *, targets: list[str] | None = None,
                      target_root: Path | None = None, skills_dir: Path | None = None) -> dict:
    """Inspect verified inputs and destinations without writing or executing package code."""
    locations = _locations(targets, target_root, skills_dir)
    report, _ = _install_inputs(package, expected_hash, False, preview=True)
    if not report['ready_for_install']:
        reason = '包仍有待复核事项或脚本语法错误，请查看 review_points 和 scripts_compile_failures。'
        plans = [{'target': target, 'path': str(base / report['skill_name']), 'status': 'blocked', 'reasons': [reason]}
                 for target, _, base in locations]
        return {**report, 'installation_plan': plans, 'can_install': False}
    plans = []
    for target, agent_id, base in locations:
        entry = {'target': target, 'path': str(base / report['skill_name'])}
        try:
            plan = _preview_target(base, agent_id, report)
        except (OSError, PackageError) as exc:
            plan = {'skipped': [str(exc)]}
        if 'skipped' in plan:
            plans.append({**entry, 'status': 'blocked', 'reasons': plan['skipped']})
        else:
            plans.append({**entry, **plan})
    return {**report, 'installation_plan': plans, 'can_install': all(plan['status'] != 'blocked' for plan in plans)}


def uninstall_skill(name: str, *, targets: list[str] | None = None, target_root: Path | None = None,
                    skills_dir: Path | None = None, force: bool = False, purge_cache: bool = False) -> dict:
    """Remove an installed Skill only when its directory still holds the declared package files."""
    if not safe_path(name) or '/' in name or len(name) > 64 or not (SKILL_NAME.fullmatch(name) or force):
        raise PackageError('请提供已安装 Skill 的目录名称')
    removed, missing, skipped = [], [], []
    for target, _, base in _locations(targets, target_root, skills_dir):
        path = base / name
        label = f'{target}: {path}' if target else str(path)
        if not path.exists() and not path.is_symlink():
            missing.append(str(path))
            continue
        if path.is_symlink() or not path.is_dir():
            skipped.append(f'{label} 不是普通目录，已保留')
            continue
        try:
            manifest, payload = read_package(path)
            installed_name = skill_name(payload['SKILL.md'], legacy='migration_status' not in manifest)
        except PackageError:
            manifest, installed_name = None, None
        if not force and (manifest is None or installed_name != name):
            skipped.append(f'{label} 不是可识别的 Coze Skill 包，确认后可加 --force 删除')
            continue
        if not force and _existing_digest(path) != manifest['package_hash']:
            skipped.append(f'{label} 含清单外文件或已被修改（如 out/、导出文件），请先移走需要保留的文件，或加 --force')
            continue
        with _install_lock(base, name):
            shutil.rmtree(path)
        entry = {'path': str(path)}
        if target:
            entry['target'] = target
        if manifest is not None:
            entry['package_hash'] = manifest['package_hash']
        removed.append(entry)
    result = {'skill_name': name, 'removed': removed, 'missing': missing, 'skipped': skipped}
    if purge_cache and name in TOOL_ENTRIES:
        cache = cache_directory(name)
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
            result['purged_cache'] = str(cache)
    return result


def main() -> int:
    """Run one subcommand and report machine-readable results."""
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    portable = sub.add_parser('export-zip', help='为其他支持 Agent Skills 的 AI 工具导出带同名顶层目录的 ZIP')
    portable.add_argument('package', type=Path)
    portable.add_argument('output', type=Path)
    portable.add_argument('--expected-hash', help='分享者通过可信渠道提供的完整包 SHA-256')
    plan = sub.add_parser('plan', help='查看安装目标，保留现有目录内容')
    plan.add_argument('package', type=Path)
    plan.add_argument('--expected-hash', help='分享者通过可信渠道提供的完整包 SHA-256')
    locations = plan.add_mutually_exclusive_group()
    locations.add_argument('--targets', help='逗号分隔: claude,codex,comate')
    locations.add_argument('--skills-dir', type=Path, help='其他 Agent 指定的 Skills 父目录')
    plan.add_argument('--target-root', type=Path, help='试跑目录，每个目标使用单独的子目录')
    remove = sub.add_parser('uninstall', help='删除已安装的 Skill，包括本仓库的工具 Skill')
    remove.add_argument('name', help='已安装 Skill 的名称，例如 bdpan-skill-installer')
    remove_locations = remove.add_mutually_exclusive_group()
    remove_locations.add_argument('--targets', help='逗号分隔: claude,codex,comate，默认 claude,codex')
    remove_locations.add_argument('--skills-dir', type=Path, help='其他 Agent 的 Skills 父目录')
    remove.add_argument('--target-root', type=Path, help='测试目录，每个目标使用单独的子目录')
    remove.add_argument('--force', action='store_true', help='目录含清单外文件或无法识别时仍然删除')
    remove.add_argument('--purge-cache', action='store_true', help='卸载本仓库的工具时，同时删除 ~/.<工具名> 下的下载和构建缓存')
    for command in ('verify', 'install', 'export'):
        entry = sub.add_parser(command)
        entry.add_argument('package', type=Path)
        entry.add_argument('--expected-hash', help='分享者通过可信渠道提供的完整包 SHA-256')
        if command == 'install':
            entry.add_argument('--targets', default='claude,codex', help='逗号分隔: claude,codex,comate')
            entry.add_argument('--target-root', type=Path, help='预览或测试目录，每个目标使用单独的子目录')
        if command == 'export':
            entry.add_argument('--skills-dir', type=Path, required=True, help='其他 Agent 指定的 Skills 父目录')
        if command != 'verify':
            entry.add_argument('--overwrite', action='store_true', help='显式替换已有同名 Skill')
            entry.add_argument('--allow-review', action='store_true', help='复核后允许安装 legacy/review 包')
            add_replay_arguments(entry)
    args = parser.parse_args()
    if args.command == 'uninstall':
        try:
            targets = parse_targets(args.targets) if args.targets is not None else None
            result = uninstall_skill(args.name, targets=targets, target_root=args.target_root,
                                     skills_dir=args.skills_dir, force=args.force, purge_cache=args.purge_cache)
        except (PackageError, OSError) as exc:
            print(json.dumps({'removed': [], 'error': str(exc)}, ensure_ascii=False, indent=2))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(bool(result['skipped']) or not (result['removed'] or result['missing']))
    if args.command == 'plan' and args.skills_dir is not None and args.target_root is not None:
        plan.error('--target-root 用于按 Agent 名称选择的目录')
    if args.command in {'install', 'export'} and not args.run_local_code and args.cases is not None:
        parser.error('--cases 需要 --run-local-code')
    try:
        if args.command == 'verify':
            result = verify_package(args.package, args.expected_hash)
        elif args.command == 'plan':
            targets = parse_targets(args.targets) if args.targets is not None else None
            result = plan_installation(args.package, args.expected_hash, targets=targets, target_root=args.target_root,
                                       skills_dir=args.skills_dir)
        elif args.command == 'export-zip':
            result = export_skill_archive(args.package, args.output, args.expected_hash)
        elif args.command == 'export':
            result = export_package(args.package, args.skills_dir, expected_hash=args.expected_hash,
                                    overwrite=args.overwrite, allow_review=args.allow_review)
        else:
            result = install_package(args.package, parse_targets(args.targets), args.overwrite,
                                     expected_hash=args.expected_hash, allow_review=args.allow_review,
                                     target_root=args.target_root)
    except (PackageError, OSError) as exc:
        print(json.dumps({'valid': False, 'error': str(exc)}, ensure_ascii=False, indent=2))
        return 1
    if args.command in {'install', 'export'} and args.run_local_code:
        if result['skipped']:
            result['installation_error'] = '至少一个安装目标需要处理。请查看 skipped。'
        else:
            result['replay'] = replay_installations(result, args.cases)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int('installation_error' in result or not result['replay']['passed'])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == 'plan':
        return int(not result['can_install'])
    return int(args.command in {'install', 'export'} and not (result['installed'] or result['unchanged']))


if __name__ == '__main__':
    sys.exit(main())
