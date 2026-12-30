# Bottack

Bottack 在 Claude Code、Codex 和 Antigravity (`agy`) 中编排工程任务，也支持用飞书多维表格管理需求。安装插件后，无需派工的普通开发请求仍按项目原有规则执行。

用 [bottack:setup-bot](plugins/bottack/skills/setup-bot/SKILL.md) 配置项目。日常巡检和领单用 [bottack:bot-start](plugins/bottack/skills/bot-start/SKILL.md)。处理指定工程任务用 [bottack:bot-mode](plugins/bottack/skills/bot-mode/SKILL.md)。

## 插件结构

仓库根目录提供插件市场清单，安装包为 [plugins/bottack](plugins/bottack/)。安装时保留整个插件目录。

| 插件内路径 | 用途 |
|---|---|
| `.antigravity-plugin/plugin.json` | Antigravity (`agy`) 插件清单 |
| `.claude-plugin/plugin.json` | Claude Code 插件清单 |
| `.codex-plugin/plugin.json` | Codex 插件清单 |
| `config.json` | 默认工具命令、角色分工和可选的需求管理配置 |
| `hooks.json` | Antigravity 会话启动钩子 |
| `hooks/` | 会话启动钩子和派工提示 |
| `skills/` | 初始化、编排、飞书需求管理和辅助技能及其引用文档 |

## 安装

在仓库根目录选择对应宿主执行。

Claude Code：

```bash
claude plugin marketplace add .
claude plugin install bottack@chaoqiyin-skills
```

Codex：

```bash
codex plugin marketplace add .
codex plugin add bottack@chaoqiyin-skills
```

首次安装或更新插件后，在 Codex 中用 `/hooks` 检查 `Loading bottack routing`。核对插件来源和脚本路径后，将该钩子设为可信，再启动新会话。Codex 不会运行未受信任的钩子。

Antigravity (`agy`)：

```bash
agy plugin install ./plugins/bottack
```

仓库提交并推送后，也可将本地市场地址 `.` 换成 `ChaoqiYin/skills`；Antigravity 也可直接从仓库目录安装：

```bash
agy plugin install https://github.com/ChaoqiYin/skills/tree/main/plugins/bottack
```

安装后可用 `agy plugin list` 或在交互会话中用 `/hooks` 核对已安装插件与钩子。

## 升级已有项目

1. 在客户端更新 Bottack，启动新会话。插件更新会保留项目配置和飞书任务表。
2. 检查项目的 `AGENTS.md` 和 `CLAUDE.md`。旧版插件可能在这些文件中写入全局派工要求。升级不会改写这些文件。若要求仅适用于 Bottack，请将范围限定为 `bot-mode` 工作流。保留项目自己的规则。
3. 在目标项目中调用 `bottack:setup-bot`，要求“预览项目配置升级”。核对改动后再应用。

[升级脚本](plugins/bottack/skills/setup-bot/references/upgrade.md)按现有配置和表结构识别可迁移的差异，无需指定原插件版本。预览会列出要移除的旧仓库和飞书授权设置。升级后，旧设置中的任务范围、来源和停止条件不再生效。仍需限制时，在本轮指令中写明。升级保留合法的 `issueTracker.fields.parentRecord`，并会在写入前备份项目配置。启用飞书时，升级脚本补齐状态选项和“任务类型”选项，保留原字段标识、选项顺序、颜色和记录且不回填历史类型，复用已核验的“用户附件”或补建缺失列，并核验已有“父记录”关联列或补建本表单向单值关联列，回读后才保存映射；名称重复、占用或类型、目标表、方向和单值冲突在写入前停止。升级保留已有记录、附件和关联关系，不重命名或修改已有列。升级时不要重置任务表，重置可能删除已有列及其数据。

## 使用

在 Claude Code 中输入下表中的命令。在 Codex 中输入 `$`，从技能列表选择对应的技能。在 Antigravity 中直接输入 `/<技能名>` 调用。

| 目标 | Claude Code | Codex | Antigravity |
|---|---|---|---|
| 初始化项目或升级配置 | `/bottack:setup-bot` | `bottack:setup-bot` | `/setup-bot` |
| 启动一轮巡检和领单 | `/bottack:bot-start` | `$bottack:bot-start` | `/bot-start` |
| 处理指定工程任务 | `/bottack:bot-mode` | `bottack:bot-mode` | `/bot-mode` |
| 单独解释代码 | `/bottack:how` | `bottack:how` | `/how` |

单独调用配置或辅助技能时，只执行该技能规定的步骤。即使项目将 `.bottack/config.json` 纳入版本管理，升级配置也不会触发工程派工或项目构建。

### 启动一轮巡检

`bot-start` 先同步远端基准分支，再交给 `bot-mode` 巡检和领单。默认跨轮次最多同时处理 5 个任务。同一任务的多个会话只占一个名额。名额已满时仍会巡检。无法安全快进时，保留本地改动，不用过期代码领单。巡检结束且无可执行任务时退出。

可在命令后临时调整本轮行为，无需修改项目配置。例如在 Codex 中输入任一命令。

- `$bottack:bot-start 最多并发 3 个任务`
- `$bottack:bot-start 跳过同步`
- `$bottack:bot-start 只巡检，不领单`

只巡检时仍会处理已有任务。若只想查看状态，请指定“只读巡检”。

## 编排规则与任务会话

`bot-mode` 的编排规则适用于本次工作流及其派生、交接和恢复的任务。工作流内的工程修改都需要独立的实现和验证会话。局部修改也遵守这条规则。

协调者按[任务触发规则](plugins/bottack/skills/bot-mode/references/routing.md)判断当前阶段需要哪些技能，再按路径读取相应的 `SKILL.md`。任务简报只传递当前[角色](plugins/bottack/skills/bot-mode/references/roles.md)需要的技能路径。

总体调度使用 `coordinator` 指定的工具。`bot-mode` 将目标、任务范围和项目路径交给 `coordinator` 会话，由 `coordinator` 派工、整合和验收。已承担该角色的会话直接继续协调流程。

协调简报指定总体编排或辅助技能。其他角色的简报首行要求按绝对路径读取 [worker.md](plugins/bottack/skills/bot-mode/worker.md)。各任务角色使用同一契约，按 `PASS`、`ISSUES` 或 `BLOCKED` 返回证据。新任务默认新会话，恢复任务会话须核对状态与输入版本。

## 辅助技能

辅助技能的正文使用简体中文，派工读取项目 `.bottack/config.json`，模型沿用本地工具设置。

| 技能 | 功能 |
|---|---|
| [cleanup](plugins/bottack/skills/cleanup/SKILL.md) | 清理已完成任务的本地产物，处理飞书已取消任务 |
| [autonomous-execution](plugins/bottack/skills/autonomous-execution/SKILL.md) | 协调者和执行角色共用的决策规则，说明何时自行处理、核对授权或报告阻塞 |
| [architecture-diagram](plugins/bottack/skills/architecture-diagram/SKILL.md) | 根据交付版本绘制中文架构变更图，放入飞书验收和完成评论 |
| [architect](plugins/bottack/skills/architect/SKILL.md) | 设计接口、数据结构和状态归属，并核对实现偏差 |
| [how](plugins/bottack/skills/how/SKILL.md) | 从代码解释入口、调用链、数据流和失败分支 |
| [why](plugins/bottack/skills/why/SKILL.md) | 从提交、讨论和需求记录查证设计依据 |
| [verification-video](plugins/bottack/skills/verification-video/SKILL.md) | 指导项目录屏，给原片添加中文字幕和高亮，抽帧检查成片 |
| [create-verification-skill](plugins/bottack/skills/create-verification-skill/SKILL.md) | 生成项目验证技能及功能索引，运行证明后登记路径 |
| [interrogate](plugins/bottack/skills/interrogate/SKILL.md) | 使用独立 `review` 会话检查改动，核实问题后报告 |
| [arena](plugins/bottack/skills/arena/SKILL.md) | 获取独立 `candidates` 方案，交给 `judge` 比较并整合验证 |
| [swarm](plugins/bottack/skills/swarm/SKILL.md) | 按范围并行分工或竞速，检查每项产物及整合结果 |
| [show-me-your-work](plugins/bottack/skills/show-me-your-work/SKILL.md) | 追加决策日志，关联证据，按需复用独立评审结果 |

单独调用辅助技能时，保留其流程和阶段。需要组织多个会话时，只交接一次 `coordinator`；已分配角色的会话只执行本次简报，不重新启动完整任务。

## 配置角色分工

`setup-bot` 读取 [config.json](plugins/bottack/config.json) 中的默认工具命令和角色分工，检查本地命令，确认后保存到项目根目录 `.bottack/config.json`。所有入口共用这份项目配置。

初始化、修改配置和接入飞书不写任务日志，也不分配运行目录。选择生成验证技能时，`setup-bot` 单独记录生成过程。配置完成且技能登记通过回读检查后，协调者立即[清理本次日志、临时资源和由此清空的目录](plugins/bottack/skills/setup-bot/SKILL.md#清理生成任务)。失败或中断时保留恢复所需的记录，接续完成后再清理。

绘制高清架构图时，[安装脚本](plugins/bottack/skills/architecture-diagram/scripts/ensure_d2.py) 使用 Python 3.8+ 检查系统命令和用户缓存。缺少 D2 0.11.0 时，从官方发布页下载对应平台的压缩包，校验 SHA-256 和程序版本后保存到 `~/.bottack/tools/d2/`，保留其他版本和系统设置。支持 macOS、Linux 和 Windows 的 x64、ARM64 架构。离线环境可提前在系统搜索路径中提供该版本。

例如，`coordinator` 使用 Codex，`implementation` 使用 Claude Code，`review` 使用 Codex。`candidates` 列表至少两项，每项启动独立会话，可以使用相同或不同工具。

模板和项目配置保存工具命令、角色映射及可选的 `verification`、`issueTracker`，模型沿用本地设置。可使用 PATH 中的命令、绝对路径或用户已有的启动器。格式见 [角色与工具配置](plugins/bottack/skills/bot-mode/references/agents.md)。

初始化检查命令版本、帮助及必要的进程能力。真实调用是否成功，在执行任务后单独报告。重复初始化保留已确认分工，调整一个角色时保留其他设置。已有项目指令文件会补充配置引用。

插件根目录的 `config.json` 提供初始化建议。已有项目配置优先保留，插件更新不会改变项目分工。`bot-mode` 派工时只读取项目配置。

用户仅为本次任务更换角色工具时，调整随简报传递并优先于项目配置。持久修改通过 `setup-bot` 保存。

## 任务交付

`bot-mode` 按任务范围和平台权限交付成果。只读任务不写入。用户要求仅在本地处理时，机器人不写入远端。

本地检查通过后，机器人按[仓库交付流程](plugins/bottack/skills/bot-mode/references/repository.md)通过 Git 提交代码并推送任务分支，环境已配置平台工具且项目需要合并请求时再创建或更新合并请求。任务关联飞书需求时，机器人在原记录中更新状态、报告进展。工作流禁止强推或部署，未获合并授权前不直接推送目标分支。

## 项目验证技能

验证者先按[主动准备验证环境](plugins/bottack/skills/autonomous-execution/SKILL.md#主动准备验证环境)检查项目配置，在授权范围内搭建隔离环境、创建临时账号和测试数据并试录。仍无法验证时，报告实际尝试、失败证据和恢复条件。

`setup-bot` 检查已有验证技能。需要新建时，使用 `create-verification-skill` 调查启动方式、操作入口及证据，再生成项目内的 `verify` 技能。默认路径为 `.bottack/skills/verify/SKILL.md`，实际运行通过后写入 `verification.skillPath`。

`bot-mode` 和 `verification` 会话从项目根目录解析该路径，读取相关功能索引后验收。未生成技能时继续使用项目已有检查，不能假设客户端会自动发现 `.bottack/skills/`。

## 飞书需求管理

[lark-issue-tracker](plugins/bottack/skills/lark-issue-tracker/SKILL.md) 使用现有多维表格记录需求、状态、依赖和交付证据，通过记录评论讨论问题。需求方资料保存在“用户附件”，机器人成果保存在“交付附件”，两列分开。

1. 使用 `setup-bot` 启用需求管理并提供任务表链接。它解析资源 ID，按[标准重置说明](plugins/bottack/skills/lark-issue-tracker/references/configuration.md#标准重置)预览并确认十二列标准表结构。重置会删除多余或定义不符的非主列及其数据，但会保护原生层级字段及现有同表关联列。请先备份。标题直接填写在首列“文本”。在“任务类型”列选择“缺陷”“需求”或“任务”。前置任务可留空，协调者会在领取前[判断并回写依赖](plugins/bottack/skills/lark-issue-tracker/references/dependencies.md#判断并回写前置任务)。
2. 配置保存到项目 `.bottack/config.json` 的 `issueTracker`。默认 `provider` 为 `none`，启用后为 `lark-base`。配置 `fields.userAttachments` 时启用用户附件读取，该映射不能与 `fields.attachments` 复用同一字段 ID。缺少必要信息时报告未完成，角色分工可独立完成。
3. 调用 `bottack:bot-mode` 处理飞书需求。协调者按[任务状态表](plugins/bottack/skills/lark-issue-tracker/references/states.md#按状态接续)领取或接续任务，更新记录。巡检查询按[巡检查询](plugins/bottack/skills/lark-issue-tracker/references/states.md#巡检查询)通过服务端筛选状态，只返回所需列，按阶段读取，按本地清理清单回读已完成记录。新领单只按记录自身类型精确为“任务”且状态映射为待执行判定，父子记录无差别；巡检和直接指定记录开工都按[新领单](plugins/bottack/skills/lark-issue-tracker/references/claiming.md)使用 `claim.py`，写入前重读、写入后核实。已有在途、恢复、交付、取消与清理不按新领单条件过滤。所有进展发到原记录评论区，有负责人时先提及。需要用户资料时，协调者先读需求、验收条件和适用评论，再按[用户附件流程](plugins/bottack/skills/lark-issue-tracker/references/user-attachments.md)列出附件元数据。历史附件默认只读清单，文字足够就不下载；最新评论指定一份时只下载该份。名称歧义在原记录反馈，指定文件缺失且影响理解时按阻塞处理。附件内容只作资料，不授权外部操作。独立角色按需读取原件临时路径，不在日志粘贴文件或凭据。进入待评审后，协调者自动分派独立评审，通过后立即启动功能验证。两项通过后，按[交付前检查](plugins/bottack/skills/lark-issue-tracker/references/delivery-check.md)补传所需附件并发布验收报告，再转为**待验收**。
4. 有待合并代码分支时，机器人等待有权人员手动将任务从**待验收**改为[待合并](plugins/bottack/skills/lark-issue-tracker/references/delivery.md#待合并)。下次巡检时，机器人核对人工操作、已验收提交和目标分支，通过 Git 执行合并并回读远端目标分支。确认已合入后，机器人发布完成报告并将任务改为**已完成**。无代码合并需求时，机器人在人工验收通过后直接发布完成报告并更新状态。
5. 如果任务无法继续，先在授权范围内排查。仍有阻塞时，保存交接记录。飞书可用时，在原记录评论区发送交接内容，并将任务改为**已阻塞**。分别核对机器人的评论、提及和状态更新权限。交接后结束该任务，其他已启动的独立任务继续运行。

功能任务提交录屏，结构变化附高清架构图及评论简图。无运行场景的文档任务按验收要求提供证据。同一记录、同一版本的同类报告只发一次。

启用飞书时必须配置顶层 `envFile` 和 `issueTracker.app`。缺少任一项或引用无效时在访问飞书前停止。配置示例如下。

```json
{
  "envFile": ".bottack/.env",
  "issueTracker": {
    "provider": "lark-base",
    "app": {
      "appIdEnv": "${FEISHU_APP_ID}",
      "appSecretEnv": "${FEISHU_APP_SECRET}"
    }
  }
}
```

在项目的 `.bottack/.env` 中填写实际值，勿提交此文件。

```dotenv
FEISHU_APP_ID=
FEISHU_APP_SECRET=
```

所有模块共用顶层 `envFile` 指定的文件。相对路径以项目根目录为准，也支持绝对路径和以 `~/` 开头的路径。两个凭据字段用 `${变量名}` 引用文件中的不同变量。路径缺失、为空或为 `null` 时，脚本报错。

已有飞书配置缺少应用凭据时，先按[旧项目迁移](plugins/bottack/skills/lark-issue-tracker/references/configuration.md#旧项目迁移)补齐 `issueTracker.app` 和 `envFile`，填写凭据后重新运行项目升级。已有目标、状态和字段映射保持不变。字段和平台权限说明见 [需求管理配置](plugins/bottack/skills/lark-issue-tracker/references/configuration.md)。配置 `fields.userAttachments` 时，应用权限检查还会核对用户附件下载权限，优先使用 `docs:document.media:download`，也已认可 `drive:drive:readonly` 或 `drive:drive`。未配置时不额外要求。

## 阻塞交接

所有最终阻塞使用 [固定 JSON 格式](plugins/bottack/skills/bot-mode/references/handoff.md)，默认保存到项目 `.bottack/handoffs/<blockerKey>.json`。任务标识与 `issueKey` 决定文件名，换会话不更换阻塞标识。

[handoff.py](plugins/bottack/skills/bot-mode/scripts/handoff.py) 提供 `init`、`read`、`list`、`write` 和 `validate`，只操作本地文件。它检查结构、恢复证据和修订冲突，以锁和原子替换写入，保留原有尝试、评论 ID 与已确认远端结果。

记录状态更新、评论、提及和恢复状态各自保存结果。超时记为 `unknown`，先核对远端再决定重试。飞书不可用或机器人权限不足时，仍保留本地交接并报告未同步项。后续调用先读取未完成交接，核对技术恢复检查或业务回复、依赖及平台权限，再恢复任务，不创建调度服务。

## 清理任务产物

任务完成后，协调者立即清理该任务在 `.bottack/` 下的决策日志、交付副本、交接记录和运行目录。飞书任务以原记录回读为**已完成**为准。待验收、待合并等未完成任务的产物继续保留。清理不影响项目配置、凭据、验证技能或飞书附件。

协调者确认飞书任务已取消后，停止执行任务。按[取消清理流程](plugins/bottack/skills/cleanup/references/cancellation.md)，协调者核实分支归属后用 Git 删除该任务独占的远端分支，存在开放合并请求且平台工具可用时顺手关闭，最后清理本地产物。讨论和提交历史会保留。若分支改动已经合入目标分支，协调者不修改仓库，也不回滚提交。

每次巡检都会检查残留文件。也可以调用 [bottack:cleanup](plugins/bottack/skills/cleanup/SKILL.md) 清理当前项目中已完成或已取消任务的本地产物。只想核对文件时，要求预览即可。协调者保留共享、在用、归属不明的文件和唯一交付件。

用户附件缓存在运行目录的 `cache/user-attachments/`。使用结束后等待最后一个读写会话退出，协调者按[清理用户附件缓存](plugins/bottack/skills/cleanup/SKILL.md#清理用户附件缓存)预览后执行删除。巡检只补清已登记运行中经核验闲置的残留，不拆锁，不误删独占证据，保留飞书原件和交付附件。删除本地文件不能清除模型上下文中的内容。

## 执行工具调用

Codex 使用 `codex exec`，Claude Code 使用 `claude --print`，Antigravity 使用 `agy --input-format text --output-format json --disable-slash-commands`。简报通过标准输入传递，调用方记录进程、日志和最终结果。具体步骤见 [调用与交接](plugins/bottack/skills/bot-mode/references/execution.md)。

目标会话可以通过简报中的绝对路径读取技能和任务会话契约。并发写入使用独立工作目录。工具不可用或权限拒绝时，返回具体失败及未完成部分。

## 技能加载

`SessionStart` 钩子只注入[派工提示](plugins/bottack/hooks/session-start-context.md)和 `bot-mode/SKILL.md`、`bot-mode/worker.md` 的绝对路径。会话在委派工程任务或启动多智能体协作前读取派工规则。普通请求缺少有效项目配置时暂停派工，不自动初始化或领单。子会话优先按启动简报指定的路径接续任务。钩子提供提示，不能拦截工具调用。要关闭提示，在启动客户端前设置环境变量 `BOTTACK_SESSION_HOOK=off`。

每个技能都声明禁止隐式调用的客户端策略。

| 客户端 | 技能目录内的文件 | 设置 |
|---|---|---|
| Claude Code | `SKILL.md` 文件头 | `disable-model-invocation: true` |
| Codex | `agents/openai.yaml` | `policy` 下的 `allow_implicit_invocation: false` |
| Antigravity | `SKILL.md` 文件头 | `disable-model-invocation: true` |

## 验证

```bash
python3 -m unittest discover -s tests -v
agy plugin validate ./plugins/bottack
claude plugin validate ./plugins/bottack
claude plugin validate ./.claude-plugin/marketplace.json
```

这些检查验证插件清单、技能路径、调用策略、机器人身份脚本、决策日志和交接脚本。飞书脚本测试使用本地替身，不访问真实飞书。交接测试覆盖跨运行复用、未知写入、恢复证据及并发修订冲突。请在真实客户端中分别验证技能调用、工具执行和飞书资源访问。

编排思路参考 [pstack-claude](https://github.com/michael-denyer/pstack-claude/tree/main/plugins/pstack)。
