# coze2bdpan-skill

把扣子（Coze）工作流或你自己的 Skill 存到百度网盘，生成一条安装链接。换一台电脑、换一个 AI 工具（Claude Code、Codex、WorkBuddy 等），或者分享给别人，发这条链接就能装上。

## 快速开始：找到场景，复制AI指令

不用自己敲命令：找到你的场景，点链接跳到对应的AI指令，把鼠标移到AI指令框上，点右上角的复制按钮，发给 AI 即可。AI指令里已经包含安装所需技能的步骤。

| 我想要 | 用哪种方式 | 复制哪段AI指令 |
| --- | --- | --- |
| 把扣子工作流搬出来（所有套餐） | [方式一 A：浏览器插件导出](#方式一-a用浏览器插件导出) | [AI指令 1](#ai指令-1安装浏览器插件) 装插件，再用 [AI指令 2](#ai指令-2迁移扣子工作流插件导出) 迁移 |
| 把扣子工作流搬出来（付费套餐，不想装插件） | [方式一 B：扣子自带的「导出」](#方式一-b用扣子自带的导出) | [AI指令 3](#ai指令-3迁移扣子导出的压缩包) |
| 把自己写的 Skill 存到网盘，或分享给别人 | [方式二：上传本地 Skill](#方式二上传本地-skill) | [AI指令 4](#ai指令-4上传本地-skill) |
| 用收到的安装链接装 Skill | [从网盘安装](#从百度网盘安装-skill) | [AI指令 5](#ai指令-5从网盘安装-skill) |

## 整体流程

```mermaid
flowchart TB
    subgraph m1["方式一：迁移扣子工作流 · coze2skill"]
        A["扣子工作流"] -->|"A：浏览器插件导出"| B["中间 JSON"]
        A -->|"B：扣子「导出」（付费套餐）"| Z["工作流 ZIP"]
        B & Z -->|"转换 + 在 AI 中验证"| P["Skill 包"]
    end
    subgraph m2["方式二：上传本地 Skill · bdpan-skill-share"]
        C["本地 Skill"] -->|"打包"| D["Skill 包"]
    end
    P -->|"bdpan-skill-share 上传"| E[("我的百度网盘")]
    D -->|"上传"| E
    subgraph use["从网盘安装 · bdpan-skill-installer"]
        F["下载并校验"] --> G["安装到 Claude Code / Codex / 其他 AI 工具"] --> H["运行、更新、卸载"]
    end
    E -->|"安装链接 + 安装AI指令"| use
```

本仓库包含三个技能和一个浏览器插件，各管一段，按需安装（AI指令会自动安装需要的那几个）：

| 技能或插件 | 用途 |
| --- | --- |
| `coze2skill` | 把扣子工作流转换成 Skill，并在 AI 中验证 |
| `bdpan-skill-share` | 把 Skill 上传到你的百度网盘，生成安装链接 |
| `bdpan-skill-installer` | 用安装链接下载、安装 Skill，之后负责运行、更新、卸载 |
| 浏览器插件「扣子工作流迁移助手」 | 在扣子编辑器里导出工作流，并生成给 AI 的AI指令 |

## 方式一：迁移扣子工作流

流程：**导出工作流 → AI 转换成 Skill → 在 AI 中验证 → 上传到百度网盘 → 拿到安装链接**。

导出有两种方法，任选其一，后面的步骤完全相同：

| | A：浏览器插件导出 | B：扣子自带的「导出」 |
| --- | --- | --- |
| 适用套餐 | 所有套餐 | 仅付费套餐 |
| 需要安装 | 浏览器插件 | 不需要 |
| 得到的文件 | 中间 JSON | `Workflow-<工作流名称>-draft-<数字>.zip` |

### 方式一 A：用浏览器插件导出

**第 1 步：安装浏览器插件**（只需一次）。插件在本仓库的 [`extensions/coze-exporter/`](extensions/coze-exporter/) 目录，还没有上架 Chrome 应用商店，需要手动加载。最省事的做法是把下面的AI指令发给 AI，它会帮你下载插件，并一步步带你完成加载。

#### AI指令 1：安装浏览器插件

```text
请帮我安装浏览器插件「扣子工作流迁移助手」，它在 https://github.com/LyraG99/coze2bdpan-skill 仓库的 extensions/coze-exporter/ 目录。

1. 先从 git 仓库安装或更新 coze2skill 技能（已是最新版会自动跳过），完成后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude --overwrite
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"（WorkBuddy 为 ~/.workbuddy/skills）。
   Windows 用 py -3 代替 python3。
2. 按 coze2skill 技能 SKILL.md 中「安装浏览器插件」的步骤，帮我把插件装进 Chrome。需要我在浏览器里操作的地方，一步一步告诉我。
```

想自己动手的话：

1. 下载本仓库，放到一个长期保留的目录（插件会一直从这里加载，不要删除）。有 git 时运行 `git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git ~/coze2bdpan-skill`；没有 git 时下载 [ZIP 压缩包](https://github.com/LyraG99/coze2bdpan-skill/archive/refs/heads/main.zip) 并解压。
2. 在 Chrome 打开 `chrome://extensions`，打开右上角的「开发者模式」，点「加载已解压的扩展程序」，选择其中的 `extensions/coze-exporter` 文件夹。
3. 刷新已经打开的扣子编辑器页面。

**第 2 步：导出工作流**。在扣子编辑器打开工作流，点插件图标，再点「生成 AI 指令」。插件会下载中间 JSON，并把AI指令 2（已填好工作流名称和文件名）复制到剪贴板。

**第 3 步：发给 AI**。把剪贴板里的AI指令和 JSON 文件一起发给 AI。AI 会完成转换、验证和上传，最后给你安装链接。

#### AI指令 2：迁移扣子工作流（插件导出）

插件会自动复制这段AI指令，一般不用手动复制。

```text
请用 coze2skill 技能把我的扣子工作流「<工作流名称>」迁移成 Skill，再用 bdpan-skill-share 技能上传到我的百度网盘。
中间 JSON 文件是 <中间 JSON 文件名>（在我的浏览器下载目录，我会附上或告诉你路径）。

1. 先从 git 仓库安装或更新 coze2skill、bdpan-skill-share 技能（已是最新版会自动跳过），完成后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude --overwrite
   python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude --overwrite
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"（WorkBuddy 为 ~/.workbuddy/skills）。
   Windows 用 py -3 代替 python3。
2. 按 coze2skill 技能 SKILL.md 中「迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

支持普通工作流、对话流和图像流。插件长时间没有识别到工作流，或你修改了工作流时，点插件右上角的「刷新页面」重新识别。

### 方式一 B：用扣子自带的「导出」

**第 1 步：导出工作流**。在扣子的资源库列表或工作流编排页面点「导出」，下载得到 `Workflow-<工作流名称>-draft-<数字>.zip`。这个压缩包里是扣子自己格式的工作流定义，不是 Skill，不用解压。导出时不要勾选 HTTP 节点的鉴权信息。

**第 2 步：发给 AI**。复制下面的AI指令，把路径换成你的压缩包路径，然后发给 AI。

#### AI指令 3：迁移扣子导出的压缩包

```text
请用 coze2skill 技能把我从扣子导出的工作流压缩包迁移成 Skill，再用 bdpan-skill-share 技能上传到我的百度网盘。
压缩包在 <Workflow-xxx.zip 路径>（我会附上或告诉你路径）。

1. 先从 git 仓库安装或更新 coze2skill、bdpan-skill-share 技能（已是最新版会自动跳过），完成后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude --overwrite
   python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude --overwrite
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"（WorkBuddy 为 ~/.workbuddy/skills）。
   Windows 用 py -3 代替 python3。
2. 按 coze2skill 技能 SKILL.md 中「迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

压缩包里如果带了子工作流，只会转换主工作流，AI 会列出其余的子工作流，你可以单独导出再迁移。

## 方式二：上传本地 Skill

流程：**打包 Skill → 上传到百度网盘 → 拿到安装链接**。

适用于带 `SKILL.md` 的 Skill 文件夹或它的 ZIP，例如你自己写的 Skill，或已经装在 `~/.claude/skills/` 里的 Skill。扣子导出的工作流 ZIP 请用方式一 B。复制下面的AI指令，把路径换成你的 Skill 路径，然后发给 AI。

#### AI指令 4：上传本地 Skill

```text
请用 bdpan-skill-share 技能把我的本地 Skill 上传到我的百度网盘。
Skill 在 <Skill 文件夹或 ZIP 路径>（我会附上或告诉你路径）。

1. 先从 git 仓库安装或更新 bdpan-skill-share 技能（已是最新版会自动跳过），完成后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude --overwrite
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"（WorkBuddy 为 ~/.workbuddy/skills）。
   Windows 用 py -3 代替 python3。
2. 按 bdpan-skill-share 技能 SKILL.md 中「上传本地 Skill」的步骤完成打包和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

两种方式完成后，AI 都会给你 `install_url`，以及一段安装AI指令。Skill 保存在网盘的「我的应用数据/bdpan/my-skills/」。想在另一台电脑或另一个 AI 工具里用，或者分享给别人，都是把这段安装AI指令发给那边的 AI。

## 从百度网盘安装 Skill

流程：**下载并校验 → 安装到 AI 工具 → 运行、更新、卸载**。

收到别人发来的安装AI指令，直接发给 AI 即可。如果只拿到了安装链接，就复制下面的AI指令，替换掉链接和名称。

#### AI指令 5：从网盘安装 Skill

```text
请用 bdpan-skill-installer 技能从百度网盘安装 Skill「<Skill 名称>」。
安装链接是 <install_url>（请完整保留，不要改动）。

1. 先从 git 仓库安装或更新 bdpan-skill-installer 技能（已是最新版会自动跳过），完成后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/bdpan-skill-installer/scripts/install.py" install "<临时目录>/skills/bdpan-skill-installer" --targets claude --overwrite
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"（WorkBuddy 为 ~/.workbuddy/skills）。
   Windows 用 py -3 代替 python3。
2. 按 bdpan-skill-installer 技能 SKILL.md 中「1. 从网盘链接安装」的步骤，用其中的 receive.py 完成下载和安装，不要直接用 bdpan 下载这个链接。需要我确认的事项逐一问我。
3. 最后告诉我安装路径，以及运行前还需要准备的模型、工具或凭据。
```

自己分享的链接也可以直接装：百度网盘不允许转存自己的分享，安装技能会识别出来，改为直接读取你网盘里的原文件。

## 环境要求

- Python 3.9+、git。macOS 自带的 Python 就可以用。
- Chrome 111+，仅方式一 A 需要。
- 上传或从网盘下载时，需要官方 [baidu-drive 技能](https://github.com/baidu-netdisk/bdpan-storage/tree/main/skills/baidu-drive) 和 `bdpan` CLI，并完成网盘授权。缺少时 AI 会按技能说明引导你安装。

## 卸载

对 AI 说「卸载 coze2skill 技能」「卸载 bdpan-skill-share 技能」或「卸载 bdpan-skill-installer 技能」即可。浏览器插件在 `chrome://extensions` 中移除。

## 安全

- 下载后会自动核对文件，和分享时完全一致才安装。
- 插件导出前会过滤识别到的凭据，转换扣子导出的 ZIP 时会移除疑似凭据字段的原值；上传本地 Skill 时会提示疑似密钥的位置。分享前仍请检查内容。
- 包内代码只有在显式加了 `--run-local-code` 时才会执行。
- 调用 `bdpan` 时会附带技能名称、版本、AI 工具名称、随机会话 ID 和你本轮发给 AI 的原话，这些是 bdpan 必填字段；原话里有 Token、密码等凭据时不会发送原话。

## 许可证

[MIT](LICENSE)
