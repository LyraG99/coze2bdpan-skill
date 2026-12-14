#!/usr/bin/env python3
"""Replay a reviewed workflow Skill against recorded cases in a fresh directory."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from coze_bundle import MAX_BYTES, SHA256, PackageError, configure_cli_encoding, json_bytes, read_package


def workflow_entry(contract: dict, files: dict) -> str:
    """Select a declared local DAG runner or a standalone Python node."""
    runtime = contract.get('runtime')
    if runtime in {'local-dag-v1', 'agent-dag-v1'}:
        artifact = 'scripts/run_workflow.py'
    elif runtime is None:
        nodes = contract.get('nodes', [])
        business = [node for node in nodes if node.get('type') not in {'start', 'end'}]
        if len(business) != 1 or business[0].get('type') != 'code' or business[0].get('runnable') is not True:
            raise PackageError('回放需要包含本地执行计划或一个可运行的 Python 节点')
        artifact = business[0].get('artifact')
    else:
        raise PackageError('回放无法识别这个包的本地运行时')
    if not isinstance(artifact, str) or artifact not in files or not artifact.startswith('scripts/') or not artifact.endswith('.py'):
        raise PackageError('回放入口未在校验通过的 Python 文件中找到')
    return artifact


def stage(files: dict, root: Path) -> None:
    """Write the same verified bytes that the replay contract references."""
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def invoke(staging: Path, entrypoint: str, inputs: dict, timeout: float) -> dict:
    """Run one local process or continuation and parse its JSON response."""
    process = subprocess.run([sys.executable, '-X', 'utf8', staging / entrypoint],
                             input=json.dumps(inputs, allow_nan=False), cwd=staging,
                             encoding='utf-8', capture_output=True, timeout=timeout, check=False)
    if process.returncode:
        detail = process.stderr.strip().splitlines()[-1:] if process.stderr else []
        reason = f'：{detail[0][:300]}' if detail else ''
        raise PackageError(f'运行退出码 {process.returncode}{reason}。请在本地检查该用例与节点脚本。')
    output = json.loads(process.stdout)
    if not isinstance(output, dict):
        raise ValueError('expected a JSON object')
    return output


def _cases(document: dict) -> list[dict]:
    """Require a named list with an input and expected object for every case."""
    cases = document.get('cases') if isinstance(document, dict) else None
    if not isinstance(cases, list) or not cases:
        raise PackageError('用例文件需要非空 cases 数组')
    names = set()
    for index, case in enumerate(cases, 1):
        if (not isinstance(case, dict) or not isinstance(case.get('name'), str) or not case['name'].strip()
            or not isinstance(case.get('input'), dict) or not isinstance(case.get('expected'), dict)):
            raise PackageError(f'用例 {index} 需要 name、input 和 expected')
        fixtures = case.get('agent_outputs', {})
        if not isinstance(fixtures, dict) or not all(isinstance(item, dict) for item in fixtures.values()):
            raise PackageError(f'用例 {index} 的 agent_outputs 需要按节点 ID 提供 JSON 对象')
        if case['name'] in names:
            raise PackageError(f'用例 {index} 的 name 重复')
        names.add(case['name'])
    return cases


def _agent_steps(staging: Path, entrypoint: str, command: dict, deadline: float,
                 fixtures: dict | None) -> tuple[dict, list[str]]:
    """Advance the graph with recorded host outputs, or stop at the first host request when none are given."""
    used = []
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(entrypoint, remaining)
        output = invoke(staging, entrypoint, command, remaining)
        if output.get('status') == 'complete' and isinstance(output.get('result'), dict):
            if fixtures is not None and fixtures.keys() != set(used):
                raise PackageError('用例包含本路线未调用的 Agent 节点响应')
            return output, used
        request = output.get('request')
        continuation = output.get('continuation')
        if output.get('status') != 'awaiting_agent' or not isinstance(request, dict) or not isinstance(continuation, dict):
            raise PackageError('Agent 执行器返回未知状态')
        node_id = request.get('node_id')
        if not isinstance(node_id, str) or node_id in command.get('continuation', {}).get('outputs', {}):
            raise PackageError('Agent 执行器返回无效或重复的节点请求')
        if fixtures is None:
            return output, used
        if node_id not in fixtures:
            raise PackageError(f'缺少 Agent 节点的已记录输出: {node_id}')
        continuation['outputs'][node_id] = fixtures[node_id]
        used.append(node_id)
        command['continuation'] = continuation


def _run_case(case: dict, staging: Path, entrypoint: str, timeout: int, agent_runtime: bool) -> dict:
    """Replay a case and compare canonical JSON values."""
    started = monotonic()
    result = {'name': case['name'], 'passed': False, 'expected': case['expected']}
    try:
        if agent_runtime:
            output, used = _agent_steps(staging, entrypoint, {'input': case['input']}, started + timeout,
                                        case.get('agent_outputs', {}))
            actual = output['result']
            result['fixture_nodes'] = used
        else:
            actual = invoke(staging, entrypoint, case['input'], timeout)
        result.update(actual=actual, passed=json_bytes(actual) == json_bytes(case['expected']))
    except subprocess.TimeoutExpired:
        result['error'] = f'运行超过 {timeout} 秒'
    except PackageError as exc:
        result['error'] = str(exc)
    except (ValueError, OSError):
        result['error'] = '输入无效、脚本无法启动或输出不是单个 JSON 对象'
    result['duration_ms'] = round((monotonic() - started) * 1000)
    return result


def replay(package: Path, document: dict | None, expected_hash: str | None, timeout: int = 60) -> dict:
    """Verify a trusted package before running only the entrypoint named in its contract."""
    manifest, files = read_package(package, expected_hash)
    try:
        contract = json.loads(files['references/workflow.json'])
        if not isinstance(contract, dict):
            raise ValueError('workflow contract must be an object')
        entrypoint = workflow_entry(contract, files)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        if isinstance(exc, PackageError):
            raise
        raise PackageError('缺少可回放的工作流契约') from exc
    agent_runtime = contract.get('runtime') == 'agent-dag-v1'
    if document is None:
        example = contract.get('example')
        if not isinstance(example, dict):
            raise PackageError('包内没有嵌入用例，请提供 --cases')
        document = {'cases': [{'name': 'embedded example', **example}]}
    results = []
    for case in _cases(document):
        with TemporaryDirectory(prefix='coze-replay-') as temp:
            staging = Path(temp)
            stage(files, staging)
            results.append(_run_case(case, staging, entrypoint, timeout, agent_runtime))
    count = sum(item['passed'] for item in results)
    return {'passed': count == len(results), 'cases_passed': count, 'cases_total': len(results),
            'mode': 'recorded_agent_outputs' if agent_runtime else 'local_python',
            'package_hash': manifest['package_hash'], 'migration_status': manifest.get('migration_status', 'legacy'),
            'results': results}


def add_replay_arguments(parser: argparse.ArgumentParser) -> None:
    """Use the same opt-in flags for standalone replay and installation commands."""
    parser.add_argument('--run-local-code', action='store_true', help='执行已审阅的包内 Python 代码')
    parser.add_argument('--cases', type=Path, help='源工作流用例 JSON，省略时使用包内用例')


def read_runnable_workflow(package: Path, digest: str, *, allow_review: bool = False) -> tuple[dict, dict, str]:
    """Read a pinned workflow that passed migration review and has a runnable entrypoint."""
    manifest, files = read_package(package, digest)
    allowed = {'ready', 'review'} if allow_review else {'ready'}
    if manifest.get('migration_status') not in allowed or manifest.get('package_kind') == 'tool':
        raise PackageError('运行需要已完成复核的工作流包')
    contract = json.loads(files.get('references/workflow.json', b'null'))
    if (not isinstance(contract, dict) or contract.get('runtime') != manifest.get('runtime')
            or not isinstance(contract.get('nodes'), list) or not all(isinstance(node, dict) for node in contract['nodes'])):
        raise PackageError('包中缺少有效的工作流执行计划')
    return contract, files, workflow_entry(contract, files)


def _validate_invocation(command: dict) -> None:
    """Require the file or host to supply object inputs and an optional continuation."""
    if (not isinstance(command, dict) or not {'input'} <= command.keys() <= {'input', 'continuation'}
            or not isinstance(command['input'], dict) or not isinstance(command.get('continuation', {}), dict)):
        raise PackageError('运行输入需要 input 对象及可选的 continuation 对象')


def read_invocation(path: Path) -> dict:
    """Read the same bounded input format for local and Netdisk runs."""
    with path.expanduser().open('rb') as file:
        raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise PackageError('运行输入超过 50 MiB')
    command = json.loads(raw.decode('utf-8-sig'))
    _validate_invocation(command)
    return command


def run_workflow_step(package: Path, digest: str, command: dict, timeout: int = 60, *,
                      allow_review: bool = False) -> dict:
    """Run a pinned workflow until completion or the next host request."""
    digest = digest.strip().lower()
    if not SHA256.fullmatch(digest):
        raise PackageError('需要可信渠道提供的完整包 SHA-256')
    _validate_invocation(command)
    contract, files, entrypoint = read_runnable_workflow(package, digest, allow_review=allow_review)
    with TemporaryDirectory(prefix='coze-workflow-step-') as temporary:
        staging = Path(temporary)
        stage(files, staging)
        if contract.get('runtime') != 'agent-dag-v1':
            if 'continuation' in command:
                raise PackageError('本地 Python 工作流只接受 input 对象')
            return {'status': 'complete', 'result': invoke(staging, entrypoint, command['input'], timeout)}
        output, _ = _agent_steps(staging, entrypoint, dict(command), monotonic() + timeout, None)
    return output


def run_invocation(package: Path, digest: str, command: dict, timeout: int = 60, *,
                   allow_review: bool = False) -> dict:
    """Return the CLI result and a resumable invocation when the workflow pauses."""
    digest = digest.strip().lower()
    result = run_workflow_step(package, digest, command, timeout, allow_review=allow_review)
    if 'continuation' in result:
        result['invocation'] = {'input': command['input'], 'continuation': result.pop('continuation')}
    result.update(package_hash=digest)
    return result


def run_cli(argv: list[str]) -> int:
    """Run a verified workflow ZIP or directory on a user-supplied input."""
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=run_cli.__doc__)
    parser.add_argument('package', type=Path, help='已复核的本地 Skill ZIP 或目录')
    parser.add_argument('--input-file', type=Path, required=True, help='含 input 和可选 continuation 的 UTF-8 JSON')
    parser.add_argument('--expected-hash', required=True, help='从可信渠道得到的完整包 SHA-256')
    parser.add_argument('--run-local-code', action='store_true', help='执行已审阅的包内代码')
    parser.add_argument('--timeout', type=int, default=60, help='本次运行的秒数上限')
    args = parser.parse_args(argv)
    if not args.run_local_code or args.timeout <= 0:
        parser.error('需要明确指定 --run-local-code 及正数超时')
    try:
        result = run_invocation(args.package, args.expected_hash, read_invocation(args.input_file), args.timeout)
    except subprocess.TimeoutExpired:
        print(json.dumps({'error': f'运行超过 {args.timeout} 秒'}, ensure_ascii=False), file=sys.stderr)
        return 1
    except (ValueError, OSError, RecursionError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def replay_installations(installation: dict, cases: Path | None) -> dict:
    """Replay every installed copy of the version against the same cases."""
    try:
        document = json.loads(cases.expanduser().read_text(encoding='utf-8-sig')) if cases is not None else None
    except (ValueError, OSError) as exc:
        return {'passed': False, 'targets': [], 'error': f'无法读取 --cases 用例文件：{exc}'}
    reports = []
    for path in map(Path, dict.fromkeys(installation['installed'] + installation['unchanged'])):
        try:
            report = replay(path, document, installation['package_hash'])
        except (ValueError, OSError) as exc:
            report = {'passed': False, 'error': str(exc)}
        reports.append({'path': str(path), **report})
    return {'passed': bool(reports) and all(report['passed'] for report in reports), 'targets': reports}


def main() -> int:
    """Run the local gold set with an explicit request to execute package code."""
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path, help='已审阅的本地 Skill ZIP 或目录')
    add_replay_arguments(parser)
    parser.add_argument('--expected-hash', help='从可信分享者得到的完整包哈希')
    parser.add_argument('--timeout', type=int, default=60, help='单个用例的运行时限（秒）')
    args = parser.parse_args()
    if not args.run_local_code:
        parser.error('回放会执行包内代码。审阅来源后使用 --run-local-code')
    if args.timeout <= 0:
        parser.error('--timeout needs a positive number of seconds')
    try:
        document = json.loads(args.cases.expanduser().read_text(encoding='utf-8-sig')) if args.cases else None
        result = replay(args.package, document, args.expected_hash, args.timeout)
    except (PackageError, ValueError, OSError) as exc:
        print(json.dumps({'passed': False, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(not result['passed'])


if __name__ == '__main__':
    if sys.argv[1:2] == ['run']:
        sys.exit(run_cli(sys.argv[2:]))
    sys.exit(main())
