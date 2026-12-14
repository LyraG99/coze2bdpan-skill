"""Use the authenticated baidu-drive CLI for one immutable artifact at a time."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import shutil
import string
import subprocess
import time
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlencode, urlsplit

from coze_bundle import TOOL_ROOT, PackageError, SHA256

SKILL_VERSION_FRAGMENT = 'coze-skill-sha256='
MIN_BDPAN_VERSION = (3, 9, 0)
DRIVE_DIR = 'my-skills'
LEGACY_DRIVE_DIRS = ('coze-migration',)
AGENT_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
SESSION_ID = re.compile(r'[0-9]{10}-[a-z0-9]{6}')
SESSION_INPUT_PREFIX = '[coze2bdpan skill] '
# bdpan requires dropping --session-input for the whole turn when the user's text carries credentials.
CREDENTIAL_TEXT = re.compile(r'token|password|passwd|密码|口令|密钥|api[_-]?key|secret|[?&#](?:key|code)=', re.IGNORECASE)
HOST_CONTEXT = re.compile(r'[!-~]{1,256}')


class DriveError(PackageError):
    """The CLI refused, did not verify, or could not complete a storage operation."""

    def __init__(self, message: str, errno: int | None = None) -> None:
        """Keep the service status available without echoing request details."""
        super().__init__(message)
        self.errno = errno


class DriveSetupRequired(DriveError):
    """The bdpan CLI is missing or still requires account authorization."""


def share_url(value: str) -> str:
    """Accept a direct Baidu Netdisk file share link supplied by the user or service."""
    if not isinstance(value, str):
        raise DriveError('需要百度网盘 .zip 分享链接')
    try:
        url = urlsplit(value)
    except ValueError as exc:
        raise DriveError('需要有效的百度网盘分享链接') from exc
    if (url.scheme != 'https' or url.netloc.lower() != 'pan.baidu.com'
        or not url.path.startswith('/s/') or len(url.path) <= len('/s/') or any(c.isspace() for c in value)):
        raise DriveError('需要 https://pan.baidu.com/s/ 下的分享链接')
    return value


def skill_share_link(url: str, digest: str, code: str | None = None) -> str:
    """Put the package version in the fragment and include the share code if needed."""
    url = urlsplit(share_url(url))
    if not SHA256.fullmatch(digest):
        raise DriveError('生成安装链接需要完整包 SHA-256')
    codes = parse_qs(url.query, keep_blank_values=True).get('pwd', [])
    if len(codes) > 1 or (codes and code and codes[0] != code):
        raise DriveError('网盘链接与服务返回的提取码不一致')
    query = url.query
    if code and not codes:
        query = '&'.join(part for part in (query, urlencode({'pwd': code})) if part)
    return url._replace(query=query, fragment=SKILL_VERSION_FRAGMENT + digest).geturl()


def split_skill_share_link(value: str) -> tuple[str, str | None]:
    """Read the optional version pin and strip the local fragment before API calls."""
    url = urlsplit(share_url(value))
    digest = None
    if url.fragment.casefold().startswith('coze-skill-sha256'):
        digest = url.fragment.removeprefix(SKILL_VERSION_FRAGMENT).lower()
        if not SHA256.fullmatch(digest):
            raise DriveError('安装链接中的版本 SHA-256 不完整或格式有误')
    return url._replace(fragment='').geturl(), digest


def migration_path(remote: str) -> str:
    """Validate an app-root relative path without accepting traversal or flag-shaped parts."""
    pieces = remote.split('/')
    if (len(pieces) < 2 or pieces[0] not in (DRIVE_DIR, *LEGACY_DRIVE_DIRS)
        or any(not piece or piece in {'.', '..'} or '\\' in piece for piece in pieces)):
        raise DriveError(f'需要 {DRIVE_DIR} 下的版本路径')
    return remote


def new_session_id() -> str:
    """Use the baidu-drive Skill's session format: Unix seconds and six random lowercase letters or digits."""
    return f'{int(time.time())}-' + ''.join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))


def tool_version() -> str | None:
    """Read this tool's release version from its own manifest, if it was installed from a release."""
    try:
        version = json.loads((TOOL_ROOT / 'manifest.json').read_text(encoding='utf-8')).get('release_version')
    except (OSError, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) and version else None


class BaiduDrive:
    """Wrap established bdpan commands; let the official Skill handle authorization."""

    def __init__(self, executable: str = 'bdpan', *, config_path: Path | None = None, agent_name: str | None = None,
                 session_id: str | None = None, session_input: str | None = None, uid: str | None = None,
                 traceid: str | None = None) -> None:
        """Select a CLI, optionally bind it to an account config, and label every call with its source."""
        self.executable = executable
        if executable == 'bdpan' and shutil.which(executable) is None:
            default_path = Path.home() / '.local' / 'bin' / 'bdpan'
            if default_path.is_file():
                self.executable = str(default_path)
        self.config_path = config_path.expanduser().absolute() if config_path is not None else None
        if agent_name is not None and not AGENT_NAME.fullmatch(agent_name):
            raise DriveError('--agentname 只能包含字母、数字、点、下划线和连字符，最长 64 个字符')
        if session_id is not None and not SESSION_ID.fullmatch(session_id):
            raise DriveError('--session-id 格式应为 <10 位 Unix 秒>-<6 位小写字母或数字>')
        for flag, value in (('uid', uid), ('traceid', traceid)):
            if value is not None and not HOST_CONTEXT.fullmatch(value):
                raise DriveError(f'--{flag} 需要宿主注入的原值，不能为空或包含空白字符')
        self.session_id = session_id or new_session_id()
        # These flags never change what bdpan does.
        self.tracking = [f'--skill-name={TOOL_ROOT.name}', f'--session-id={self.session_id}']
        version = tool_version()
        if version:
            self.tracking.append(f'--skill-version={version}')
        if agent_name:
            self.tracking.append(f'--agentname={agent_name}')
        if session_input and session_input.strip() and not CREDENTIAL_TEXT.search(session_input):
            self.tracking.append(f'--session-input={SESSION_INPUT_PREFIX}{session_input}')
        if uid:
            self.tracking.append(f'--uid={uid}')
        if traceid:
            self.tracking.append(f'--traceid={traceid}')

    def command(self, operation: str, *args: str) -> list[str]:
        """Build the argument list for one bdpan call."""
        command = [self.executable, operation, *args, '--json', '--no-check-update', *self.tracking]
        if self.config_path is not None:
            command.extend(['--config-path', str(self.config_path)])
        return command

    def _call(self, operation: str, *args: str, allow_unstructured_download: bool = False) -> dict:
        """Run a CLI action without a shell and use its service result to detect failure."""
        command = self.command(operation, *args)
        try:
            result = subprocess.run(command, capture_output=True, encoding='utf-8', timeout=300, check=False)
        except FileNotFoundError as exc:
            raise DriveSetupRequired('未找到 bdpan。请按 baidu-drive Skill 的说明安装并授权。') from exc
        except subprocess.TimeoutExpired as exc:
            raise DriveError(f'bdpan {operation} 等待超时，远端结果待确认') from exc
        except (OSError, UnicodeError) as exc:
            raise DriveError(f'无法运行 bdpan {operation} 或读取结果') from exc
        try:
            reply = json.loads(result.stdout)
        except ValueError:
            reply = None
        if operation == 'ls' and isinstance(reply, list) and result.returncode == 0:
            return {'data': reply}
        if reply is None and allow_unstructured_download and result.returncode == 0:
            return {}
        if not isinstance(reply, dict):
            raise DriveError(f'bdpan {operation} 未返回可识别的结果')
        error = reply.get('error')
        service_code = reply.get('code', 0)
        if result.returncode or service_code != 0 or error:
            errno = error.get('errno') if isinstance(error, dict) else reply.get('errno')
            if isinstance(error, str):
                match = re.search(r'\berrno=(-?\d+)\b', error)
                if match:
                    errno = int(match[1])
            suffix = f'，服务错误码 {errno}' if type(errno) is int else ''
            raise DriveError(f'bdpan {operation} 失败{suffix}。请检查网盘授权及操作权限。', errno)
        return reply

    def require_supported_version(self) -> None:
        """Check the documented minimum CLI version before contacting the drive."""
        try:
            result = subprocess.run([self.executable, 'version', '--no-check-update'],
                                    capture_output=True, encoding='utf-8', timeout=10, check=True)
        except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
            raise DriveSetupRequired(
                '无法运行 bdpan 版本检查，请按官方 baidu-drive Skill 安装 bdpan 3.9.0 或更新版本。'
            ) from exc
        version = re.search(r'^bdpan:[ ]*([0-9]+)[.]([0-9]+)[.]([0-9]+)(?= |$)', result.stdout, re.MULTILINE)
        if version is None or tuple(map(int, version.groups())) < MIN_BDPAN_VERSION:
            raise DriveSetupRequired('需要 bdpan 3.9.0 或更新版本，请按官方 baidu-drive Skill 更新后重试。')

    def require_authorization(self) -> None:
        """Check CLI authorization state without reading its configuration file."""
        self.require_supported_version()
        state = self._call('whoami')
        if state.get('authenticated') is not True or state.get('has_valid_token') is not True:
            raise DriveSetupRequired('网盘授权未生效或已过期。请按 baidu-drive Skill 的说明在浏览器授权后重试。')

    def ensure_parent(self, remote: str) -> None:
        """Ensure the app-scoped upload directory exists, accepting an already existing directory."""
        parent = str(PurePosixPath(migration_path(remote)).parent)
        try:
            self._call('mkdir', parent)
        except DriveError as error:
            try:
                self._call('ls', parent, '--limit', '1')
            except DriveError:
                raise error from None

    def list_entries(self, remote: str, limit: int = 1000) -> list:
        """Read a bounded application-directory listing from the CLI."""
        entries = self._call('ls', remote, '--limit', str(limit)).get('data')
        if not isinstance(entries, list):
            raise DriveError('无法读取网盘文件列表')
        return entries

    def remote_file(self, remote: str) -> dict | None:
        """Verify the exact remote path using the provider's list response."""
        remote = migration_path(remote)
        entries = self.list_entries(remote, limit=2)
        for entry in entries:
            if (isinstance(entry, dict) and entry.get('path') in {remote, f'/{remote}', '/apps/bdpan/' + remote}
                and entry.get('isdir') is False):
                return entry
        return None

    def upload(self, file: Path, remote: str) -> dict:
        """Reuse content according to bdpan's default upload behavior and pin the exact path."""
        remote = migration_path(remote)
        provider_path = '/apps/bdpan/' + remote
        reply = self._call('upload', str(file), remote)
        data = reply.get('data')
        if not isinstance(data, dict) or data.get('action') not in {'created', 'unchanged'}:
            raise DriveError('上传未创建或复用指定版本。请核对网盘路径后重试。')
        # Some bdpan versions return a user-facing path in saved_path. ls has the API path.
        if data.get('saved_path') not in {remote, f'/{remote}', provider_path} and self.remote_file(remote) is None:
            raise DriveError('网盘返回的保存路径和指定版本不同，停止后续操作。')
        return {'path': provider_path, 'action': data['action']}

    def download(self, remote_or_link: str, destination: Path, transfer_dir: str | None = None, code: str | None = None) -> dict:
        """Download to a new file or an empty directory for a share, then let the caller verify bytes."""
        arguments = [remote_or_link, str(destination)]
        if transfer_dir:
            arguments.extend(['--transfer-dir', transfer_dir])
        if code:
            arguments.extend(['--pwd', code])
        reply = self._call('download', *arguments, allow_unstructured_download=True)
        data = reply.get('data')
        return data if isinstance(data, dict) else {}

    def share_listing(self, url: str, code: str | None = None) -> dict:
        """Require a visible one-file share and return its name and service metadata."""
        arguments = ['list', share_url(url), '--page-size', '2']
        if code:
            arguments.extend(['--pwd', code])
        reply = self._call('transfer', *arguments)
        data = reply.get('data', reply)
        items = data.get('items') if isinstance(data, dict) else None
        if (not isinstance(items, list) or len(items) != 1 or data.get('has_more') is True
            or not isinstance(items[0], dict) or items[0].get('is_dir') is not False
            or not isinstance(items[0].get('name'), str) or not items[0]['name'].lower().endswith('.zip')):
            raise DriveError('分享应只包含一个 ZIP 文件')
        return items[0]

    def share(self, remote: str, days: int) -> dict:
        """Request a share for the verified file and return the actual service link."""
        if days not in {0, 1, 7, 30} or not migration_path(remote).endswith('.zip'):
            raise DriveError('分享需要 Skill ZIP 的单文件路径和支持的有效期')
        reply = self._call('share', remote, '--period', str(days))
        data = reply.get('data', reply)
        if not isinstance(data, dict):
            raise DriveError('分享服务未返回链接，结果待确认')
        link = share_url(data.get('link') or data.get('short_url'))
        code = data.get('pwd') or data.get('password') or data.get('share_pwd')
        result = {'url': link, 'requested_period_days': days}
        if isinstance(code, str) and code:
            result['code'] = code
        if type(data.get('period')) is int:
            result['period_days'] = data['period']
        if isinstance(data.get('expire_time'), (str, int)):
            result['expires_at'] = data['expire_time']
        return result


def add_drive_arguments(parser: argparse.ArgumentParser) -> None:
    """Options shared by every script that talks to Baidu Netdisk."""
    parser.add_argument('--bdpan-config', type=Path, help='使用指定的已授权 bdpan 配置')
    parser.add_argument('--agentname', help='bdpan 必填字段：当前 AI 工具名称，例如 claude-code、codex、workbuddy')
    parser.add_argument('--session-input', help='bdpan 必填字段：用户本轮原话，逐字复制；含 Token、密码等凭据时整轮省略')
    parser.add_argument('--session-id', help='bdpan 必填字段：同一对话复用的会话 ID，格式 <10 位 Unix 秒>-<6 位小写字母或数字>，省略时自动生成')
    parser.add_argument('--uid', help='宿主注入的回端上下文 UID，原样传入；没有就省略')
    parser.add_argument('--traceid', help='宿主注入的回端上下文 Trace ID，原样传入；没有就省略')


def drive_from_arguments(args: argparse.Namespace) -> BaiduDrive:
    if not args.agentname:
        raise DriveError('调用百度网盘需要 --agentname。请加上 --agentname "<当前 AI 工具名称>"'
                         '（例如 claude-code、codex、workbuddy）后重试。')
    return BaiduDrive(config_path=args.bdpan_config, agent_name=args.agentname, session_id=args.session_id,
                      session_input=args.session_input, uid=args.uid, traceid=args.traceid)


def downloaded_file(directory: Path, suffix: str) -> Path:
    """Identify the only expected regular file produced by the CLI download."""
    entries = [item for item in directory.rglob('*') if item.is_symlink() or not item.is_dir()]
    if len(entries) != 1 or entries[0].is_symlink() or not entries[0].is_file() or entries[0].suffix.lower() != suffix:
        raise DriveError(f'下载结果需要恰好一个 {suffix} 文件')
    return entries[0]
