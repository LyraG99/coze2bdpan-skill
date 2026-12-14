# coze2bdpan-skill

把 Skill 存到百度网盘，任意 AI 都能通过一条安装链接装上。本仓库包含：

| 能力 | 位置 | 用途 |
| --- | --- | --- |
| 迁移技能 `coze2bdpan` | `skills/coze2bdpan/` | 把扣子工作流或本地 Skill 上传到网盘，生成安装链接（一次性） |
| 安装技能 `bdpan-skill-installer` | `skills/bdpan-skill-installer/` | 从安装链接下载、安装 Skill（长期使用） |
| 浏览器插件「扣子工作流迁移助手」 | `extensions/coze-exporter/` | 在扣子编辑器导出工作流，并生成给 AI 的提示词（也可以用扣子自带的「导出」） |

## 整体流程

```mermaid
flowchart TB
    subgraph share["分享方：一次性迁移 · coze2bdpan"]
        A["扣子工作流"] -->|"浏览器插件导出"| B["中间 JSON"]
        A -->|"扣子「导出」（付费套餐）"| Z["工作流 ZIP"]
        B & Z -->|"转换 + 在 AI 中验证"| D["Skill 包"]
        C["本地 Skill"] -->|"打包"| D
    end
    D -->|"上传并分享"| E[("百度网盘")]
    subgraph use["使用方：长期使用 · bdpan-skill-installer"]
        F["下载"] --> G["安装到 Claude Code / Codex"] --> H["运行、更新、卸载"]
    end
    E -->|"安装链接 + 安装提示词"| use
```

我该用哪个：

- 想把扣子工作流搬出来：用[方式一](#方式一扣子工作流)。用浏览器插件导出，或用扣子自带的「导出」下载 ZIP（付费套餐），都需要 coze2bdpan 技能。
- 有自己的本地 Skill（带 `SKILL.md` 的文件夹或 ZIP），想分享给别人：用[方式二](#方式二本地-skill)，只需要 coze2bdpan 技能。
- 收到了别人发来的安装链接或安装提示词：看[从百度网盘安装 Skill](#从百度网盘安装-skillbdpan-skill-installer)，只需要 bdpan-skill-installer 技能。

两个技能互不依赖，下面每段提示词都已经包含安装对应技能的步骤，直接复制给 AI（Claude Code、Codex 等）即可。

## coze工作流上传到百度网盘（coze2bdpan）

### 方式一：扣子工作流

有两种导出方法，任选其一，后续的转换、验证和上传完全相同：

| | 浏览器插件导出 | 扣子自带的「导出」 |
| --- | --- | --- |
| 适用套餐 | 所有套餐 | 仅付费套餐 |
| 需要安装 | 浏览器插件 | 不需要 |
| 得到的文件 | 中间 JSON | `Workflow-<工作流名称>-draft-<数字>.zip` |

#### 用浏览器插件导出

**第 1 步：安装浏览器插件**（只需一次）。插件「扣子工作流迁移助手」就在本仓库的 [`extensions/coze-exporter/`](extensions/coze-exporter/) 目录，还没有上架 Chrome 应用商店，需要手动加载：

1. 下载本仓库，放到一个长期保留的目录（插件会一直从这里加载，不要删除）。有 git 时运行 `git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git ~/coze2bdpan-skill`；没有 git 时下载 [ZIP 压缩包](https://github.com/LyraG99/coze2bdpan-skill/archive/refs/heads/main.zip) 并解压。
2. 在 Chrome 打开 `chrome://extensions`，打开右上角的「开发者模式」，点「加载已解压的扩展程序」，选择其中的 `extensions/coze-exporter` 文件夹。
3. 刷新已经打开的扣子编辑器页面。

也可以把下面的提示词发给 AI，它会帮你下载插件，并一步步带你完成加载：

```text
请帮我安装浏览器插件「扣子工作流迁移助手」，它在 https://github.com/LyraG99/coze2bdpan-skill 仓库的 extensions/coze-exporter/ 目录。

1. 如果还没有安装 coze2bdpan 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2bdpan/scripts/install.py" install "<临时目录>/skills/coze2bdpan" --targets claude
   Codex 用 --targets codex；Windows 用 py -3 代替 python3。
2. 按 coze2bdpan 技能 SKILL.md 中「安装浏览器插件」的步骤，帮我把插件装进 Chrome。需要我在浏览器里操作的地方，一步一步告诉我。
```

**第 2 步：导出并交给 AI**。在扣子编辑器打开工作流，点插件图标，再点「生成 AI 指令」。插件会下载中间 JSON，并把下面这段提示词（已填好工作流名称和文件名）复制到剪贴板。把提示词和 JSON 文件一起发给 AI：

```text
请用 coze2bdpan 技能把我的扣子工作流「<工作流名称>」迁移成 Skill，并上传到我的百度网盘。
中间 JSON 文件是 <中间 JSON 文件名>（在我的浏览器下载目录，我会附上或告诉你路径）。

1. 如果还没有安装 coze2bdpan 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2bdpan/scripts/install.py" install "<临时目录>/skills/coze2bdpan" --targets claude
   Codex 用 --targets codex；Windows 用 py -3 代替 python3。
2. 按 coze2bdpan 技能 SKILL.md 中「方式一：迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

支持普通工作流、对话流和图像流。插件长时间没有识别到工作流，或你修改了工作流时，点插件右上角的「刷新页面」重新识别。

#### 用扣子自带的「导出」

在扣子的资源库列表或工作流编排页面点「导出」，下载得到 `Workflow-<工作流名称>-draft-<数字>.zip`。这个压缩包里是扣子自己格式的工作流定义，不是 Skill，不用解压。导出时不要勾选 HTTP 节点的鉴权信息。复制下面的提示词，把路径换成你的，然后发给 AI：

```text
请用 coze2bdpan 技能把我从扣子导出的工作流压缩包迁移成 Skill，并上传到我的百度网盘。
压缩包在 <Workflow-xxx.zip 路径>（我会附上或告诉你路径）。

1. 如果还没有安装 coze2bdpan 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2bdpan/scripts/install.py" install "<临时目录>/skills/coze2bdpan" --targets claude
   Codex 用 --targets codex；Windows 用 py -3 代替 python3。
2. 按 coze2bdpan 技能 SKILL.md 中「方式一：迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

压缩包里如果带了子工作流，只会转换主工作流，AI 会列出其余的子工作流，你可以单独导出再迁移。

### 方式二：本地 Skill

适用于带 `SKILL.md` 的 Skill 文件夹或它的 ZIP，例如你自己写的 Skill。扣子导出的工作流 ZIP 请用方式一。复制下面的提示词，把路径换成你的，然后发给 AI：

```text
请用 coze2bdpan 技能把我的本地 Skill 上传到我的百度网盘。
Skill 在 <Skill 文件夹或 ZIP 路径>（我会附上或告诉你路径）。

1. 如果还没有安装 coze2bdpan 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2bdpan/scripts/install.py" install "<临时目录>/skills/coze2bdpan" --targets claude
   Codex 用 --targets codex；Windows 用 py -3 代替 python3。
2. 按 coze2bdpan 技能 SKILL.md 中「方式二：上传本地 Skill」的步骤完成打包和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

两种方式完成后，AI 都会给你 `install_url`，以及一段可以直接转发给别人的安装提示词。文件保存在网盘的「我的应用数据/bdpan/coze-migration/」。

## 从百度网盘安装 Skill（bdpan-skill-installer）

把收到的安装提示词直接发给 AI。如果只拿到了安装链接，就复制下面的提示词，替换掉链接和名称：

```text
请用 bdpan-skill-installer 技能从百度网盘安装 Skill「<Skill 名称>」。
安装链接是 <install_url>（请完整保留，不要改动）。

1. 如果还没有安装 bdpan-skill-installer 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/bdpan-skill-installer/scripts/install.py" install "<临时目录>/skills/bdpan-skill-installer" --targets claude
   Codex 用 --targets codex；Windows 用 py -3 代替 python3。
2. 按 bdpan-skill-installer 技能 SKILL.md 中「1. 从网盘链接安装」的步骤完成下载和安装，需要我确认的事项逐一问我。
3. 最后告诉我安装路径，以及运行前还需要准备的模型、工具或凭据。
```

## 环境要求

- Python 3.9+、git。macOS 自带的 Python 就可以用。
- Chrome 111+，仅用浏览器插件导出时需要。
- 上传或从网盘下载时，需要官方 [baidu-drive 技能](https://github.com/baidu-netdisk/bdpan-storage/tree/main/skills/baidu-drive) 和 `bdpan` CLI，并完成网盘授权。缺少时 AI 会按技能说明引导你安装。

## 卸载

对 AI 说「卸载 coze2bdpan 技能」或「卸载 bdpan-skill-installer 技能」即可。浏览器插件在 `chrome://extensions` 中移除。

## 安全

- 下载后会自动核对文件，和分享时完全一致才安装。
- 插件导出前会过滤识别到的凭据，转换扣子导出的 ZIP 时会移除疑似凭据字段的原值；上传本地 Skill 时会提示疑似密钥的位置。分享前仍请检查内容。
- 包内代码只有在显式加了 `--run-local-code` 时才会执行。

## 许可证

[MIT](LICENSE)
