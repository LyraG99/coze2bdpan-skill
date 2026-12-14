---
name: bdpan-skill-installer
description: 从百度网盘安装链接下载、校验并安装 Skill，也用于运行、更新、卸载已安装的 Skill，以及安装、卸载本工具。收到带 #coze-skill-sha256= 的网盘链接、Skill 包的网盘分享链接，或用户要求从网盘安装 Skill 时使用。
---

# bdpan-skill-installer

本工具把百度网盘上分享的 Skill 下载到本地：按链接里的 SHA-256 校验后安装，之后可以运行、更新、卸载。安装链接通常由 `bdpan-skill-share` 技能生成，但本工具不依赖它。

下文命令中的 `<bdpan-skill-installer 目录>` 是本 Skill 的安装路径。需要 Python 3.9+，只用标准库；Windows 用 `py -3` 代替 `python3`。请在用户的工作目录执行命令，下载的 ZIP 默认写到当前目录的 `out/`。

## 安装与卸载本工具

从 git 仓库安装。克隆到临时目录，安装其中的 `skills/bdpan-skill-installer/`，然后删除临时目录：

~~~bash
git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
python3 "<临时目录>/skills/bdpan-skill-installer/scripts/install.py" install "<临时目录>/skills/bdpan-skill-installer" --targets claude
~~~

确认输出中 `package_kind` 为 tool。Codex 用 `--targets codex`，两者都装用 `claude,codex`；其他 AI 工具把 `install` 换成 `export`，把 `--targets claude` 换成 `--skills-dir "<该工具的 Skills 目录>"`（WorkBuddy 为 `~/.workbuddy/skills`）。更新已安装的旧版本时加 `--overwrite`。汇报 `release_version` 和安装路径。

卸载本工具：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" uninstall bdpan-skill-installer --targets claude,codex
~~~

加 `--purge-cache` 会同时删除 `~/.bdpan-skill-installer` 下的下载缓存。

## 前置依赖

从网盘下载需要官方 baidu-drive 技能 1.7.8+、`bdpan` CLI 3.9.0+，并授权用户自己的网盘，检查和安装步骤见 [advanced.md](references/advanced.md) 的「百度网盘前置依赖」。校验和安装本地 ZIP 不需要网盘。

## 1. 从网盘链接安装

收到 `install_url` 时，先按「前置依赖」确认网盘工具可用，然后执行：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<install_url 完整值>" --install-targets claude --agentname "<当前 AI 工具名称>"
~~~

Codex 用 `--install-targets codex`；其他 AI 工具用 `--skills-dir "<该工具的 Skills 目录>"`（WorkBuddy 为 `~/.workbuddy/skills`）。只有普通分享链接和提取码时，把链接原样传入并加 `--share-code "<提取码>"`：分享的文件名是 `<Skill 名称>-<SHA-256>.zip` 时，工具会从文件名读出版本再校验。`--agentname` 填当前 AI 工具的名称（例如 `claude-code`、`codex`、`workbuddy`），只用于网盘侧统计调用来源；同一对话里已有 baidu-drive 技能使用的会话 ID 时，用 `--session-id` 传入同一个值，没有就省略。

**必须用 `receive.py` 下载，不要直接用 `bdpan download` 或 baidu-drive 技能下载安装链接。** `receive.py` 会核对文件是否和分享时完全一致。如果链接是用户自己分享的，百度网盘不允许转存自己的分享（错误码 13045）；`receive.py` 会识别这种情况，改为直接读取用户网盘「我的应用数据/bdpan/my-skills/」里的原文件，不需要用户做任何事。

工具按链接中的 SHA-256 校验后安装。向用户汇报 `installed` 或 `unchanged` 的路径，以及 `run_requirements` 中需要的模型、工具和凭据；哈希和校验细节不必展开。

- 返回 `use_downloaded_zip` 时，请用户在网盘网页按原链接下载 ZIP（不要改文件名），再追加 `--downloaded-zip "<本地 ZIP>"`。
- 返回 `warnings` 时原样转告用户。例如部分 AI 工具的沙箱不允许删除目录，安装已完成但留下了临时锁目录，需要用户手动删除，否则下次安装同名 Skill 会被拦截。
- 想先预览影响加 `--plan-only`；安装后顺带回放包内示例加 `--run-local-code`。
- 包为 `review` 或 `legacy` 状态时默认停在复核阶段，把 `review_points` 告诉用户，用户同意后才加 `--allow-review`。

## 2. 运行已安装的 Skill

安装后的 Skill 自带 `scripts/run_workflow.py`，按其 SKILL.md 运行：遇到 `awaiting_agent` 由当前 AI 完成该步骤，并把结果写回 `continuation.outputs`。不安装、直接运行网盘链接或本地 ZIP 的方法见 [advanced.md](references/advanced.md)。

## 3. 更新与卸载 Skill

分享方发来新版本的安装链接时，重新执行第 1 步并加 `--overwrite`。卸载某个 Skill：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" uninstall "<Skill 名称>" --targets claude,codex
~~~

目录里有清单外文件时会跳过并说明原因，先帮用户移走需要保留的文件，确认后才加 `--force`。

## 更多

本地 ZIP 校验、安装预览、自定义 Skills 目录、手动导入用 ZIP 和直接运行网盘链接等细节见 [advanced.md](references/advanced.md)。
