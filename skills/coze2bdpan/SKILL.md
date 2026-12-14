---
name: coze2bdpan
description: 把扣子（Coze）工作流或本地 Skill（带 SKILL.md 的文件夹或 ZIP）上传到百度网盘并生成安装链接。工作流用浏览器插件导出的中间 JSON 或扣子「导出」功能生成的 ZIP，转换为 Skill 并在当前 AI 中验证；本地 Skill 直接打包上传。也用于安装浏览器插件，以及安装、卸载本工具。
---

# coze2bdpan

本工具把 Skill 一次性上传到用户的百度网盘，生成任意 AI 都能安装的链接。支持两种来源：

- **方式一：扣子工作流**。用浏览器插件导出的中间 JSON，或扣子「导出」功能生成的工作流 ZIP，转换为 Skill（`scripts/convert.py`），在当前 AI 中验证（`scripts/validate.py`），然后上传。
- **方式二：本地 Skill**，即带 `SKILL.md` 的文件夹或它的 ZIP。打包（`scripts/pack.py`）后上传。扣子导出的工作流 ZIP 不是 Skill，要走方式一。

上传由 `scripts/upload.py` 完成。接收方用另一个技能 `bdpan-skill-installer` 从安装链接安装，不需要本工具。

下文命令中的 `<coze2bdpan 目录>` 是本 Skill 的安装路径。需要 Python 3.9+，只用标准库；Windows 用 `py -3` 代替 `python3`。生成的文件默认写到当前工作目录的 `out/`，请在用户的工作目录执行命令，不要在本 Skill 目录内存放产物。

## 安装与卸载本工具

从 git 仓库安装。克隆到临时目录，安装其中的 `skills/coze2bdpan/`，然后删除临时目录：

~~~bash
git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
python3 "<临时目录>/skills/coze2bdpan/scripts/install.py" install "<临时目录>/skills/coze2bdpan" --targets claude
~~~

Codex 用 `--targets codex`，两者都装用 `claude,codex`；其他宿主用 `export --skills-dir "<Skills 父目录>"`。更新已安装的旧版本时加 `--overwrite`。确认输出中 `package_kind` 为 tool，然后汇报 `release_version` 和安装路径。

浏览器插件不随本技能安装，用户需要时按「安装浏览器插件」执行。

迁移完成后，用户要求卸载时：

~~~bash
python3 "<coze2bdpan 目录>/scripts/install.py" uninstall coze2bdpan --targets claude,codex --purge-cache
~~~

`--purge-cache` 会同时删除 `~/.coze2bdpan` 下的构建缓存。目录里有清单外的文件时会跳过并说明原因，先帮用户移走需要保留的文件，确认后才加 `--force`。旧版工具 `coze2bdpan-skill`、`coze2cloudskill`、`coze-skill-installer` 用同样的方式卸载。浏览器插件需要用户在 `chrome://extensions` 中手动移除。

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

## 方式一：迁移扣子工作流

下面的 `<工作流文件>` 是以下两种文件之一，转换命令相同：

- 浏览器插件导出的 `coze-intermediate-*.json`。普通工作流、对话流和图像流都支持。
- 扣子「导出」功能生成的 `Workflow-<工作流名称>-draft-<数字>.zip`（也可能是 `-commit-` 或版本号）。该功能只有付费套餐提供。压缩包里是扣子自己格式的工作流定义，不是 Skill，不要解压或改用 `pack.py`。

扣子导出的 ZIP 只转换主工作流。压缩包里附带的子工作流会列入 `review_points`；需要时，请用户在扣子里单独导出子工作流，再分别迁移。疑似凭据的字段（如 HTTP 节点的鉴权信息）会在转换时移除原值。如果 ZIP 已加密，请用户重新导出，并且不要勾选导出鉴权信息。

### 1. 转换

~~~bash
python3 "<coze2bdpan 目录>/scripts/convert.py" "<工作流文件>"
~~~

报告字段：

- `archive`：生成的 ZIP，文件名为 `<skill 名称>-<包 SHA-256>.zip`。
- `migration_status`：`ready` 表示可以直接安装；`review` 表示有 `review_points` 需要用户确认。
- `host_nodes`：运行时需要由宿主 AI 执行的节点（模型、插件、非 Python 代码、知识库、图像、会话等）。

把 `review_points` 逐条告诉用户。常见的处理方式：

- 提示词缺失、需要给宿主写专门说明，或要把插件映射到 MCP 工具时，写一个覆盖文件并加 `--overrides`：`{"nodes": {"<节点 ID>": {"system_prompt": "...", "user_prompt": "...", "host_instruction": "...", "mcp_server": "...", "mcp_tool": "..."}}}`。也可以写 `name`、`description`。
- 名称默认由工作流名称生成，中文名会变成 `coze-workflow-<ID>`，可以用 `--name` 指定。
- Python 代码节点会生成可在本地运行的脚本；依赖第三方库时，需要在目标环境安装这些库。

### 2. 验证

用用户提供或认可的输入开始验证：

~~~bash
python3 "<coze2bdpan 目录>/scripts/validate.py" "<Skill ZIP>" --run-local-code --input '{"字段": "值"}'
~~~

- 返回 `awaiting_agent` 时，由你按 `request.instruction` 完成这一步：模型节点按渲染好的 `system_prompt`、`user_prompt` 生成符合 `output_schema` 的 JSON；插件节点用你拥有的等价工具完成；条件节点返回 `{"branch": "<端口>"}`。然后继续：

  ~~~bash
  python3 "<coze2bdpan 目录>/scripts/validate.py" "<Skill ZIP>" --run-local-code --answer '<该步骤的 JSON 对象>'
  ~~~

- 重复上一步直到返回 `complete`，把 `result` 交给用户核对。运行记录保存在 `case_file`。
- 用户确认结果，并确认所有 `review_points` 都已处理或可以接受后，重新转换，把这次运行写成包内示例：

  ~~~bash
  python3 "<coze2bdpan 目录>/scripts/convert.py" "<工作流文件>" --cases "<case_file>" --accept-review
  python3 "<coze2bdpan 目录>/scripts/replay.py" "<新 ZIP>" --run-local-code
  ~~~

  没有待复核事项时省略 `--accept-review`。回放结果的 `passed` 应为 true。`--accept-review` 只能在用户明确同意后使用，确认过的事项会写入包内的 `references/migration-review.json` 和 SKILL.md。

### 3. 上传

用新 ZIP 按「上传到百度网盘」执行。

## 方式二：上传本地 Skill

本地 Skill 是带 `SKILL.md` 的文件夹（用户自己写的，或已安装在 `~/.claude/skills/` 等目录中的），也可以是它的 ZIP。扣子导出的工作流 ZIP 不是 Skill，`pack.py` 会报错并提示，此时按「方式一：迁移扣子工作流」用 `convert.py` 转换。

`SKILL.md` 它的 frontmatter 要包含 `name`（小写字母、数字和连字符）。ZIP 可以带一层外层文件夹。

~~~bash
python3 "<coze2bdpan 目录>/scripts/pack.py" "<Skill ZIP 或目录>"
~~~

- `archive`：可以上传的 ZIP，文件名为 `<skill 名称>-<包 SHA-256>.zip`。`already_packaged` 为 true 表示原文件本来就是本工具生成的包，会原样使用。
- `possible_credentials`：疑似密钥所在的 `文件:行号`。逐条请用户确认：确实是真实密钥时，请用户删除或改为从环境变量读取，然后重新打包。确认这些都不是真实密钥后才能上传。
- 报错说文件名不合规时，帮用户把这些文件改成英文名并同步修改 SKILL.md 中的引用，然后重新打包。

然后用 `archive` 按「上传到百度网盘」执行。

## 上传到百度网盘

前置条件：

1. 已安装官方 [baidu-drive 技能](https://github.com/baidu-netdisk/bdpan-storage/tree/main/skills/baidu-drive) 1.7.8 或更新版本。缺少时，按宿主的流程从官方仓库安装 `skills/baidu-drive`。
2. `bdpan version --no-check-update` 显示 3.9.0 或更新版本。PATH 里找不到命令时检查 `~/.local/bin/bdpan`；缺少或版本过旧时，按官方技能的说明安装或更新。
3. 已按官方技能的授权流程接入用户自己的网盘。需要网页授权时由用户在浏览器完成，凭据由 CLI 管理。

先问用户分享有效期（0 为永久，或 1、7、30 天，默认 7）：

~~~bash
python3 "<coze2bdpan 目录>/scripts/upload.py" "<Skill ZIP>" --share-days 7
~~~

脚本会先校验包，上传到网盘的「我的应用数据/bdpan/coze-migration/<skill 名称>-<包 SHA-256>.zip」，回读下载后再校验一次，然后创建分享。向用户汇报时说明上传位置和分享有效期即可，不必展开哈希和校验细节。把 `install_url` 和 `install_prompt` 交给用户：`install_url` 自带包的 SHA-256；`install_prompt` 可以直接发给其他 AI，它会让对方用 `bdpan-skill-installer` 安装。返回 `authorize_baidu_drive` 时，按官方技能完成授权后重试。`review` 状态的包默认拒绝上传，必要时由用户决定是否加 `--allow-review`。

上传完成后迁移就结束了，可以提醒用户按「安装与卸载本工具」卸载本工具。
