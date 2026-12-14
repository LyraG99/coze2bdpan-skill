# coze2bdpan-skill

用自己的百度网盘管理 Skill：把 Skill 存进网盘，换一台电脑、换一个 AI 工具，发一条安装链接就能装上，之后也能更新、卸载，还可以分享给别人。扣子（Coze）工作流也能先转换成 Skill 再存进来。

| 技能或插件 | 位置 | 用途 |
| --- | --- | --- |
| 存入网盘 `bdpan-skill-share` | `skills/bdpan-skill-share/` | 把 Skill 上传到你的网盘，生成安装链接 |
| 从网盘安装 `bdpan-skill-installer` | `skills/bdpan-skill-installer/` | 用安装链接把 Skill 装到 Claude Code、Codex 等 AI 工具，并负责更新、卸载 |
| 扣子工作流转 Skill `coze2skill` | `skills/coze2skill/` | 把扣子工作流转换成 Skill 并在 AI 中验证，然后交给 bdpan-skill-share 上传 |
| 浏览器插件「扣子工作流迁移助手」 | `extensions/coze-exporter/` | 在扣子编辑器导出工作流，并生成给 AI 的提示词（也可以用扣子自带的「导出」） |

三个技能各管一段，互不依赖，按需安装。

## 整体流程

```mermaid
flowchart TB
    subgraph coze["扣子工作流转 Skill · coze2skill（可选）"]
        A["扣子工作流"] -->|"浏览器插件导出"| B["中间 JSON"]
        A -->|"扣子「导出」（付费套餐）"| Z["工作流 ZIP"]
        B & Z -->|"转换 + 在 AI 中验证"| P["Skill 包"]
    end
    subgraph share["存入网盘 · bdpan-skill-share"]
        C["本地 Skill"] -->|"打包"| D["Skill 包"]
        D --> U["上传并生成安装链接"]
    end
    P -->|"直接上传"| U
    U --> E[("我的百度网盘")]
    subgraph use["装到任意 AI · bdpan-skill-installer"]
        F["下载"] --> G["安装到 Claude Code / Codex / 其他 AI 工具"] --> H["运行、更新、卸载"]
    end
    E -->|"安装链接：自己换设备用，或分享给别人"| use
```

我该用哪个：

- 有自己的 Skill（带 `SKILL.md` 的文件夹或 ZIP），想存到网盘、在别的电脑或 AI 工具里用，或分享给别人：看[把 Skill 存到百度网盘](#把-skill-存到百度网盘bdpan-skill-share)。
- 手上有安装链接或安装提示词（自己存的或别人发的）：看[从百度网盘安装 Skill](#从百度网盘安装-skillbdpan-skill-installer)。
- 想把扣子工作流搬出来变成 Skill：看[把扣子工作流转成 Skill](#把扣子工作流转成-skillcoze2skill)。

下面每段提示词都已经包含安装所需技能的步骤，直接复制给 AI（Claude Code、Codex、WorkBuddy 等）即可。

## 把 Skill 存到百度网盘（bdpan-skill-share）

适用于带 `SKILL.md` 的 Skill 文件夹或它的 ZIP，例如你自己写的 Skill，或已经装在 `~/.claude/skills/` 里的 Skill。复制下面的提示词，把路径换成你的，然后发给 AI：

```text
请用 bdpan-skill-share 技能把我的本地 Skill 上传到我的百度网盘。
Skill 在 <Skill 文件夹或 ZIP 路径>（我会附上或告诉你路径）。

1. 如果还没有安装 bdpan-skill-share 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"。
   Windows 用 py -3 代替 python3。
2. 按 bdpan-skill-share 技能 SKILL.md 中「上传本地 Skill」的步骤完成打包和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

完成后，AI 会给你 `install_url`，以及一段安装提示词。Skill 保存在网盘的「我的应用数据/bdpan/my-skills/」。想在另一台电脑或另一个 AI 工具里用，或者分享给别人，都是把这段安装提示词发给那边的 AI。

## 从百度网盘安装 Skill（bdpan-skill-installer）

把安装提示词直接发给 AI。如果只拿到了安装链接，就复制下面的提示词，替换掉链接和名称：

```text
请用 bdpan-skill-installer 技能从百度网盘安装 Skill「<Skill 名称>」。
安装链接是 <install_url>（请完整保留，不要改动）。

1. 如果还没有安装 bdpan-skill-installer 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/bdpan-skill-installer/scripts/install.py" install "<临时目录>/skills/bdpan-skill-installer" --targets claude
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"。
   Windows 用 py -3 代替 python3。
2. 按 bdpan-skill-installer 技能 SKILL.md 中「1. 从网盘链接安装」的步骤，用其中的 receive.py 完成下载和安装，不要直接用 bdpan 下载这个链接。需要我确认的事项逐一问我。
3. 最后告诉我安装路径，以及运行前还需要准备的模型、工具或凭据。
```

自己分享的链接也可以直接装：百度网盘不允许转存自己的分享，安装技能会识别出来，改为直接读取你网盘里的原文件。

## 把扣子工作流转成 Skill（coze2skill）

coze2skill 负责转换和验证，完成后交给 bdpan-skill-share 上传到网盘，所以下面的提示词会同时安装这两个技能。有两种导出方法，任选其一，后续步骤完全相同：

| | 浏览器插件导出 | 扣子自带的「导出」 |
| --- | --- | --- |
| 适用套餐 | 所有套餐 | 仅付费套餐 |
| 需要安装 | 浏览器插件 | 不需要 |
| 得到的文件 | 中间 JSON | `Workflow-<工作流名称>-draft-<数字>.zip` |

### 用浏览器插件导出

**第 1 步：安装浏览器插件**（只需一次）。插件「扣子工作流迁移助手」就在本仓库的 [`extensions/coze-exporter/`](extensions/coze-exporter/) 目录，还没有上架 Chrome 应用商店，需要手动加载：

1. 下载本仓库，放到一个长期保留的目录（插件会一直从这里加载，不要删除）。有 git 时运行 `git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git ~/coze2bdpan-skill`；没有 git 时下载 [ZIP 压缩包](https://github.com/LyraG99/coze2bdpan-skill/archive/refs/heads/main.zip) 并解压。
2. 在 Chrome 打开 `chrome://extensions`，打开右上角的「开发者模式」，点「加载已解压的扩展程序」，选择其中的 `extensions/coze-exporter` 文件夹。
3. 刷新已经打开的扣子编辑器页面。

也可以把下面的提示词发给 AI，它会帮你下载插件，并一步步带你完成加载：

```text
请帮我安装浏览器插件「扣子工作流迁移助手」，它在 https://github.com/LyraG99/coze2bdpan-skill 仓库的 extensions/coze-exporter/ 目录。

1. 如果还没有安装 coze2skill 技能，先从 git 仓库安装，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"。
   Windows 用 py -3 代替 python3。
2. 按 coze2skill 技能 SKILL.md 中「安装浏览器插件」的步骤，帮我把插件装进 Chrome。需要我在浏览器里操作的地方，一步一步告诉我。
```

**第 2 步：导出并交给 AI**。在扣子编辑器打开工作流，点插件图标，再点「生成 AI 指令」。插件会下载中间 JSON，并把下面这段提示词（已填好工作流名称和文件名）复制到剪贴板。把提示词和 JSON 文件一起发给 AI：

```text
请用 coze2skill 技能把我的扣子工作流「<工作流名称>」迁移成 Skill，再用 bdpan-skill-share 技能上传到我的百度网盘。
中间 JSON 文件是 <中间 JSON 文件名>（在我的浏览器下载目录，我会附上或告诉你路径）。

1. 如果还没有安装 coze2skill、bdpan-skill-share 技能，先从 git 仓库安装缺少的，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude
   python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"。
   Windows 用 py -3 代替 python3。
2. 按 coze2skill 技能 SKILL.md 中「迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

支持普通工作流、对话流和图像流。插件长时间没有识别到工作流，或你修改了工作流时，点插件右上角的「刷新页面」重新识别。

### 用扣子自带的「导出」

在扣子的资源库列表或工作流编排页面点「导出」，下载得到 `Workflow-<工作流名称>-draft-<数字>.zip`。这个压缩包里是扣子自己格式的工作流定义，不是 Skill，不用解压。导出时不要勾选 HTTP 节点的鉴权信息。复制下面的提示词，把路径换成你的，然后发给 AI：

```text
请用 coze2skill 技能把我从扣子导出的工作流压缩包迁移成 Skill，再用 bdpan-skill-share 技能上传到我的百度网盘。
压缩包在 <Workflow-xxx.zip 路径>（我会附上或告诉你路径）。

1. 如果还没有安装 coze2skill、bdpan-skill-share 技能，先从 git 仓库安装缺少的，安装后删除临时目录：
   git clone --depth 1 https://github.com/LyraG99/coze2bdpan-skill.git "<临时目录>"
   python3 "<临时目录>/skills/coze2skill/scripts/install.py" install "<临时目录>/skills/coze2skill" --targets claude
   python3 "<临时目录>/skills/bdpan-skill-share/scripts/install.py" install "<临时目录>/skills/bdpan-skill-share" --targets claude
   Codex 用 --targets codex；其他 AI 工具把 install 换成 export、--targets claude 换成 --skills-dir "<该工具的 Skills 目录>"。
   Windows 用 py -3 代替 python3。
2. 按 coze2skill 技能 SKILL.md 中「迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。
3. 最后给我 install_url 和 install_prompt。
```

压缩包里如果带了子工作流，只会转换主工作流，AI 会列出其余的子工作流，你可以单独导出再迁移。

## 环境要求

- Python 3.9+、git。macOS 自带的 Python 就可以用。
- Chrome 111+，仅用浏览器插件导出扣子工作流时需要。
- 上传或从网盘下载时，需要官方 [baidu-drive 技能](https://github.com/baidu-netdisk/bdpan-storage/tree/main/skills/baidu-drive) 和 `bdpan` CLI，并完成网盘授权。缺少时 AI 会按技能说明引导你安装。

## 卸载

对 AI 说「卸载 bdpan-skill-share 技能」「卸载 bdpan-skill-installer 技能」或「卸载 coze2skill 技能」即可。浏览器插件在 `chrome://extensions` 中移除。

## 安全

- 下载后会自动核对文件，和分享时完全一致才安装。
- 插件导出前会过滤识别到的凭据，转换扣子导出的 ZIP 时会移除疑似凭据字段的原值；上传本地 Skill 时会提示疑似密钥的位置。分享前仍请检查内容。
- 包内代码只有在显式加了 `--run-local-code` 时才会执行。
- 调用 `bdpan` 时会附带技能名称、版本、AI 工具名称和随机会话 ID，供网盘侧统计调用来源；不会发送你的对话内容。

## 许可证

[MIT](LICENSE)
