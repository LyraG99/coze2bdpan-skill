---
name: coze2skill
description: 把扣子（Coze）工作流转换成 Skill，并在当前 AI 中逐步验证。输入是浏览器插件导出的中间 JSON，或扣子「导出」功能生成的工作流 ZIP。转换完成后交给 bdpan-skill-share 技能上传到百度网盘。也用于安装浏览器插件「扣子工作流迁移助手」，以及安装、卸载本工具。
---

# coze2skill

本工具把扣子工作流转换成任意 AI 都能运行的 Skill：转换（`scripts/convert.py`），在当前 AI 中验证（`scripts/validate.py`），把验证过的运行写成包内示例并回放（`scripts/replay.py`）。

**转换出的 Skill 只在本机，必须上传到百度网盘、拿到 `install_url`，迁移才算完成。** 上传由另一个技能 `bdpan-skill-share` 负责，见下文「3. 上传到百度网盘」。转换、验证都只是中间步骤，每完成一步就直接进入下一步，不要停在转换或验证之后等用户提醒。用户明确表示暂不上传时，先说明后果（Skill 只能留在这台电脑上，无法分享，也无法在其他设备安装），再停下。

下文命令中的 `<coze2skill 目录>` 是本 Skill 的安装路径。需要 Python 3.9+，只用标准库；Windows 用 `py -3` 代替 `python3`。生成的文件默认写到当前工作目录的 `out/`，请在用户的工作目录执行命令，不要在本 Skill 目录内存放产物。

## 安装与卸载本工具

从 git 仓库安装。克隆到临时目录，安装其中的 `skills/coze2skill/`，然后删除临时目录：

~~~bash
git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude --overwrite
~~~

Codex 用 `--targets codex`，两者都装用 `claude,codex`；其他 AI 工具把 `install` 换成 `export`，把 `--targets claude` 换成 `--skills-dir "<该工具的 Skills 目录>"`（WorkBuddy 为 `~/.workbuddy/skills`）。`--overwrite` 会把已安装的旧版本更新到最新，已是最新版时自动跳过。确认输出中 `package_kind` 为 tool，然后汇报 `release_version` 和安装路径。

浏览器插件不随本技能安装，用户需要时按「安装浏览器插件」执行。

用户要求卸载时：

~~~bash
python3 "<coze2skill 目录>/scripts/install.py" uninstall coze2skill --targets claude,codex --purge-cache
~~~

`--purge-cache` 会同时删除 `~/.coze2skill` 下的构建缓存。目录里有清单外的文件时会跳过并说明原因，先帮用户移走需要保留的文件，确认后才加 `--force`。旧版工具 `coze2bdpan`、`coze2bdpan-skill`、`coze2cloudskill`、`coze-skill-installer` 用同样的方式卸载。浏览器插件需要用户在 `chrome://extensions` 中手动移除。

## 安装浏览器插件

插件「扣子工作流迁移助手」位于仓库 https://github.com/LyraG99/coze2bdpan-skill 的 `extensions/coze-exporter/`，尚未上架 Chrome 应用商店。开始前先把这一点告诉用户。Chrome 不允许程序直接安装未上架的插件，所以由你准备好文件，再一步步引导用户在浏览器里完成加载。不要修改 Chrome 的配置文件，也不要使用 `--load-extension` 之类的启动参数。

1. 把仓库克隆到一个长期保留的目录，插件以后会一直从这里加载，所以不要放在临时目录。默认用 `~/coze2bdpan-skill`（Windows 为 `%USERPROFILE%\coze2bdpan-skill`）；目录已存在时，改用 `git -C "<目录>" pull` 更新：

   ~~~bash
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git ~/coze2bdpan-skill
   ~~~

   没有 git 时，下载 https://github.com/LyraG99/coze2bdpan-skill/archive/refs/heads/main.zip 并解压，解压后的仓库目录名为 `coze2bdpan-skill-main`。

2. 打开扩展管理页：macOS 运行 `open -a "Google Chrome" "chrome://extensions"`，Windows 运行 `start chrome chrome://extensions`，Linux 运行 `google-chrome chrome://extensions`。Edge 用 `edge://extensions`。打不开时，请用户在地址栏输入这个地址。
3. 请用户打开页面右上角的「开发者模式」，点「加载已解压的扩展程序」，然后选择 `<目录>/extensions/coze-exporter` 文件夹。把完整路径发给用户：在 macOS 的选择窗口里可以按 Cmd+Shift+G 粘贴路径，在 Windows 里可以把路径粘贴到地址栏。
4. 请用户确认列表中出现了「扣子工作流迁移助手」，并建议点工具栏的拼图图标把它固定。已经打开的扣子编辑器页面需要刷新一次，插件才会生效。

更新插件时，先运行 `git -C "<目录>" pull`，再请用户在 `chrome://extensions` 中点插件卡片上的刷新按钮。

## 迁移扣子工作流

下面的 `<工作流文件>` 是以下两种文件之一，转换命令相同：

- 浏览器插件导出的 `coze-intermediate-*.json`。普通工作流、对话流和图像流都支持。
- 扣子「导出」功能生成的 `Workflow-<工作流名称>-draft-<数字>.zip`（也可能是 `-commit-` 或版本号）。该功能只有付费套餐提供。压缩包里是扣子自己格式的工作流定义，不是 Skill，不要解压。

扣子导出的 ZIP 只转换主工作流。压缩包里附带的子工作流会列入 `review_points`；需要时，请用户在扣子里单独导出子工作流，再分别迁移。疑似凭据的字段（如 HTTP 节点的鉴权信息）会在转换时移除原值。如果 ZIP 已加密，请用户重新导出，并且不要勾选导出鉴权信息。

整个流程是转换、验证、上传三步，一口气做完。转换成功后先告诉用户：「Skill 已经生成，但还只在这台电脑上；接下来验证一遍，然后上传到你的百度网盘，生成可以分享和在其他设备安装的链接。」

### 1. 转换

~~~bash
python3 "<coze2skill 目录>/scripts/convert.py" "<工作流文件>"
~~~

报告字段：

- `archive`：生成的 ZIP，文件名为 `<skill 名称>-<包 SHA-256>.zip`。
- `migration_status`：`ready` 表示可以直接安装；`review` 表示有 `review_points` 需要用户确认。
- `host_nodes`：本地脚本跑不了、运行时要交给 AI 完成的步骤（调用模型、插件、非 Python 代码、知识库、图像、会话等）。
- `next`：下一步该做什么。

把 `review_points` 逐条告诉用户。常见的处理方式：

- 提示词缺失、需要告诉 AI 这一步具体怎么做，或要把插件映射到 MCP 工具时，写一个覆盖文件并加 `--overrides`：`{"nodes": {"<节点 ID>": {"system_prompt": "...", "user_prompt": "...", "host_instruction": "...", "mcp_server": "...", "mcp_tool": "..."}}}`。`host_instruction` 是写给运行 Skill 的 AI 的补充说明。也可以写 `name`、`description`。
- 名称默认由工作流名称生成，中文名会变成 `coze-workflow-<ID>`，可以用 `--name` 指定。
- Python 代码节点会生成可在本地运行的脚本；依赖第三方库时，需要在目标环境安装这些库。

### 2. 验证

用用户提供或认可的输入开始验证：

~~~bash
python3 "<coze2skill 目录>/scripts/validate.py" "<Skill ZIP>" --run-local-code --input '{"字段": "值"}'
~~~

- 返回 `awaiting_agent` 时，由你按 `request.instruction` 完成这一步：模型节点按渲染好的 `system_prompt`、`user_prompt` 生成符合 `output_schema` 的 JSON；插件节点用你拥有的等价工具完成；条件节点返回 `{"branch": "<端口>"}`。然后继续：

  ~~~bash
  python3 "<coze2skill 目录>/scripts/validate.py" "<Skill ZIP>" --run-local-code --answer '<该步骤的 JSON 对象>'
  ~~~

- 重复上一步直到返回 `complete`，把 `result` 交给用户核对。运行记录保存在 `case_file`。
- 用户确认结果，并确认所有 `review_points` 都已处理或可以接受后，重新转换，把这次运行写成包内示例：

  ~~~bash
  python3 "<coze2skill 目录>/scripts/convert.py" "<工作流文件>" --cases "<case_file>" --accept-review
  python3 "<coze2skill 目录>/scripts/replay.py" "<新 ZIP>" --run-local-code
  ~~~

  没有待复核事项时省略 `--accept-review`。回放结果的 `passed` 应为 true。`--accept-review` 只能在用户明确同意后使用，确认过的事项会写入包内的 `references/migration-review.json` 和 SKILL.md。

### 3. 上传到百度网盘

这一步不能省略。回放通过后，用 `bdpan-skill-share` 技能上传新 ZIP：它已经是可上传的 Skill 包，不需要再打包。

- 没有安装 `bdpan-skill-share`，或它的版本比本工具旧（旧版读不了新包）：从同一个仓库安装或更新，已是最新版会自动跳过：

  ~~~bash
  git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
  python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude --overwrite
  ~~~

- 然后按它的 SKILL.md 中「上传到百度网盘」执行，主动问用户分享有效期。

最后把 `install_url` 和 `install_prompt` 交给用户。
