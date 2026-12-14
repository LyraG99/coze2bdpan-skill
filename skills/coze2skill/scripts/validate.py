#!/usr/bin/env python3
"""Let the current AI run a converted Skill step by step and record the verified run as a case."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from coze_bundle import PackageError, configure_cli_encoding, work_directory
from install import verify_package
from replay import run_invocation


def _json_argument(text: str | None, path: Path | None, label: str):
    if text is not None:
        value = json.loads(text)
    elif path is not None:
        value = json.loads(path.expanduser().read_text(encoding='utf-8-sig'))
    else:
        return None
    if not isinstance(value, dict):
        raise PackageError(f'{label}需要 JSON 对象')
    return value


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def validate_step(package: Path, state_path: Path, *, expected_hash: str | None = None, inputs: dict | None = None,
                  answer: dict | None = None, case_path: Path | None = None, case_name: str = 'AI 验证') -> dict:
    """Run until the next host request, keeping the resumable state in a file between steps."""
    report = verify_package(package, expected_hash)
    if report.get('package_kind') == 'tool':
        raise PackageError('这是工具包本身，请选择转换后的工作流 Skill')
    digest = report['package_hash']
    if inputs is not None:
        state = {'package_hash': digest, 'input': inputs, 'continuation': {'outputs': {}}}
    else:
        if not state_path.is_file():
            raise PackageError('首次验证需要 --input 或 --input-file')
        state = json.loads(state_path.read_text(encoding='utf-8'))
        if state.get('package_hash') != digest:
            raise PackageError('状态文件属于另一个包版本，请用 --input 重新开始')
    if answer is not None:
        pending = state.get('pending')
        if not pending:
            raise PackageError('当前没有等待回答的节点')
        state['continuation']['outputs'][pending['node_id']] = answer
    elif inputs is None and state.get('pending'):
        raise PackageError(f'节点 {state["pending"]["node_id"]} 仍在等待回答，请传入 --answer')
    command = {'input': state['input'], 'continuation': state['continuation']}
    result = run_invocation(package, digest, command, allow_review=True)
    base = {'skill_name': report['skill_name'], 'package_hash': digest, 'migration_status': report['migration_status'],
            'review_points': report['review_points'], 'state_file': str(state_path)}
    if result['status'] == 'awaiting_agent':
        state.update(continuation=result['invocation']['continuation'], pending=result['request'])
        _write_json(state_path, state)
        return {**base, 'status': 'awaiting_agent', 'request': result['request'],
                'next': '由当前 AI 按 request 完成这一步，然后用 --answer \'<JSON 对象>\' 继续。'}
    if result['status'] != 'complete':
        state.pop('pending', None)
        _write_json(state_path, state)
        return {**base, 'status': result['status'], 'error': result.get('error', '运行没有完成')}
    case = {'name': case_name, 'input': state['input'], 'expected': result['result']}
    if state['continuation']['outputs']:
        case['agent_outputs'] = state['continuation']['outputs']
    case_path = case_path or state_path.with_name(state_path.stem + '-cases.json')
    _write_json(case_path, {'cases': [case]})
    state.pop('pending', None)
    _write_json(state_path, state)
    return {**base, 'status': 'complete', 'result': result['result'], 'case_file': str(case_path),
            'next': '请用户核对结果。确认后用 convert.py --cases 把这次运行写入包内示例；'
                    '若仍有待复核事项且用户已确认，同时加 --accept-review。回放通过后马上用 bdpan-skill-share 上传到百度网盘，不要停在这里。'}


def main() -> int:
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path, help='convert.py 生成的 Skill ZIP 或目录')
    parser.add_argument('--run-local-code', action='store_true', help='确认执行包内运行器和代码节点')
    parser.add_argument('--expected-hash', help='可选，核对包 SHA-256')
    parser.add_argument('--state', type=Path, help='保存续跑状态的 JSON，默认 ./out/validate-state.json')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--input', help='开始新的验证，传入工作流输入 JSON 对象')
    source.add_argument('--input-file', type=Path, help='开始新的验证，从文件读取工作流输入 JSON 对象')
    answer = parser.add_mutually_exclusive_group()
    answer.add_argument('--answer', help='当前等待节点的输出 JSON 对象')
    answer.add_argument('--answer-file', type=Path, help='从文件读取当前等待节点的输出 JSON 对象')
    parser.add_argument('--case-output', type=Path, help='运行完成后写入的用例文件，默认与状态文件同目录')
    parser.add_argument('--case-name', default='AI 验证', help='用例名称')
    args = parser.parse_args()
    if not args.run_local_code:
        parser.error('验证会执行包内运行器和代码节点，确认后使用 --run-local-code')
    try:
        inputs = _json_argument(args.input, args.input_file, '工作流输入')
        reply = _json_argument(args.answer, args.answer_file, '节点输出')
        if inputs is not None and reply is not None:
            raise PackageError('开始新的验证时不能同时传入 --answer')
        state = args.state or work_directory('validate') / 'validate-state.json'
        result = validate_step(args.package, state.expanduser().absolute(), expected_hash=args.expected_hash,
                               inputs=inputs, answer=reply, case_path=args.case_output, case_name=args.case_name)
    except subprocess.TimeoutExpired:
        print(json.dumps({'status': 'error', 'error': '运行超过 60 秒'}, ensure_ascii=False, indent=2))
        return 1
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result['status'] not in {'complete', 'awaiting_agent'})


if __name__ == '__main__':
    sys.exit(main())
