# 接收、安装与回放参考

本文是 bdpan-skill-installer 的详细参考，SKILL.md 中的常用流程不够用时再查阅。命令中的 `<bdpan-skill-installer 目录>` 换成本工具的安装路径。

## 百度网盘前置依赖

从网盘接收前，先安装官方 [baidu-drive 技能](https://github.com/baidu-netdisk/bdpan-storage/tree/main/skills/baidu-drive) 1.7.8 或更新版本，以及官方 `bdpan` CLI 3.9.0 或更新版本。本地 ZIP 校验、安装、离线回放和 `--downloaded-zip` 接收不需要网盘。

1. 如果缺少技能，用当前 AI 工具安装技能的方式，从官方仓库安装 `skills/baidu-drive`。读取其中的 `SKILL.md` 和 `VERSION`，版本不足时按官方更新流程处理。
2. 执行 `bdpan version --no-check-update`。如果 PATH 找不到命令，检查 `~/.local/bin/bdpan`。按官方技能说明用 `scripts/install.sh` 安装缺少的 CLI，或按官方更新流程处理旧版。完成后重新核对版本。
3. 按官方技能的授权流程接入用户自己的百度网盘。需要网页授权时，由用户在浏览器完成。凭据由 CLI 管理。

## 获取并校验

完成前置检查和授权后，从用户的工作目录运行下列命令，用脚本的完整路径。分享者提供的安装链接 `install_url` 自带完整版本哈希，可能包含提取码，请保留整条链接。普通链接需搭配分享者通过可信渠道提供的完整哈希。所有 `receive.py` 命令都要带上 bdpan 必填字段 `--agentname`、`--session-input`、`--session-id`（宿主注入时还有 `--uid`、`--traceid`），填法见 SKILL.md「1. 从网盘链接安装」；下面的示例只写出 `--agentname`，漏传它时脚本会报错。

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<install_url 的完整值>" --install-targets codex --agentname "<当前 AI 工具名称>"
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<普通网盘分享链接>" ./received.zip --expected-hash "<完整包 SHA-256>" --agentname "<当前 AI 工具名称>"
~~~

目标为 Claude Code 时用 `--install-targets claude`，其他 AI 工具用 `--skills-dir`。省略安装目标只下载并核验。默认按完整哈希命名，保存到当前工作目录的 `out/`；在工具目录内执行时改存 `~/.bdpan-skill-installer/downloads/`。

网盘必须分享单个 ZIP。手动分享时，只要文件名保持 `<Skill 名称>-<SHA-256>.zip`，普通分享链接就能安装；改过文件名则需要完整安装链接或 `--expected-hash`。两种情况都会验证实际包哈希。下载可能在用户网盘中产生转存，请汇报返回的路径。若命令返回 `owned_version`，说明发布者已按相同文件 ID 验证自己的网盘文件。提取码单独提供时用 `--share-code`。接收方在同一台设备上为另一个账号授权了 bdpan 配置时，可加 `--bdpan-config "<配置路径>"`。要求必须走网盘转存时加 `--require-transfer`，并指定一个尚未存在的本地 ZIP 路径。

如果还没有配置 baidu-drive，或命令提示 `use_downloaded_zip`，请用户在百度网盘客户端或网页按原链接下载 ZIP，把原链接和本地 ZIP 一起交给安装器。校验仍使用原链接里的版本哈希，普通链接另外加 `--expected-hash`。

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<原安装链接>" --downloaded-zip "<本地 ZIP>" --install-targets codex --agentname "<当前 AI 工具名称>"
~~~

### 运行收到的网盘链接

用户确认来源并同意执行已复核的工作流时，把输入保存成 `{"input":{...}}` JSON 文件，在本地执行：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<完整安装链接>" --input-file "<输入 JSON>" --run-local-code --agentname "<当前 AI 工具名称>"
~~~

结果在 `workflow_run`。`complete` 时汇报 `result` 和 `package_hash`。`awaiting_agent` 时按「用自己的输入运行一次」处理请求，保存更新后的 `workflow_run.invocation`，用同一条链接和保存的 JSON 继续。已校验的本地 ZIP 可以复用。

### 校验已有 ZIP

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" verify "<本地 ZIP 或目录>"
~~~

已收到分享者从可信渠道给出的完整包哈希时，在校验和安装时都传 `--expected-hash "<SHA-256>"`。包内的哈希用于完整性检查，分享者身份需要用户自行确认。安装前查看 `skill_name`、`package_hash`、`required_credentials`、`required_mcp_tools`、`migration_status`、`review_points`、`review_evidence` 和 `scripts_compile_failures`。ZIP 直接读取和校验，无需先解压。

用户想先知道怎么跑时，查看 `run_requirements` 中的入参声明、示例输入和是否需要模型。示例是包自带的输入，实际运行前先让用户确认输入。

## 选择安装目标

用户希望先看影响时，先预览：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" plan "<本地 ZIP 或目录>" --targets codex --expected-hash "<包 SHA-256>"
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<安装链接>" --install-targets codex --plan-only --agentname "<当前 AI 工具名称>"
~~~

按 `installation_plan` 汇报可新装、同版复用和阻塞原因。

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" install "<本地 ZIP 或目录>" --targets codex,claude
~~~

Codex 使用 `~/.agents/skills`，Claude Code 使用 `~/.claude/skills`。只有包显式声明支持 Comate 时才可选择 `comate`。重复安装同一版本会直接复用；发现同名的其他版本时，按用户意愿加 `--overwrite`。

旧版工具运行后可能在安装目录留下 `out/`、导出文件或 Python 缓存。遇到同名冲突时，先把用户的下载、回执和导出文件移到工作目录，确认没有需要保留的改动后，再从 git 仓库重新克隆并加 `--overwrite` 安装。

`review` 或 `legacy` 包默认停在复核阶段。用户已处理相应问题并希望安装时才使用 `--allow-review`。Python 语法失败需要拿到修正后的包。安装只复制已校验的清单内容，不执行包内脚本。

其他 Agent 可以读取可信包的 `SKILL.md`，或导出到该 AI 工具的 Skills 父目录：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" export "<ZIP 或目录>" --skills-dir "<该 AI 工具的 Skills 父目录>"
~~~

### 为手动导入生成 ZIP

AI 工具提供 Skill 的 ZIP 导入功能时，生成以 Skill 名称为顶层目录的单包，导入或解压时保留这个目录：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" export-zip "<已就绪的 ZIP 或目录>" ./skill-for-import.zip --expected-hash "<完整包 SHA-256>"
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<完整网盘安装链接>" --export-zip ./skill-for-import.zip --agentname "<当前 AI 工具名称>"
~~~

网盘命令的导入包路径在 `import_zip.archive`，手动下载时可加 `--downloaded-zip "<本地 ZIP>"`。收到 `import_zip_error` 时，把具体原因告诉用户。

## 用自己的输入运行一次

使用已完成复核的 ZIP 或安装目录、可信渠道提供的完整包哈希，以及用户同意执行的输入。在工作区把 `{"input":{...}}` 写成 JSON 文件：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/replay.py" run "<ZIP 或已安装目录>" --expected-hash "<包 SHA-256>" \
  --input-file "<输入 JSON>" --run-local-code
~~~

`complete` 时读取 `result`。`awaiting_agent` 时按 `request` 由运行 Skill 的 AI 处理模型、插件或工具节点（插件节点声明了 `mcp_server`、`mcp_tool` 时用对应的 MCP 工具），把实际结果写入 `invocation.continuation.outputs[request.node_id]`，将更新后的整个 `invocation` 保存成 JSON 再运行。没有所需能力时把待处理节点告诉用户。

## 运行验收

用户明确要求验收并确认可以执行包内代码时，可在一次命令里安装并回放：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/install.py" install "<已审阅的 ZIP>" --targets codex --run-local-code
python3 "<bdpan-skill-installer 目录>/scripts/receive.py" "<原安装链接>" --install-targets codex --run-local-code --cases "<用例 JSON>" --agentname "<当前 AI 工具名称>"
~~~

没有单独用例时使用包内示例。报告的 `replay.targets` 按安装目录列出用例结果和差异。回放失败时返回失败状态，保留已校验的 ZIP 和完成的安装。也可以单独回放：

~~~bash
python3 "<bdpan-skill-installer 目录>/scripts/replay.py" "<ZIP 或目录>" --cases "<用例 JSON>" --run-local-code
~~~

用例中的 `agent_outputs` 是模型、插件等需要 AI 完成的步骤的录制输出，回放时直接使用。需要凭据时，由用户在目标 Agent 或 MCP 服务中配置对应类型。汇报安装路径、需要补的配置、实际输出与预期差异。
