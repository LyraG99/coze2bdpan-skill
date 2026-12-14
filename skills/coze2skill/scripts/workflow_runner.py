#!/usr/bin/env python3
"""Run a converted Coze workflow and pause with a request whenever the host Agent must act.

Read {"input": {...}, "continuation": {"outputs": {...}}} on stdin and print one JSON object:
{"status": "complete", "result": {...}} or {"status": "awaiting_agent", "request": {...}, "continuation": {...}}.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / 'references' / 'workflow.json'
NODE_TIMEOUT = 60
VARIABLE = re.compile(r'\{\{\s*([\w.]+)\s*\}\}')
LOCAL_OPS = {'eq', 'ne', 'gt', 'ge', 'lt', 'le', 'len_gt', 'len_ge', 'len_lt', 'len_le',
             'contains', 'not_contains', 'is_empty', 'not_empty', 'is_true', 'is_false'}


class WorkflowError(Exception):
    """The input, contract or a local node cannot complete."""


def _lookup(value, path: list[str]):
    for key in path:
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        else:
            return None
    return value


def resolve(binding: dict, results: dict):
    if 'value' in binding:
        return binding['value']
    source = results.get(binding.get('from'))
    return None if source is None else _lookup(source, binding.get('path', []))


def resolve_all(bindings: dict, results: dict) -> dict:
    return {name: resolve(binding, results) for name, binding in bindings.items()}


def render(template: str, values: dict) -> str:
    """Replace {{name}} or {{name.field}} once; strings are inserted as text, other values as JSON."""
    def substitute(match: re.Match) -> str:
        name, *path = match[1].split('.')
        if name not in values:
            return match[0]
        value = _lookup(values[name], path)
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return VARIABLE.sub(substitute, template or '')


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _equal(left, right) -> bool:
    if isinstance(left, (int, float, str)) and isinstance(right, (int, float, str)) and type(left) is not type(right):
        a, b = _number(left), _number(right)
        if a is not None and b is not None:
            return a == b
    return left == right


def _length(value):
    return len(value) if isinstance(value, (str, list, dict)) else None


def compare(op: str, left, right) -> bool:
    if op == 'eq':
        return _equal(left, right)
    if op == 'ne':
        return not _equal(left, right)
    if op in {'is_empty', 'not_empty'}:
        empty = left is None or left == '' or left == [] or left == {}
        return empty if op == 'is_empty' else not empty
    if op == 'is_true':
        return left is True
    if op == 'is_false':
        return left is False
    if op in {'contains', 'not_contains'}:
        if isinstance(left, str):
            found = isinstance(right, str) and right in left
        elif isinstance(left, (list, dict)):
            found = right in left
        else:
            found = False
        return found if op == 'contains' else not found
    a, b = (_length(left), _number(right)) if op.startswith('len_') else (_number(left), _number(right))
    if a is None or b is None:
        return False
    kind = op.removeprefix('len_')
    return {'gt': a > b, 'ge': a >= b, 'lt': a < b, 'le': a <= b}[kind]


def local_condition(node: dict) -> bool:
    groups = node.get('selector_branches')
    return isinstance(groups, list) and bool(groups) and all(
        group.get('logic') in {'and', 'or'} and group.get('conditions')
        and all(clause.get('op') in LOCAL_OPS for clause in group['conditions'])
        for group in groups)


def ports(node: dict) -> list[str]:
    count = len(node.get('selector_branches') or [])
    return ['true', *(f'true_{index}' for index in range(1, count)), 'false']


def evaluate_condition(node: dict, results: dict) -> str:
    for port, group in zip(ports(node), node['selector_branches']):
        checks = (compare(clause['op'], resolve(clause['left'], results),
                          resolve(clause['right'], results) if 'right' in clause else None)
                  for clause in group['conditions'])
        if (all if group['logic'] == 'and' else any)(checks):
            return port
    return 'false'


def start_values(node: dict, supplied: dict) -> dict:
    schema = node.get('input_schema') or {}
    if not schema:
        return dict(supplied)
    values = {}
    for name, field in schema.items():
        value = supplied.get(name)
        if value is None or (value == '' and field.get('default_on_empty_string')):
            value = field.get('default_value', value)
        if value is None and field.get('required'):
            raise WorkflowError(f'缺少必填输入 {name}')
        values[name] = value
    return values


def run_code(node: dict, inputs: dict) -> dict:
    script = ROOT / node['artifact']
    try:
        process = subprocess.run([sys.executable, '-X', 'utf8', str(script)], cwd=ROOT,
                                 input=json.dumps(inputs, ensure_ascii=False, allow_nan=False),
                                 capture_output=True, encoding='utf-8', timeout=NODE_TIMEOUT, check=False)
    except subprocess.TimeoutExpired as exc:
        raise WorkflowError(f'代码节点 {node["id"]} 运行超过 {NODE_TIMEOUT} 秒') from exc
    if process.returncode:
        detail = (process.stderr.strip().splitlines() or ['无错误输出'])[-1]
        raise WorkflowError(f'代码节点 {node["id"]} 运行失败：{detail[:300]}')
    output = json.loads(process.stdout.strip().splitlines()[-1])
    if not isinstance(output, dict):
        raise WorkflowError(f'代码节点 {node["id"]} 需要返回 JSON 对象')
    return output


def host_request(node: dict, inputs: dict, results: dict) -> dict:
    """Describe exactly what the host Agent must do for this node."""
    kind = node['type']
    request = {'node_id': node['id'], 'type': kind, 'name': node.get('name', node['id']), 'input': inputs}
    if 'output_schema' in node:
        request['output_schema'] = node['output_schema']
    if kind == 'llm':
        request['system_prompt'] = render(node.get('system_prompt', ''), inputs)
        request['user_prompt'] = render(node.get('user_prompt', ''), inputs)
        request['instruction'] = '按 system_prompt 和 user_prompt 完成这一步模型调用，返回符合 output_schema 的 JSON 对象。'
    elif kind == 'plugin':
        request['instruction'] = '用你可以调用的、与该扣子插件等价的工具，以 input 为参数调用，返回符合 output_schema 的 JSON 对象。'
    elif kind == 'condition':
        branches = []
        for port, group in zip(ports(node), node.get('selector_branches') or []):
            clauses = [{'op': clause.get('op'), 'left': resolve(clause.get('left', {}), results),
                        **({'right': resolve(clause['right'], results)} if 'right' in clause else {})}
                       for clause in group.get('conditions', [])]
            branches.append({'port': port, 'logic': group.get('logic'), 'conditions': clauses})
        request['branches'] = branches
        request['instruction'] = '按顺序判断 branches，返回 {"branch": "<第一个命中的 port>"}；都不命中时返回 {"branch": "false"}。'
    elif kind == 'code':
        request['instruction'] = f'以 input 作为 args.params 执行这段 {node.get("language", "")} 代码的 main 函数，返回其 JSON 对象结果。'
    else:
        request['instruction'] = '按 config 中的扣子节点配置处理 input，返回符合 output_schema 的 JSON 对象。'
    for key in ('model', 'source_tools', 'source_knowledge', 'plugin_id', 'tool_id', 'api_name', 'mcp_server',
                'mcp_tool', 'credential_type', 'language', 'code', 'config', 'blocks', 'edges', 'workflow_id'):
        if key in node:
            request[key] = node[key]
    if node.get('host_instruction'):
        request['instruction'] = node['host_instruction']
    return request


def topological_order(nodes: dict, edges: list[dict]) -> list[str]:
    degree = {node_id: 0 for node_id in nodes}
    children = {node_id: [] for node_id in nodes}
    for edge in edges:
        degree[edge['target']] += 1
        children[edge['source']].append(edge['target'])
    pending = [node_id for node_id in nodes if degree[node_id] == 0]
    order = []
    while pending:
        node_id = pending.pop(0)
        order.append(node_id)
        for child in children[node_id]:
            degree[child] -= 1
            if degree[child] == 0:
                pending.append(child)
    if len(order) != len(nodes):
        raise WorkflowError('工作流连线存在环，无法确定执行顺序')
    return order


def run(command: dict) -> dict:
    supplied = command.get('input')
    continuation = command.get('continuation') or {}
    provided = continuation.get('outputs', {}) if isinstance(continuation, dict) else None
    if not isinstance(supplied, dict) or not isinstance(provided, dict):
        raise WorkflowError('需要 input 对象和可选的 continuation.outputs 对象')
    contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
    nodes = {node['id']: node for node in contract['nodes']}
    edges = contract['edges']
    incoming = {node_id: [] for node_id in nodes}
    for edge in edges:
        incoming[edge['target']].append(edge)
    results, selected, active = {}, {}, set()
    for node_id in topological_order(nodes, edges):
        node = nodes[node_id]
        kind = node['type']
        reached = kind == 'start' or any(
            edge['source'] in active and (edge['source'] not in selected or edge.get('source_port') == selected[edge['source']])
            for edge in incoming[node_id])
        if not reached:
            continue
        active.add(node_id)
        if kind == 'start':
            results[node_id] = start_values(node, supplied)
            continue
        inputs = resolve_all(node.get('bindings', {}), results)
        if kind == 'end':
            if node.get('answer_template') is not None:
                return {'status': 'complete', 'result': {'output': render(node['answer_template'], inputs)}}
            return {'status': 'complete', 'result': inputs}
        if kind == 'code' and node.get('runnable') is True:
            results[node_id] = run_code(node, inputs)
        elif kind == 'condition' and local_condition(node):
            selected[node_id] = evaluate_condition(node, results)
        elif node_id in provided:
            output = provided[node_id]
            if not isinstance(output, dict):
                raise WorkflowError(f'节点 {node_id} 由 AI 返回的结果需要是 JSON 对象')
            if kind == 'condition':
                if output.get('branch') not in ports(node):
                    raise WorkflowError(f'条件节点 {node_id} 需要返回 branch：{", ".join(ports(node))}')
                selected[node_id] = output['branch']
            else:
                results[node_id] = output
        else:
            return {'status': 'awaiting_agent', 'request': host_request(node, inputs, results),
                    'continuation': {'outputs': provided}}
    raise WorkflowError('流程没有到达结束节点')


def main() -> int:
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    try:
        command = json.load(sys.stdin)
        if not isinstance(command, dict):
            raise WorkflowError('标准输入需要 JSON 对象')
        output = run(command)
    except (WorkflowError, ValueError, KeyError, OSError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
