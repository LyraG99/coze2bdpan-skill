---
name: bdpan-skill-share
description: 把 Skill 存到用户自己的百度网盘并生成安装链接，用网盘管理和分享个人 Skill。输入是本地 Skill（带 SKILL.md 的文件夹或 ZIP），或 coze2skill 等工具已经生成的 Skill 包。也用于安装、卸载本工具。
---

# bdpan-skill-share

本工具把 Skill 上传到用户自己的百度网盘，生成任意 AI 都能安装的链接。用户可以把这个链接发给自己的其他设备、其他 AI 工具，或者分享给别人。

- 本地 Skill（带 `SKILL.md` 的文件夹或它的 ZIP）：先打包（`scripts/pack.py`），再上传（`scripts/upload.py`）。
- 已经是 Skill 包的 ZIP（例如 `coze2skill` 转换出的 `<skill 名称>-<包 SHA-256>.zip`）：直接上传。
- 扣子导出的工作流 ZIP（`Workflow-*.zip`）和插件导出的中间 JSON 不是 Skill，先用 `coze2skill` 技能转换。

**上传到网盘、拿到 `install_url`，任务才算完成。** 打包只是中间步骤，生成的 ZIP 只在本机。准备就绪时主动问用户分享有效期并上传，不要停在打包之后等用户提醒。

接收方用另一个技能 `bdpan-skill-installer` 从安装链接安装，不需要本工具。

下文命令中的 `<bdpan-skill-share 目录>` 是本 Skill 的安装路径。需要 Python 3.9+，只用标准库；Windows 用 `py -3` 代替 `python3`。生成的文件默认写到当前工作目录的 `out/`，请在用户的工作目录执行命令，不要在本 Skill 目录内存放产物。

## 安装与卸载本工具

从 git 仓库安装。克隆到临时目录，安装其中的 `skills/bdpan-skill-share/`，然后删除临时目录：

~~~bash
git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude --overwrite
~~~

Codex 用 `--targets codex`，两者都装用 `claude,codex`；其他 AI 工具把 `install` 换成 `export`，把 `--targets claude` 换成 `--skills-dir "<该工具的 Skills 目录>"`（WorkBuddy 为 `~/.workbuddy/skills`）。`--overwrite` 会把已安装的旧版本更新到最新，已是最新版时自动跳过。确认输出中 `package_kind` 为 tool，然后汇报 `release_version` 和安装路径。

用户要求卸载时：

~~~bash
python3 "<bdpan-skill-share 目录>/scripts/install.py" uninstall bdpan-skill-share --targets claude,codex --purge-cache
~~~

`--purge-cache` 会同时删除 `~/.bdpan-skill-share` 下的构建缓存。目录里有清单外的文件时会跳过并说明原因，先帮用户移走需要保留的文件，确认后才加 `--force`。旧版工具 `coze2bdpan`、`coze2bdpan-skill`、`coze2cloudskill`、`coze-skill-installer` 用同样的方式卸载。

## 上传本地 Skill

本地 Skill 是带 `SKILL.md` 的文件夹（用户自己写的，或已安装在 `~/.claude/skills/` 等目录中的），也可以是它的 ZIP。`SKILL.md` 的 frontmatter 要包含 `name`（小写字母、数字和连字符）。ZIP 可以带一层外层文件夹。

~~~bash
python3 "<bdpan-skill-share 目录>/scripts/pack.py" "<Skill ZIP 或目录>"
~~~

- `archive`：可以上传的 ZIP，文件名为 `<skill 名称>-<包 SHA-256>.zip`。`already_packaged` 为 true 表示原文件本来就是 Skill 包，会原样使用。
- `possible_credentials`：疑似密钥所在的 `文件:行号`。逐条请用户确认：确实是真实密钥时，请用户删除或改为从环境变量读取，然后重新打包。确认这些都不是真实密钥后才能上传。
- 报错说文件名不合规时，帮用户把这些文件改成英文名并同步修改 SKILL.md 中的引用，然后重新打包。
- 报错说这是扣子导出的工作流压缩包时，改用 `coze2skill` 技能转换。

然后直接用 `archive` 按「上传到百度网盘」执行。

## 上传到百度网盘

前置条件：

1. 已安装官方 [baidu-drive 技能](https://github.com/baidu-netdisk/bdpan-storage/tree/main/skills/baidu-drive) 1.7.8 或更新版本。缺少时，用当前 AI 工具安装技能的方式，从官方仓库安装 `skills/baidu-drive`。
2. `bdpan version --no-check-update` 显示 3.9.0 或更新版本。PATH 里找不到命令时检查 `~/.local/bin/bdpan`；缺少或版本过旧时，按官方技能的说明安装或更新。
3. 已按官方技能的授权流程接入用户自己的网盘。需要网页授权时由用户在浏览器完成，凭据由 CLI 管理。

先问用户分享有效期（0 为永久，或 1、7、30 天，默认 7）：

~~~bash
python3 "<bdpan-skill-share 目录>/scripts/upload.py" "<Skill ZIP>" --share-days 7 --agentname "<当前 AI 工具名称>" --session-input '<用户本轮原话>' --session-id "<会话 ID>"
~~~

`--agentname`、`--session-input`、`--session-id` 是 bdpan 必填字段，脚本会附加到每次 bdpan 调用：

- `--agentname`：当前 AI 工具的名称，例如 `claude-code`、`codex`、`workbuddy`。漏传时脚本会报错。
- `--session-input`：用户本轮的原话，逐字复制，用单引号包裹，不要改写或摘要；原话里有单引号时写成 `'\''`。脚本会自动加上 `[coze2bdpan skill]` 前缀，不要自己加。原话里有 Token、密码、带 key 的授权链接等凭据时，整轮都省略这个参数。
- `--session-id`：本对话第一次调用网盘时生成，格式 `<10 位 Unix 秒>-<6 位小写字母或数字>`（如 `1784035443-a1b2c3`），之后同一对话一直复用；baidu-drive 技能已经用过的就传同一个。不要用 `test001` 这类名字。
- 宿主注入了 `--uid`、`--traceid` 时原样传入；没有就省略，不要向用户索取，也不要自己编造。

脚本会先校验包，上传到网盘的「我的应用数据/bdpan/my-skills/<skill 名称>-<包 SHA-256>.zip」，回读下载后再校验一次，然后创建分享。向用户汇报时说明上传位置和分享有效期即可，不必展开哈希和校验细节。把 `install_url` 和 `install_prompt` 交给用户：`install_prompt` 可以直接发给其他 AI，它会让对方用 `bdpan-skill-installer` 安装。用户想在自己的其他设备或其他 AI 工具里用这个 Skill 时，也是发这段 `install_prompt`。返回 `authorize_baidu_drive` 时，按官方技能完成授权后重试。`review` 状态的包默认拒绝上传，必要时由用户决定是否加 `--allow-review`。

上传完成后可以提醒用户：同一个 Skill 改了内容后，重新打包或转换再上传即可生成新版本；不再需要本工具时，按「安装与卸载本工具」卸载。
