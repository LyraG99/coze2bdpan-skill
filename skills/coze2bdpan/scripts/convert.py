#!/usr/bin/env python3
"""Convert a Coze workflow (extension intermediate JSON or Coze export ZIP) into a verified Skill ZIP."""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import re
import sys
import sysconfig
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from coze_bundle import (HASH_ALGORITHM, MAX_BYTES, REVIEW_REPORT, SKILL_NAME, TOOL_ENTRIES, PackageError,
                         configure_cli_encoding, finish_package, json_bytes, read_package, skill_name, work_directory,
                         write_archive, write_once)
from coze_export import is_coze_export, read_coze_export
from install import verify_package
from replay import _cases
from workflow_runner import WorkflowError, topological_order

RUNNER = Path(__file__).with_name('workflow_runner.py')
RUNNER_PATH = 'scripts/run_workflow.py'
VALUE_TYPES = {'string', 'integer', 'float', 'number', 'boolean', 'object', 'array', 'list'}
OPERATORS = {1: 'eq', 2: 'ne', 3: 'len_gt', 4: 'len_ge', 5: 'len_lt', 6: 'len_le', 7: 'contains',
             8: 'not_contains', 9: 'is_empty', 10: 'not_empty', 11: 'is_true', 12: 'is_false',
             13: 'gt', 14: 'ge', 15: 'lt', 16: 'le'}
UNARY = {'is_empty', 'not_empty', 'is_true', 'is_false'}
LOGIC = {1: 'or', 2: 'and'}
SKIPPED_TYPES = {'comment'}
OVERRIDE_KEYS = {'system_prompt', 'user_prompt', 'host_instruction', 'mcp_server', 'mcp_tool'}
REDACTED = '<REDACTED_CREDENTIAL>'
ADAPTER = '''

# Adapter for the Coze main(args) contract.
if __name__ == '__main__':
    import asyncio
    import contextlib
    import inspect
    import json
    import sys
    from types import SimpleNamespace

    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    params = json.load(sys.stdin)
    if not isinstance(params, dict):
        raise ValueError('Expected a JSON object on stdin')
    with contextlib.redirect_stdout(sys.stderr):
        result = main(SimpleNamespace(params=params))
        if inspect.isawaitable(result):
            result = asyncio.run(result)
    if not isinstance(result, dict):
        raise ValueError('Expected a JSON object from main(args)')
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
'''
STDLIB_DIRS = {Path(sysconfig.get_paths()[key]).resolve() for key in ('stdlib', 'platstdlib')}


def is_stdlib_module(name: str) -> bool:
    if hasattr(sys, 'stdlib_module_names'):
        return name in sys.stdlib_module_names
    # Python 3.9 has no stdlib_module_names, so locate the module instead.
    if name in sys.builtin_module_names:
        return True
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    if spec is None or not spec.origin:
        return False
    if spec.origin in {'built-in', 'frozen'}:
        return True
    origin = Path(spec.origin).resolve()
    return 'site-packages' not in origin.parts and any(origin.is_relative_to(path) for path in STDLIB_DIRS)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ''


def read_intermediate(path: Path) -> dict:
    """Read the extension's export or a Coze export ZIP and check the fields the converter relies on."""
    path = path.expanduser()
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise PackageError('请提供浏览器插件导出的中间 JSON，或扣子导出的工作流 ZIP（不超过 50 MiB）')
    if zipfile.is_zipfile(path):
        if not is_coze_export(path):
            raise PackageError('这个 ZIP 不是扣子导出的工作流（缺少 MANIFEST.yml）；如果是本地 Skill，请用 pack.py（方式二）')
        data = read_coze_export(path)
    else:
        try:
            data = json.loads(path.read_bytes().decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError) as exc:
            raise PackageError('中间 JSON 不是合法的 UTF-8 JSON') from exc
    if (not isinstance(data, dict) or not _text(data.get('source_workflow_id'))
            or not isinstance(data.get('nodes'), list) or not data['nodes']
            or not all(isinstance(node, dict) and _text(node.get('id')) for node in data['nodes'])
            or not isinstance(data.get('edges'), list)):
        raise PackageError('中间 JSON 需要 source_workflow_id、非空 nodes 和 edges')
    return data


def read_overrides(path: Path | None) -> dict:
    if path is None:
        return {}
    overrides = json.loads(path.expanduser().read_text(encoding='utf-8-sig'))
    if not isinstance(overrides, dict) or overrides.keys() - {'name', 'description', 'nodes'}:
        raise PackageError('覆盖文件只支持 name、description 和 nodes')
    nodes = overrides.get('nodes', {})
    if (not isinstance(nodes, dict) or any(not isinstance(item, dict) or item.keys() - OVERRIDE_KEYS
                                            or not all(isinstance(value, str) for value in item.values())
                                            for item in nodes.values())):
        raise PackageError(f'覆盖文件的 nodes 需要按节点 ID 提供字符串字段：{", ".join(sorted(OVERRIDE_KEYS))}')
    return overrides


def default_skill_name(data: dict) -> str:
    base = re.sub(r'[^a-z0-9]+', '-', _text(data.get('name')).lower()).strip('-')
    if not base:
        base = 'coze-workflow-' + re.sub(r'[^a-z0-9]+', '-', data['source_workflow_id'].lower()).strip('-')
    return base[:64].rstrip('-')


def _value_type(kind) -> str:
    return kind if kind in VALUE_TYPES else 'string' if not kind else 'object'


def _literal(spec: dict):
    kind, content = spec.get('type'), (spec.get('value') or {}).get('content')
    if not isinstance(content, str):
        return content
    try:
        if kind == 'integer' and re.fullmatch(r'-?\d+', content):
            return int(content)
        if kind in {'float', 'number'}:
            return float(content)
        if kind == 'boolean' and content in {'true', 'false'}:
            return content == 'true'
        if kind in {'object', 'list', 'array'} and content.strip()[:1] in {'{', '['}:
            return json.loads(content)
    except ValueError:
        pass
    return content


class Converter:
    """Build the agent-dag-v1 contract, runner scripts and review points from one export."""

    def __init__(self, data: dict, overrides: dict):
        self.data = data
        self.overrides = overrides.get('nodes', {})
        self.review: list[str] = [note for note in data.get('review_notes') or [] if isinstance(note, str)]
        self.scripts: dict[str, bytes] = {}
        self.credentials: set[str] = set()
        self.node_ids = {node['id'] for node in data['nodes'] if self._source_type(node) not in SKIPPED_TYPES}
        unknown = self.overrides.keys() - self.node_ids
        if unknown:
            raise PackageError(f'覆盖文件引用了不存在的节点：{", ".join(sorted(unknown))}')

    @staticmethod
    def _source_type(node: dict) -> str:
        return _text(node.get('source_type')) or _text(node.get('type'))

    @staticmethod
    def _label(node: dict) -> str:
        return f'「{node.get("name") or node["id"]}」({node["id"]})'

    def binding(self, spec, where: str) -> dict:
        value = spec.get('value') if isinstance(spec, dict) else None
        if not isinstance(value, dict):
            return {'value': None}
        if value.get('type') == 'ref':
            content = value.get('content') if isinstance(value.get('content'), dict) else {}
            if (content.get('source') == 'block-output' and content.get('blockID') in self.node_ids
                    and _text(content.get('name'))):
                return {'from': content['blockID'], 'path': content['name'].split('.')}
            self.review.append(f'{where} 引用了全局变量或未知来源，目标环境需要另行提供该值。')
            return {'value': None}
        literal = _literal(spec)
        if isinstance(literal, str) and REDACTED in literal:
            self.review.append(f'{where} 含已脱敏的凭据，需要在目标环境配置。')
        return {'value': literal}

    def bindings(self, node: dict) -> tuple[dict, dict]:
        """Return bindings and their declared types from canvas inputs or normalized references."""
        result, types = {}, {}
        params = (node.get('inputs') or {}).get('inputParameters') if isinstance(node.get('inputs'), dict) else None
        if isinstance(params, list):
            for item in params:
                if isinstance(item, dict) and _text(item.get('name')):
                    spec = item.get('input') if isinstance(item.get('input'), dict) else {}
                    result[item['name']] = self.binding(spec, f'节点{self._label(node)}的输入 {item["name"]}')
                    types[item['name']] = _value_type(spec.get('type'))
            return result, types
        for item in node.get('input_parameters') or []:
            reference = item.get('reference') or {}
            if _text(item.get('name')) and reference.get('node_id') in self.node_ids and _text(reference.get('field')):
                result[item['name']] = {'from': reference['node_id'], 'path': reference['field'].split('.')}
                types[item['name']] = _value_type(item.get('type'))
        return result, types

    @staticmethod
    def output_schema(node: dict) -> dict:
        items = node.get('outputs') if isinstance(node.get('outputs'), list) else node.get('output_parameters') or []
        return {item['name']: _value_type(item.get('type')) for item in items
                if isinstance(item, dict) and _text(item.get('name'))}

    @staticmethod
    def canvas_literal(entries, *names):
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and entry.get('name') in names:
                value = (entry.get('input') or {}).get('value') or {}
                if value.get('type') == 'literal':
                    return value.get('content')
        return None

    def start(self, node: dict, base: dict) -> dict:
        schema = {}
        items = node.get('outputs') if isinstance(node.get('outputs'), list) else node.get('output_parameters') or []
        for item in items:
            if isinstance(item, dict) and _text(item.get('name')):
                field = {'type': _value_type(item.get('type')), 'required': item.get('required') is True}
                default = item.get('defaultValue', item.get('default_value'))
                if default not in (None, ''):
                    field['default_value'] = default
                schema[item['name']] = field
        return {**base, 'input_schema': schema}

    def end(self, node: dict, base: dict) -> tuple[dict, dict]:
        bindings, types = self.bindings(node)
        result = {**base, 'bindings': bindings}
        inputs = node.get('inputs') if isinstance(node.get('inputs'), dict) else {}
        if inputs.get('terminatePlan') == 'useAnswerContent':
            template = inputs.get('content')
            template = _literal(template) if isinstance(template, dict) else template
            result['answer_template'] = template if isinstance(template, str) else ''
            return result, {'output': {'type': 'string'}}
        return result, {name: {'type': kind} for name, kind in types.items()}

    def llm(self, node: dict, base: dict) -> dict:
        bindings, _ = self.bindings(node)
        system = _text(node.get('system_prompt'))
        user = _text(node.get('user_prompt')) or ('' if 'system_prompt' in node else _text(node.get('prompt')))
        result = {**base, 'system_prompt': system, 'user_prompt': user, 'prompt_template': True,
                  'bindings': bindings, 'output_schema': self.output_schema(node)}
        result.update(self.overrides.get(node['id'], {}))
        inputs = node.get('inputs') if isinstance(node.get('inputs'), dict) else {}
        model = self.canvas_literal(inputs.get('llmParam'), 'modelName', 'modleName') or _text(node.get('model'))
        if model:
            result['model'] = model
        functions = inputs.get('fcParam') if isinstance(inputs.get('fcParam'), dict) else {}
        tools = [{key: entry[key] for key in ('plugin_id', 'api_id', 'api_name') if entry.get(key)}
                 for entry in (functions.get('pluginFCParam') or {}).get('pluginList') or [] if isinstance(entry, dict)]
        knowledge = [entry.get('id') for entry in (functions.get('knowledgeFCParam') or {}).get('knowledgeList') or []
                     if isinstance(entry, dict) and entry.get('id')]
        workflows = (functions.get('workflowFCParam') or {}).get('workflowList') or []
        label = self._label(node)
        if not result['system_prompt'] and not result['user_prompt']:
            self.review.append(f'模型节点{label}的系统提示词和用户提示词都为空，请在扣子编辑器核对，或用 --overrides 补齐。')
        for prompt in (result['system_prompt'], result['user_prompt']):
            for name in re.findall(r'\{\{\s*([\w]+)', prompt):
                if name not in bindings:
                    self.review.append(f'模型节点{label}的提示词变量 {name} 没有对应的输入绑定。')
        if tools:
            result['source_tools'] = tools
            names = '、'.join(tool.get('api_name') or tool.get('api_id', '?') for tool in tools)
            self.review.append(f'模型节点{label}在扣子中挂载了工具 {names}，目标 AI 需要提供等价工具。')
        if knowledge:
            result['source_knowledge'] = knowledge
            self.review.append(f'模型节点{label}挂载了知识库，原文没有随中间 JSON 导出。')
        if workflows:
            self.review.append(f'模型节点{label}挂载了 {len(workflows)} 个工作流工具，需要在目标 AI 中提供等价能力。')
        if REDACTED in result['system_prompt'] + result['user_prompt']:
            self.review.append(f'模型节点{label}的提示词含已脱敏的凭据。')
        return result

    def code(self, node: dict, base: dict) -> dict:
        bindings, _ = self.bindings(node)
        language, source = _text(node.get('language')).lower(), node.get('code') or ''
        result = {**base, 'language': language or 'unknown', 'bindings': bindings,
                  'output_schema': self.output_schema(node)}
        label = self._label(node)
        if REDACTED in source:
            self.review.append(f'代码节点{label}含已脱敏的凭据，需要改为从目标环境读取。')
        if language == 'python' and source.strip():
            body = '\n'.join(line for line in source.splitlines() if not line.startswith('from __future__ import'))
            script = f'from __future__ import annotations\n\n{body.rstrip()}\n{ADAPTER}'
            try:
                ast.parse(script)
                tree = ast.parse(body)
            except SyntaxError as exc:
                self.review.append(f'代码节点{label}的 Python 语法无法解析（第 {exc.lineno} 行），已改由宿主 AI 执行。')
            else:
                imported = ({alias.name.split('.')[0] for item in ast.walk(tree)
                             if isinstance(item, ast.Import) for alias in item.names}
                            | {item.module.split('.')[0] for item in ast.walk(tree)
                               if isinstance(item, ast.ImportFrom) and item.module and item.level == 0})
                third_party = sorted(name for name in imported if not is_stdlib_module(name))
                if third_party:
                    self.review.append(f'代码节点{label}依赖第三方库 {", ".join(third_party)}，目标环境需要先安装。')
                artifact = 'scripts/nodes/node_' + re.sub(r'[^A-Za-z0-9_]', '_', node['id']) + '.py'
                self.scripts[artifact] = script.encode('utf-8')
                return {**result, 'artifact': artifact, 'runnable': True}
        elif language != 'python':
            self.review.append(f'代码节点{label}使用 {language or "未知语言"}，将交给宿主 AI 执行，请核对结果。')
        return {**result, 'code': source, 'runnable': False}

    def condition(self, node: dict, base: dict) -> dict:
        label = self._label(node)
        branches = (node.get('inputs') or {}).get('branches') if isinstance(node.get('inputs'), dict) else None
        if not isinstance(branches, list) or not branches:
            self.review.append(f'条件节点{label}缺少可识别的分支配置，将交给宿主 AI 判断。')
            return {**base, 'selector_branches': []}
        groups = []
        for index, branch in enumerate(branches, 1):
            condition = branch.get('condition') if isinstance(branch, dict) else None
            condition = condition if isinstance(condition, dict) else {}
            logic = LOGIC.get(condition.get('logic'))
            if logic is None:
                self.review.append(f'条件节点{label}第 {index} 个分支的组合逻辑无法识别，按「且」处理。')
                logic = 'and'
            clauses = []
            for item in condition.get('conditions') or []:
                if not isinstance(item, dict):
                    continue
                code = item.get('operator')
                op = OPERATORS.get(code)
                if op is None:
                    self.review.append(f'条件节点{label}使用了未识别的运算符 {code}，将交给宿主 AI 判断。')
                    op = f'coze_operator_{code}'
                where = f'条件节点{label}第 {index} 个分支'
                clause = {'op': op, 'left': self.binding((item.get('left') or {}).get('input'), where)}
                if op not in UNARY:
                    clause['right'] = self.binding((item.get('right') or {}).get('input'), where)
                clauses.append(clause)
            groups.append({'logic': logic, 'conditions': clauses})
        return {**base, 'selector_branches': groups}

    def plugin(self, node: dict, base: dict) -> dict:
        bindings, _ = self.bindings(node)
        inputs = node.get('inputs') if isinstance(node.get('inputs'), dict) else {}
        result = {**base, 'bindings': bindings, 'output_schema': self.output_schema(node)}
        for key in ('plugin_id', 'tool_id', 'mcp_server', 'mcp_tool', 'credential_type'):
            if _text(node.get(key)):
                result[key] = node[key]
        api_name = self.canvas_literal(inputs.get('apiParam'), 'apiName')
        if api_name:
            result['api_name'] = api_name
        result.update(self.overrides.get(node['id'], {}))
        if result.get('credential_type') not in (None, '', 'none'):
            self.credentials.add(result['credential_type'])
        if not (result.get('mcp_server') and result.get('mcp_tool')):
            self.review.append(f'插件节点{self._label(node)}调用扣子插件 {api_name or result.get("plugin_id", "")}，'
                               '目标 AI 需要提供等价工具（或在 --overrides 中指定 mcp_server 和 mcp_tool）。')
        return result

    def host(self, node: dict, base: dict, kind: str) -> dict:
        bindings, _ = self.bindings(node)
        config = {key: value for key, value in (node.get('inputs') or {}).items() if key != 'inputParameters'} \
            if isinstance(node.get('inputs'), dict) else {}
        result = {**base, 'type': kind, 'host_executed': True, 'bindings': bindings,
                  'output_schema': self.output_schema(node), 'config': config}
        for key in ('blocks', 'edges', 'workflow_id'):
            if key in node:
                result[key] = node[key]
        label = self._label(node)
        if kind == 'knowledge_retrieval':
            self.review.append(f'知识库节点{label}的原文没有随中间 JSON 导出，宿主 AI 需要提供等价检索。')
        elif kind == 'coze_sub_workflow':
            self.review.append(f'子工作流节点{label}（{node.get("workflow_id", "?")}）没有随包，请先单独转换并由宿主 AI 调用。')
        else:
            self.review.append(f'节点{label}的类型 {kind} 没有本地实现，将交给宿主 AI 按 config 执行，请核对。')
        return result

    def convert_node(self, node: dict) -> tuple[dict, dict | None]:
        kind = self._source_type(node)
        base = {'id': node['id'], 'type': kind, 'name': _text(node.get('name')) or node['id']}
        override = self.overrides.get(node['id'], {})
        if kind == 'start':
            return self.start(node, base), None
        if kind == 'end':
            return self.end(node, base)
        if kind == 'llm':
            return self.llm(node, base), None
        if kind == 'code':
            return {**self.code(node, base), **override}, None
        if kind == 'condition':
            return {**self.condition(node, base), **override}, None
        if kind == 'plugin':
            return self.plugin(node, base), None
        mapped = 'coze_sub_workflow' if kind == 'sub_workflow' else kind or 'unknown'
        return {**self.host(node, base, mapped), **override}, None

    def contract(self) -> dict:
        nodes, outputs = [], {}
        for raw in self.data['nodes']:
            if self._source_type(raw) in SKIPPED_TYPES:
                continue
            node, end_outputs = self.convert_node(raw)
            nodes.append(node)
            if end_outputs is not None and not outputs:
                outputs = end_outputs
        kinds = {node['id']: node['type'] for node in nodes}
        starts = [node for node in nodes if node['type'] == 'start']
        ends = [node for node in nodes if node['type'] == 'end']
        if len(starts) != 1 or not ends:
            raise PackageError('工作流需要一个开始节点和至少一个结束节点')
        edges = []
        for raw in self.data['edges']:
            source, target = raw.get('source'), raw.get('target')
            if source not in kinds or target not in kinds:
                continue
            edge = {'source': source, 'target': target}
            if kinds[source] == 'condition':
                port = _text(raw.get('source_port')) or _text(raw.get('label'))
                if not port:
                    self.review.append(f'条件节点 {source} 的一条连线缺少分支端口。')
                edge['source_port'] = port
            if edge not in edges:
                edges.append(edge)
        contract = {
            'runtime': 'agent-dag-v1',
            'name': _text(self.data.get('name')) or self.data['source_workflow_id'],
            'source_workflow_id': self.data['source_workflow_id'],
            'inputs': starts[0]['input_schema'],
            'outputs': outputs,
            'nodes': nodes,
            'edges': edges,
        }
        if _text(self.data.get('source_format')):
            contract['source_format'] = self.data['source_format']
        if len(ends) > 1:
            contract['alternate_ends'] = True
        return contract


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r'~+', text)), default=0)
    return '~' * max(3, longest + 1)


def _describe_binding(binding: dict, names: dict) -> str:
    if 'value' in binding:
        return f'固定值 `{json.dumps(binding["value"], ensure_ascii=False)}`'
    return f'{names.get(binding["from"], binding["from"])}.{".".join(binding["path"])}'


def skill_markdown(name: str, description: str, contract: dict, review: list[str], accepted: bool) -> str:
    names = {node['id']: node['name'] for node in contract['nodes']}
    lines = ['---', f'name: {name}', f'description: {json.dumps(description, ensure_ascii=False)}', '---', '',
             f'# {contract["name"]}', '',
             f'本 Skill 由扣子（Coze）工作流 `{contract["source_workflow_id"]}` 转换而来。执行顺序、字段绑定和节点参数以 '
             '[workflow.json](references/workflow.json) 为准。', '', '## 输入', '']
    if contract['inputs']:
        for field, spec in contract['inputs'].items():
            required = '必填' if spec.get('required') else '可选'
            default = f'，默认 `{json.dumps(spec["default_value"], ensure_ascii=False)}`' if 'default_value' in spec else ''
            lines.append(f'- `{field}`（{spec["type"]}，{required}{default}）')
    else:
        lines.append('- 工作流没有声明入参，按 JSON 对象传入用户提供的内容。')
    indexed = {node['id']: node for node in contract['nodes']}
    try:
        ordered = [indexed[node_id] for node_id in topological_order(indexed, contract['edges'])]
    except WorkflowError:
        ordered = contract['nodes']
    lines += ['', '## 运行方式', '',
              '在本 Skill 目录执行运行器，标准输入传入一个 JSON 对象。运行器只依赖 Python 3.9+ 标准库。', '',
              '~~~bash', "echo '{\"input\": {<按上方字段填写>}}' | python3 scripts/run_workflow.py", '~~~', '',
              '- 返回 `status` 为 `complete` 时，`result` 就是工作流输出。',
              '- 返回 `awaiting_agent` 时，由你（当前 AI）按 `request.instruction` 完成这一步：模型节点按 '
              '`system_prompt` 和 `user_prompt` 生成符合 `output_schema` 的 JSON 对象；插件节点用等价工具调用；'
              '条件节点返回 `{"branch": "<端口>"}`。',
              '- 把这一步的结果写入 `continuation.outputs["<request.node_id>"]`，再把 '
              '`{"input": 原输入, "continuation": 更新后的 continuation}` 传给运行器，重复直到 `complete`。',
              '- 运行器报错时把错误告诉用户；无法运行 Python 时，按下面的步骤手动执行。', '', '## 流程步骤', '']
    for index, node in enumerate(ordered, 1):
        lines.append(f'{index}. **{node["name"]}**（{node["type"]}，`{node["id"]}`）')
        for field, binding in node.get('bindings', {}).items():
            lines.append(f'   - 输入 `{field}` ← {_describe_binding(binding, names)}')
        for key, label in (('system_prompt', '系统提示词'), ('user_prompt', '用户提示词')):
            if node.get(key):
                fence = _fence(node[key])
                lines += [f'   - {label}：', '', f'     {fence}text',
                          *[f'     {line}' for line in node[key].splitlines()], f'     {fence}', '']
        if node.get('runnable'):
            lines.append(f'   - 本地执行 [{node["artifact"]}]({node["artifact"]})，标准输入为输入对象。')
        if node.get('host_executed') or node['type'] == 'plugin' or (node['type'] == 'code' and not node.get('runnable')):
            lines.append('   - 由宿主 AI 执行，具体配置见 workflow.json。')
        for branch_index, group in enumerate(node.get('selector_branches', []), 1):
            clauses = '；'.join(f'{_describe_binding(clause["left"], names)} {clause["op"]} '
                               f'{_describe_binding(clause["right"], names) if "right" in clause else ""}'.strip()
                               for clause in group['conditions'])
            lines.append(f'   - 分支 {branch_index}（{group["logic"]}）：{clauses}')
        if node.get('output_schema'):
            fields = '，'.join(f'`{field}`({kind})' for field, kind in node['output_schema'].items())
            lines.append(f'   - 输出：{fields}')
    lines += ['', '## 连线', '']
    for edge in contract['edges']:
        port = f'（端口 `{edge["source_port"]}`）' if 'source_port' in edge else ''
        lines.append(f'- `{edge["source"]}` → `{edge["target"]}`{port}')
    if 'example' in contract:
        lines += ['', '## 已验证示例', '',
                  f'输入：`{json.dumps(contract["example"]["input"], ensure_ascii=False)}`', '',
                  f'输出：`{json.dumps(contract["example"]["expected"], ensure_ascii=False)}`']
    if review:
        title = '已确认的转换事项' if accepted else '待复核'
        lines += ['', f'## {title}', '', *[f'- {point}' for point in review]]
    lines += ['', '## 凭据边界', '',
              '本包不含凭据值。需要的模型、工具和凭据由目标 AI 环境提供。分享前请检查提示词、代码和参数中的私密内容。', '']
    return '\n'.join(lines)


def build_package(data: dict, *, name: str | None = None, description: str | None = None, overrides: dict | None = None,
                  cases: dict | None = None, accept_review: bool = False) -> tuple[dict, dict[str, bytes], list[str]]:
    overrides = overrides or {}
    converter = Converter(data, overrides)
    contract = converter.contract()
    name = name or overrides.get('name') or default_skill_name(data)
    if len(name) > 64 or not SKILL_NAME.fullmatch(name) or name in TOOL_ENTRIES:
        raise PackageError('Skill 名称需要 1-64 位小写字母、数字和连字符，请用 --name 指定')
    if cases is not None:
        example = dict(_cases(cases)[0])
        example.pop('name')
        if not example.get('agent_outputs'):
            example.pop('agent_outputs', None)
        contract['example'] = example
    review = list(dict.fromkeys(converter.review))
    description = (description or overrides.get('description')
                   or f'运行由扣子工作流「{contract["name"]}」转换的 Skill。用户要求执行该工作流或处理同类任务时使用。')
    payload = {
        'SKILL.md': skill_markdown(name, description, contract, review, accept_review).encode('utf-8'),
        'references/workflow.json': json_bytes(contract),
        RUNNER_PATH: RUNNER.read_bytes(),
        **converter.scripts,
    }
    status = 'ready' if accept_review or not review else 'review'
    manifest = {
        'schema_version': '1.0',
        'source': 'coze',
        'hash_algorithm': HASH_ALGORITHM,
        'credential_values_included': False,
        'compatible_agents': ['claude-code', 'codex'],
        'required_credentials': sorted(converter.credentials),
        'required_mcp_tools': sorted(({'server': node['mcp_server'], 'tool': node['mcp_tool']}
                                      for node in contract['nodes'] if node['type'] == 'plugin'
                                      and node.get('mcp_server') and node.get('mcp_tool')),
                                     key=lambda tool: (tool['server'], tool['tool'])),
        'runtime': 'agent-dag-v1',
        'migration_status': status,
        'review_points': review if status == 'review' else [],
        'source_workflow_id': data['source_workflow_id'],
        'captured_at': _text(data.get('captured_at')),
        'source_snapshot_sha256': hashlib.sha256(json_bytes(data)).hexdigest(),
        'node_count': len(contract['nodes']),
        'edge_count': len(contract['edges']),
    }
    if accept_review and review:
        payload[REVIEW_REPORT] = json_bytes({'schema_version': 1, 'acknowledged_review_points': review})
        manifest['review_evidence'] = REVIEW_REPORT
    finish_package(payload, manifest)
    return manifest, payload, review


def write_package(manifest: dict, payload: dict[str, bytes], name: str, out_dir: Path) -> Path:
    out_dir = out_dir.expanduser().absolute()
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / f'{name}-{manifest["package_hash"]}.zip'
    with TemporaryDirectory(prefix='.coze-convert-', dir=out_dir) as temporary:
        candidate = Path(temporary) / 'skill.zip'
        write_archive(candidate, payload)
        read_package(candidate, manifest['package_hash'])
        write_once(output, candidate)
    return output


def main() -> int:
    configure_cli_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('intermediate', type=Path, help='浏览器插件导出的 coze-intermediate-*.json，或扣子导出的工作流 ZIP')
    parser.add_argument('--out-dir', type=Path, help='输出目录，默认 ./out')
    parser.add_argument('--name', help='Skill 名称（小写字母、数字和连字符），默认由工作流名称生成')
    parser.add_argument('--description', help='Skill 描述，默认按工作流名称生成')
    parser.add_argument('--overrides', type=Path, help='补齐提示词、宿主说明或 MCP 映射的 JSON 文件')
    parser.add_argument('--cases', type=Path, help='validate.py 生成的用例 JSON，第一条会作为包内示例')
    parser.add_argument('--accept-review', action='store_true', help='用户确认全部待复核事项后，生成可安装的 ready 包')
    args = parser.parse_args()
    try:
        data = read_intermediate(args.intermediate)
        overrides = read_overrides(args.overrides)
        cases = json.loads(args.cases.expanduser().read_text(encoding='utf-8-sig')) if args.cases else None
        manifest, payload, review = build_package(data, name=args.name, description=args.description,
                                                  overrides=overrides, cases=cases, accept_review=args.accept_review)
        name = skill_name(payload['SKILL.md'])
        archive = write_package(manifest, payload, name, args.out_dir or work_directory('builds'))
        report = verify_package(archive, manifest['package_hash'])
    except (PackageError, OSError, ValueError) as exc:
        print(json.dumps({'converted': False, 'error': str(exc)}, ensure_ascii=False, indent=2))
        return 1
    contract = json.loads(payload['references/workflow.json'])
    host_nodes = [{'id': node['id'], 'type': node['type'], 'name': node['name']} for node in contract['nodes']
                  if node['type'] not in {'start', 'end'} and not node.get('runnable')
                  and not (node['type'] == 'condition' and node.get('selector_branches')
                           and all(c['op'] in OPERATORS.values() for g in node['selector_branches'] for c in g['conditions']))]
    result = {
        'converted': True,
        'archive': str(archive),
        'skill_name': name,
        'package_hash': manifest['package_hash'],
        'migration_status': manifest['migration_status'],
        'review_points': review,
        'review_accepted': bool(args.accept_review and review),
        'host_nodes': host_nodes,
        'embedded_example': 'example' in contract,
        'ready_for_install': report['ready_for_install'],
        'scripts_compile_failures': report['scripts_compile_failures'],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
