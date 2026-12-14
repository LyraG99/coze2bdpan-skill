#!/usr/bin/env python3
"""Read a workflow ZIP from Coze's own export feature and turn it into the extension's intermediate JSON."""

from __future__ import annotations

import re
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from coze_bundle import MAX_BYTES, MAX_FILES, PackageError

SOURCE_FORMAT = 'coze-export-yaml-v1'
REDACTED = '<REDACTED_CREDENTIAL>'
MAX_DEPTH = 200
LANGUAGES = {'1': 'javascript', '2': 'go', '3': 'python', '4': 'java', '5': 'typescript'}
TYPE_NAMES = {
    'subflow': 'sub_workflow', 'knowledge': 'knowledge_retrieval', 'text': 'text_process',
    'to_json': 'json_stringify', 'from_json': 'json_parser', 'dataset_write': 'knowledge_write',
    'dataset_delete': 'knowledge_delete', 'update_database': 'database_update', 'select_database': 'database_query',
    'delete_database': 'database_delete', 'insert_database': 'database_create', 'ltm': 'long_term_memory',
    'drawing_board': 'image_canvas', 'conversation_list': 'query_conversation_list',
    'conversation_delete': 'delete_conversation', 'conversation_create': 'create_conversation',
    'conversation_update': 'update_conversation', 'conversation_clear': 'clear_context',
    'conversation_history_list': 'query_conversation_history', 'message_list': 'query_message_list',
    'message_create': 'create_message', 'message_update': 'update_message', 'message_delete': 'delete_message',
}
SENSITIVE = re.compile(r'(?i)(auth|token|secret|password|passwd|api[_-]?key|access[_-]?key|credential|cookie)')


class YamlError(PackageError):
    """The YAML text uses syntax outside the subset Coze exports."""


# ---- YAML subset: block mappings and sequences, quoted, plain, block and flow scalars ----

def _scalar(text: str):
    if text in ('', '~', 'null', 'Null', 'NULL'):
        return None
    if text in ('true', 'True', 'TRUE'):
        return True
    if text in ('false', 'False', 'FALSE'):
        return False
    if re.fullmatch(r'[-+]?(0|[1-9][0-9]*)', text):
        return int(text)
    if re.fullmatch(r'0x[0-9a-fA-F]+', text):
        return int(text, 16)
    if re.fullmatch(r'0o[0-7]+', text):
        return int(text, 8)
    if re.fullmatch(r'[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?', text):
        return float(text)
    if re.fullmatch(r'[-+]?\.(inf|Inf|INF)', text):
        return float('-inf') if text.startswith('-') else float('inf')
    if text in ('.nan', '.NaN', '.NAN'):
        return float('nan')
    return text


def _tagged(tag: str, value, index: int):
    """Apply a YAML core-schema tag such as !!str or !!int to an already parsed scalar."""
    text = value if isinstance(value, str) else ('' if value is None else str(value).lower())
    if tag == 'str':
        return text if not isinstance(value, float) else repr(value)
    resolved = _scalar(text)
    expected = {'int': int, 'float': (int, float), 'bool': bool, 'null': type(None)}[tag]
    if isinstance(resolved, bool) != (tag == 'bool') or not isinstance(resolved, expected):
        raise YamlError(f'YAML 第 {index} 行的 !!{tag} 值无效')
    return float(resolved) if tag == 'float' else resolved


def _strip_comment(text: str) -> str:
    match = re.search(r'\s#', text)
    return text[:match.start()].rstrip() if match else text.rstrip()


ESCAPES = {'0': '\0', 'a': '\a', 'b': '\b', 't': '\t', '\t': '\t', 'n': '\n', 'v': '\v', 'f': '\f', 'r': '\r',
           'e': '\x1b', ' ': ' ', '"': '"', '/': '/', '\\': '\\', 'N': '\x85', '_': '\xa0', 'L': ' ',
           'P': ' '}


def _quoted_body(body: str, quote: str) -> str:
    """Decode the inside of a quoted scalar; body keeps its line breaks, with each line already stripped."""
    out, index, protected = [], 0, 0
    while index < len(body):
        char = body[index]
        if char == '\n':
            while len(out) > protected and out[-1] in ' \t':
                out.pop()
            end = index
            while end < len(body) and body[end] == '\n':
                end += 1
            out.append(' ' if end - index == 1 else '\n' * (end - index - 1))
            protected, index = len(out), end
        elif quote == "'":
            out.append(char)
            index += 2 if char == "'" and body[index + 1:index + 2] == "'" else 1
        elif char != '\\':
            out.append(char)
            index += 1
        else:
            code = body[index + 1:index + 2]
            if code == '\n':
                index += 2
                continue
            if code in ESCAPES:
                out.append(ESCAPES[code])
                index += 2
            elif code in ('x', 'u', 'U'):
                size = {'x': 2, 'u': 4, 'U': 8}[code]
                digits = body[index + 2:index + 2 + size]
                if not re.fullmatch(r'[0-9a-fA-F]{%d}' % size, digits):
                    raise YamlError('YAML 双引号字符串含无效转义')
                out.append(chr(int(digits, 16)))
                index += 2 + size
            else:
                raise YamlError('YAML 双引号字符串含无效转义')
            protected = len(out)
    return ''.join(out)


def _fold(lines: list[str]) -> str:
    """Fold a multi-line quoted or plain scalar: single breaks become spaces, blank lines become newlines."""
    out, pending = '', 0
    for number, line in enumerate(lines):
        if number and not line:
            pending += 1
            continue
        if number:
            out += '\n' * pending if pending else ' '
        out += line
        pending = 0
    return out


class _Parser:
    def __init__(self, text: str):
        if '\t' in re.sub(r'(?m)^[^\t\n]*[^\s][^\n]*$', '', text):
            raise YamlError('YAML 缩进中含制表符')
        self.lines = []
        for raw in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
            stripped = raw.lstrip(' ')
            self.lines.append([len(raw) - len(stripped), stripped.rstrip()])

    def _skip(self, index: int) -> int:
        while index < len(self.lines) and (not self.lines[index][1] or self.lines[index][1].startswith('#')):
            index += 1
        return index

    def parse(self):
        index = self._skip(0)
        if index < len(self.lines) and self.lines[index][1] == '---':
            index = self._skip(index + 1)
        if index >= len(self.lines):
            return None
        for end in range(index, len(self.lines)):
            if self.lines[end] in ([0, '...'], [0, '---']):
                del self.lines[end:]
                break
        value, index = self.node(index, self.lines[index][0], 0)
        index = self._skip(index)
        if index < len(self.lines):
            raise YamlError(f'YAML 第 {index + 1} 行缩进不正确')
        return value

    def node(self, index: int, indent: int, depth: int):
        if depth > MAX_DEPTH:
            raise YamlError('YAML 嵌套层级过深')
        text = self.lines[index][1]
        if text == '-' or text.startswith('- '):
            return self.sequence(index, indent, depth)
        if self._key(text) is not None:
            return self.mapping(index, indent, depth)
        return self.value(text, index, indent - 1, depth)

    @staticmethod
    def _key(text: str):
        if text[:1] in ('"', "'"):
            quote = text[0]
            end = 1
            while end < len(text):
                if text[end] == '\\' and quote == '"':
                    end += 2
                    continue
                if text[end] == quote:
                    if quote == "'" and text[end + 1:end + 2] == "'":
                        end += 2
                        continue
                    break
                end += 1
            rest = text[end + 1:]
            if rest == ':' or rest.startswith(': '):
                key = _quoted_body(text[1:end], quote)
                return key, rest[1:].strip()
            return None
        if text[:1] in ('[', '{', '#', '|', '>', '!', '&', '*', '%', '@', '`') or text == '-' or text.startswith('- '):
            return None
        match = re.match(r'(.+?):(?: +(.*))?$', text)
        if not match:
            return None
        return match.group(1).strip(), (match.group(2) or '').strip()

    def mapping(self, index: int, indent: int, depth: int):
        result = {}
        while True:
            index = self._skip(index)
            if index >= len(self.lines) or self.lines[index][0] != indent:
                break
            text = self.lines[index][1]
            if text == '-' or text.startswith('- '):
                break
            entry = self._key(text)
            if entry is None:
                raise YamlError(f'YAML 第 {index + 1} 行无法识别')
            key, rest = entry
            if key in result:
                raise YamlError(f'YAML 第 {index + 1} 行有重复的键 {key}')
            if rest and not rest.startswith('#'):
                result[key], index = self.value(rest, index, indent, depth + 1)
                continue
            following = self._skip(index + 1)
            if following < len(self.lines):
                child_indent, child = self.lines[following]
                if child_indent > indent or (child_indent == indent and (child == '-' or child.startswith('- '))):
                    result[key], index = self.node(following, child_indent, depth + 1)
                    continue
            result[key] = None
            index += 1
        return result, index

    def sequence(self, index: int, indent: int, depth: int):
        result = []
        while True:
            index = self._skip(index)
            if index >= len(self.lines) or self.lines[index][0] != indent:
                break
            text = self.lines[index][1]
            if not (text == '-' or text.startswith('- ')):
                break
            rest = text[1:].lstrip(' ')
            if not rest or rest.startswith('#'):
                following = self._skip(index + 1)
                if following < len(self.lines) and self.lines[following][0] > indent:
                    item, index = self.node(following, self.lines[following][0], depth + 1)
                else:
                    item, index = None, index + 1
            else:
                offset = indent + len(text) - len(rest)
                if rest == '-' or rest.startswith('- ') or self._key(rest) is not None:
                    self.lines[index] = [offset, rest]
                    item, index = self.node(index, offset, depth + 1)
                else:
                    item, index = self.value(rest, index, indent, depth + 1)
            result.append(item)
        return result, index

    def value(self, text: str, index: int, indent: int, depth: int):
        """Parse a scalar or flow value that starts on line index; continuation lines are indented past indent."""
        tag = re.match(r'!!(str|int|float|bool|null)(?: +|$)', text)
        if tag:
            value, index = self.value(text[tag.end():] or "''", index, indent, depth)
            return _tagged(tag.group(1), value, index), index
        if text[:1] in ('|', '>'):
            return self.block(text, index, indent)
        if text[:1] in ('"', "'"):
            return self.quoted(text, index)
        if text[:1] in ('[', '{'):
            return self.flow(text, index, depth)
        if text[:1] in ('&', '*', '!'):
            raise YamlError(f'YAML 第 {index + 1} 行使用了不支持的锚点或标签')
        lines = [_strip_comment(text)]
        index += 1
        while index < len(self.lines):
            line_indent, line = self.lines[index]
            if line and (line_indent <= indent or line.startswith('#')):
                break
            if line and self._key(line) is not None and line_indent <= indent + 1:
                break
            lines.append(_strip_comment(line))
            index += 1
        while len(lines) > 1 and not lines[-1]:
            lines.pop()
        joined = _fold(lines)
        return (_scalar(joined) if len(lines) == 1 else joined), index

    def block(self, header: str, index: int, indent: int):
        match = re.fullmatch(r'([|>])([-+]?)([1-9]?)([-+]?)\s*(#.*)?', header)
        if not match:
            raise YamlError(f'YAML 第 {index + 1} 行的块标记无法识别')
        style, chomp = match.group(1), match.group(2) or match.group(4)
        explicit = int(match.group(3)) if match.group(3) else None
        index += 1
        start = index
        while index < len(self.lines) and (not self.lines[index][1] or self.lines[index][0] > indent):
            index += 1
        while index > start and not self.lines[index - 1][1]:
            index -= 1
        raw = self.lines[start:index]
        content = [item for item in raw if item[1]]
        base = indent + explicit if explicit else (min(item[0] for item in content) if content else 0)
        lines = [' ' * (item[0] - base) + item[1] if item[1] else '' for item in raw]
        trailing = 0
        end = index
        while end < len(self.lines) and not self.lines[end][1]:
            trailing += 1
            end += 1
        if style == '|':
            body = '\n'.join(lines)
        else:
            body, previous, blanks = '', None, 0
            for line in lines:
                if not line:
                    blanks += 1
                    continue
                if previous is not None:
                    literal = line.startswith(' ') or previous.startswith(' ')
                    body += '\n' * (blanks + literal) if blanks or literal else ' '
                elif blanks:
                    body += '\n' * blanks
                body += line
                previous, blanks = line, 0
            body += '\n' * blanks
        if chomp == '-':
            return body, index
        if chomp == '+':
            return (body + '\n' if content else '') + '\n' * trailing, end
        return (body + '\n' if body else ''), index

    def quoted(self, text: str, index: int):
        quote, collected, line_index = text[0], [text[1:]], index
        while True:
            body = '\n'.join(collected)
            end, position = None, 0
            while position < len(body):
                char = body[position]
                if quote == '"' and char == '\\':
                    position += 2
                    continue
                if char == quote:
                    if quote == "'" and body[position + 1:position + 2] == "'":
                        position += 2
                        continue
                    end = position
                    break
                position += 1
            if end is not None:
                break
            line_index += 1
            if line_index >= len(self.lines):
                raise YamlError(f'YAML 第 {index + 1} 行的引号没有闭合')
            collected.append(self.lines[line_index][1])
        rest = _strip_comment(body[end + 1:])
        if rest:
            raise YamlError(f'YAML 第 {line_index + 1} 行引号后有多余内容')
        return _quoted_body(body[:end], quote), line_index + 1

    def flow(self, text: str, index: int, depth: int):
        collected, line_index = text, index
        while True:
            try:
                value, position = _FlowParser(collected, depth).parse()
            except _Incomplete:
                line_index += 1
                if line_index >= len(self.lines):
                    raise YamlError(f'YAML 第 {index + 1} 行的括号没有闭合') from None
                collected += '\n' + self.lines[line_index][1]
                continue
            if _strip_comment(collected[position:]):
                raise YamlError(f'YAML 第 {line_index + 1} 行括号后有多余内容')
            return value, line_index + 1


class _Incomplete(Exception):
    pass


class _FlowParser:
    def __init__(self, text: str, depth: int):
        self.text, self.position, self.depth = text, 0, depth

    def parse(self):
        value = self.item(self.depth)
        return value, self.position

    def _space(self):
        while self.position < len(self.text) and self.text[self.position] in ' \n':
            self.position += 1
        if self.position >= len(self.text):
            raise _Incomplete

    def item(self, depth: int):
        if depth > MAX_DEPTH:
            raise YamlError('YAML 嵌套层级过深')
        self._space()
        char = self.text[self.position]
        if char in '[{':
            closing = ']' if char == '[' else '}'
            self.position += 1
            result = [] if char == '[' else {}
            while True:
                self._space()
                if self.text[self.position] == closing:
                    self.position += 1
                    return result
                if char == '[':
                    result.append(self.item(depth + 1))
                else:
                    key = self.item(depth + 1)
                    self._space()
                    if self.text[self.position] == ':':
                        self.position += 1
                        result[key] = self.item(depth + 1)
                    else:
                        result[key] = None
                self._space()
                if self.text[self.position] == ',':
                    self.position += 1
                elif self.text[self.position] != closing:
                    raise YamlError('YAML 行内集合格式无法识别')
        if char in '"\'':
            end = self.position + 1
            while True:
                if end >= len(self.text):
                    raise _Incomplete
                if char == '"' and self.text[end] == '\\':
                    end += 2
                    continue
                if self.text[end] == char:
                    if char == "'" and self.text[end + 1:end + 2] == "'":
                        end += 2
                        continue
                    break
                end += 1
            body = self.text[self.position + 1:end]
            self.position = end + 1
            return _quoted_body(body, char)
        match = re.compile(r'[^,\[\]{}:]*(?::(?![ \n,\]}]|$)[^,\[\]{}:]*)*').match(self.text, self.position)
        self.position = match.end()
        lines = [line.strip() for line in match.group(0).strip().split('\n')]
        return _scalar(lines[0]) if len(lines) == 1 else _fold(lines)


def load_yaml(text: str):
    """Parse the YAML subset used by Coze workflow exports into plain Python data."""
    return _Parser(text).parse()


# ---- Coze export → intermediate JSON ----

def _canvas_input(spec, credentials: list, name: str = ''):
    """Turn a DSL input {type, value | value: {path, ref_node}} into the canvas form the converter reads."""
    if not isinstance(spec, dict):
        return spec
    kind = spec.get('type') if isinstance(spec.get('type'), str) else 'string'
    value = spec.get('value')
    if isinstance(value, dict) and isinstance(value.get('ref_node'), (str, int)) and isinstance(value.get('path'), str):
        return {'type': kind, 'value': {'type': 'ref', 'content': {
            'source': 'block-output', 'blockID': str(value['ref_node']), 'name': value['path']}}}
    if isinstance(value, str) and value.strip() and SENSITIVE.search(name):
        credentials.append(name)
        value = REDACTED
    result = {'type': kind, 'value': {'type': 'literal', 'content': value}}
    for key in ('items', 'properties'):
        if key in spec:
            result[key] = spec[key]
    return result


def _parameters(entries, credentials: list) -> list:
    """Convert a DSL list of {name, input} entries."""
    result = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get('name'), str):
            result.append({'name': entry['name'], 'input': _canvas_input(entry.get('input'), credentials, entry['name'])})
    return result


def _deep(value, credentials: list, key: str = ''):
    """Convert nested configuration, rewriting embedded inputs and masking credential-looking values."""
    if isinstance(value, dict):
        out = {}
        for name, item in value.items():
            if name == 'input' and isinstance(item, dict):
                out[name] = _canvas_input(item, credentials, key)
            elif isinstance(item, list) and all(isinstance(e, dict) and 'name' in e and 'input' in e for e in item) and item:
                out[name] = _parameters(item, credentials)
            else:
                out[name] = _deep(item, credentials, str(name))
        return out
    if isinstance(value, list):
        return [_deep(item, credentials, key) for item in value]
    if isinstance(value, str) and value.strip() and SENSITIVE.search(key):
        credentials.append(key)
        return REDACTED
    return value


def _outputs(schema) -> list:
    result = []
    for name, spec in (schema or {}).items() if isinstance(schema, dict) else []:
        spec = spec if isinstance(spec, dict) else {}
        item = {'name': str(name), 'type': spec.get('type') if isinstance(spec.get('type'), str) else 'string'}
        for key in ('required', 'description', 'items', 'properties'):
            if key in spec:
                item[key] = spec[key]
        default = spec.get('defaultValue', spec.get('default_value'))
        if default not in (None, ''):
            item['defaultValue'] = default
        result.append(item)
    return result


def _literal(entries: list, *names):
    for entry in entries:
        if entry['name'] in names:
            value = (entry.get('input') or {}).get('value') or {}
            if value.get('type') == 'literal' and isinstance(value.get('content'), (str, int, float)):
                return str(value['content']).strip()
    return ''


def _node(raw: dict, credentials: list, warnings: list) -> dict:
    if not isinstance(raw, dict) or raw.get('id') in (None, ''):
        raise PackageError('工作流节点缺少 id')
    source_type = str(raw.get('type') or 'unknown')
    kind = TYPE_NAMES.get(source_type, source_type)
    params = raw.get('parameters') if isinstance(raw.get('parameters'), dict) else {}
    node = {'id': str(raw['id']), 'type': kind, 'source_type': kind, 'name': str(raw.get('title') or raw['id']),
            'coze_export_type': source_type}
    if raw.get('description'):
        node['description'] = str(raw['description'])
    inputs = {key: _deep(value, credentials, key) for key, value in params.items()
              if key not in ('node_inputs', 'node_outputs', 'settingOnError')}
    inputs['inputParameters'] = _parameters(params.get('node_inputs'), credentials)
    if kind == 'end' and isinstance(params.get('content'), dict):
        inputs['content'] = _canvas_input(params['content'], credentials, 'content')
    node['inputs'] = inputs
    node['outputs'] = _outputs(params.get('node_outputs'))
    if kind == 'llm':
        llm = inputs.get('llmParam') if isinstance(inputs.get('llmParam'), list) else []
        node['system_prompt'] = _literal(llm, 'systemPrompt')
        node['user_prompt'] = _literal(llm, 'prompt')
    elif kind == 'code':
        code = params.get('code', params.get('source', ''))
        language = params.get('language', params.get('lang', ''))
        node['code'] = code if isinstance(code, str) else ''
        node['language'] = LANGUAGES.get(str(language), str(language).lower() if language not in (None, '') else 'unknown')
        if not node['code']:
            warnings.append(f'代码节点「{node["name"]}」没有找到源码字段，转换后会交给运行 Skill 的 AI 执行。')
    elif kind == 'plugin':
        api = inputs.get('apiParam') if isinstance(inputs.get('apiParam'), list) else []
        if _literal(api, 'pluginID'):
            node['plugin_id'] = _literal(api, 'pluginID')
        if _literal(api, 'apiID'):
            node['tool_id'] = _literal(api, 'apiID')
    elif kind == 'sub_workflow':
        workflow = params.get('workflowId', params.get('workflow_id', params.get('workflowID')))
        if workflow not in (None, ''):
            node['workflow_id'] = str(workflow)
    if isinstance(raw.get('nodes'), list):
        node['blocks'] = [_node(child, credentials, warnings) for child in raw['nodes']]
    if isinstance(raw.get('edges'), list):
        node['edges'] = [_edge(edge) for edge in raw['edges'] if isinstance(edge, dict)]
    return node


def _edge(raw: dict) -> dict:
    edge = {'source': str(raw.get('source_node', '')), 'target': str(raw.get('target_node', ''))}
    if raw.get('source_port') not in (None, ''):
        edge['source_port'] = str(raw['source_port'])
    return edge


def _read_members(path: Path) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(path) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            if len(entries) > MAX_FILES or sum(entry.file_size for entry in entries) > MAX_BYTES:
                raise PackageError('压缩包文件过多，或总大小超过 50 MiB')
            if any(entry.flag_bits & 1 for entry in entries):
                raise PackageError('压缩包已加密，通常是导出时勾选了同步导出鉴权信息。请重新导出，不要勾选该项')
            return {entry.filename: archive.read(entry) for entry in entries
                    if not PurePosixPath(entry.filename).name.startswith('.') and '__MACOSX' not in entry.filename}
    except (OSError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
        raise PackageError('无法读取扣子导出的压缩包') from exc


def is_coze_export(path: Path) -> bool:
    """Recognize Coze's export ZIP by its MANIFEST.yml, without reading the rest."""
    try:
        with zipfile.ZipFile(path) as archive:
            return any(PurePosixPath(name).name == 'MANIFEST.yml' for name in archive.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


def _yaml(content: bytes, name: str):
    try:
        return load_yaml(content.decode('utf-8-sig'))
    except UnicodeDecodeError as exc:
        raise PackageError(f'{name} 不是 UTF-8 文本') from exc
    except YamlError as exc:
        raise PackageError(f'{name}：{exc}') from exc
    except RecursionError as exc:
        raise PackageError(f'{name} 嵌套层级过深') from exc


def read_coze_export(path: Path) -> dict:
    """Return intermediate JSON for the main workflow in a Coze export ZIP."""
    members = _read_members(path)
    manifests = [name for name in members if PurePosixPath(name).name == 'MANIFEST.yml']
    if len(manifests) != 1:
        raise PackageError('不是扣子导出的工作流压缩包：需要恰好一个 MANIFEST.yml')
    root = PurePosixPath(manifests[0]).parent
    manifest = _yaml(members[manifests[0]], 'MANIFEST.yml')
    if not isinstance(manifest, dict) or manifest.get('type') != 'Workflow' or not isinstance(manifest.get('main'), dict):
        raise PackageError('MANIFEST.yml 不是扣子工作流的清单（type 应为 Workflow）')
    documents = {}
    for name, content in members.items():
        relative = PurePosixPath(name)
        if relative.parent == root / 'workflow' and relative.suffix.lower() in ('.yaml', '.yml'):
            documents[relative.name] = _yaml(content, relative.name)
    workflows = {name: doc for name, doc in documents.items() if isinstance(doc, dict) and isinstance(doc.get('nodes'), list)}
    if not workflows:
        raise PackageError('压缩包的 workflow/ 目录里没有工作流 YAML')
    main = manifest['main']
    main_id, main_name = str(main.get('id', '')), str(main.get('name', ''))
    chosen = [name for name, doc in workflows.items() if main_id and str(doc.get('id', '')) == main_id] or \
        [name for name, doc in workflows.items() if main_name and str(doc.get('name', '')) == main_name] or \
        (list(workflows) if len(workflows) == 1 else [])
    if len(chosen) != 1:
        raise PackageError('无法确定压缩包中的主工作流')
    document = workflows[chosen[0]]
    if str(document.get('schema_version', '')) != '1.0.0':
        raise PackageError(f'不支持的工作流语法版本 {document.get("schema_version")}，目前只支持 1.0.0')
    credentials, warnings = [], []
    nodes = [_node(raw, credentials, warnings) for raw in document['nodes']]
    edges = [_edge(edge) for edge in document.get('edges') or [] if isinstance(edge, dict)]
    subs = sorted(set(workflows) - set(chosen))
    if subs:
        warnings.append(f'压缩包里还有 {len(subs)} 个子工作流（{", ".join(subs)}），本次只转换主工作流。')
    if credentials:
        warnings.append(f'已从 {len(set(credentials))} 个疑似凭据字段中移除原值（{", ".join(sorted(set(credentials)))}）。')
    workflow_id = main_id or str(document.get('id', '')) or chosen[0]
    flow_mode = {0: 'workflow', 3: 'chatflow'}.get(main.get('flowMode'), str(document.get('mode') or 'workflow'))
    return {
        'capture_version': 1,
        'source_format': SOURCE_FORMAT,
        'source_workflow_id': workflow_id,
        'captured_at': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'name': str(document.get('name') or main_name or workflow_id),
        'description': str(document.get('description') or main.get('desc') or ''),
        'flow_mode': flow_mode,
        'nodes': nodes,
        'edges': edges,
        'plugins': [],
        'knowledge': [],
        'variables': {},
        'capture_warnings': [],
        'review_notes': warnings,
    }
