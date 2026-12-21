# Bottack

面向 Claude Code 和 Codex 的工程协作插件，支持角色分工、任务编排和飞书多维表格需求管理，配套共享默认配置及会话启动 hook。技能文档使用简体中文。

入口为 [bottack:bot-mode](plugins/bottack/skills/bot-mode/SKILL.md)。[bottack:setup-bot](plugins/bottack/skills/setup-bot/SKILL.md) 配置各角色使用哪个执行工具，`bot-mode` 按分工调用本地 Codex 或 Claude Code。模型、认证、权限和运行环境沿用工具已有设置。

## 插件结构

仓库根目录提供插件市场清单，安装包为 [plugins/bottack](plugins/bottack/)。安装时保留整个插件目录。

| 插件内路径 | 用途 |
|---|---|
| `.claude-plugin/plugin.json` | Claude Code 插件清单 |
| `.codex-plugin/plugin.json` | Codex 插件清单 |
| `config.json` | 默认工具命令、角色分工和可选的需求管理配置 |
| `skills/` | 初始化、编排、飞书需求管理和辅助技能及其引用文档 |
| `hooks/` | 会话启动配置、脚本和入口提示 |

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

安装后启动新会话。Codex 中通过 `/hooks` 查看并按客户端要求信任 `Loading bottack routing` 钩子。客户端需要支持插件及相应 hook；本仓库提供的是注册配置。

仓库提交并推送后，也可将本地市场地址 `.` 换成 `ChaoqiYin/skills`。

## 升级已有项目

在客户端更新 Bottack 并启动新会话后，已有项目的 `.bottack/config.json` 和飞书任务表仍保持原样。在目标项目中调用 `bottack:setup-bot`，要求“预览项目配置升级”。核对改动后再应用。

[升级脚本](plugins/bottack/skills/setup-bot/references/upgrade.md)按现有配置和表结构识别可迁移的差异，无需指定原插件版本。脚本会在写入前备份项目配置。启用飞书时，只在原状态列补齐缺少的选项。升级时不要重置任务表，重置可能删除已有列及其数据。

## 使用

新项目先使用 `/bottack:setup-bot` 完成初始化，再用 `/bottack:bot-mode` 执行工程任务。Codex 中输入 `$`，从技能列表选择对应的 `bottack:setup-bot` 或 `bottack:bot-mode`。

例如：请检查这个接口的并发问题，明确根因，修复后验证实际行为。

启用会话 hook 后，初始化和角色分工配置路由到 `setup-bot`，工程执行路由到 `bot-mode`。简单问答可以直接回答。所有工程修改都要分派独立的实现和验证会话，即使只改一处文案。hook 提供入口提示，具体调用由技能执行。

## 编排规则与任务会话

角色键、职责和边界统一定义在 [角色定义](plugins/bottack/skills/bot-mode/references/roles.md)。各技能、配置和任务简报共用其中的固定英文键。

[任务触发规则](plugins/bottack/skills/bot-mode/references/routing.md) 规定设计前置条件、实现与诊断委派、局部修改分派、独立候选比较、敏感变更评审和最终验证。`coordinator` 记录已触发条件及证据；缺少专用技能时仍完成必要动作。

总体调度使用 `coordinator` 指定的工具。普通入口将目标、授权范围和项目路径交给 `coordinator` 会话，由 `coordinator` 派工、整合和验收。已承担该角色的会话直接继续协调流程。

每份任务简报第一行要求先读取 [worker.md](plugins/bottack/skills/bot-mode/worker.md)。各任务角色使用同一契约，按 `PASS`、`ISSUES` 或 `BLOCKED` 返回证据。新任务默认新会话，恢复任务会话须核对状态与输入版本。

## 辅助技能

辅助技能的正文使用简体中文，派工读取项目 `.bottack/config.json`，模型沿用本地工具设置。

| 技能 | 功能 |
|---|---|
| [cleanup](plugins/bottack/skills/cleanup/SKILL.md) | 领取前检查历史资源。验收后清理任务专属构建缓存和已归档的本地证据 |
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

绘制高清架构图时，[安装脚本](plugins/bottack/skills/architecture-diagram/scripts/ensure_d2.py) 使用 Python 3.8+ 检查系统命令和用户缓存。缺少 D2 0.11.0 时，从官方发布页下载对应平台的压缩包，校验 SHA-256 和程序版本后保存到 `~/.bottack/tools/d2/`，保留其他版本和系统设置。支持 macOS、Linux 和 Windows 的 x64、ARM64 架构。离线环境可提前在系统搜索路径中提供该版本。

例如，`coordinator` 使用 Codex，`implementation` 使用 Claude Code，`review` 使用 Codex。`candidates` 列表至少两项，每项启动独立会话，可以使用相同或不同工具。

模板和项目配置保存工具命令、角色映射及可选的 `repository`、`verification`、`issueTracker`，模型沿用本地设置。可使用 PATH 中的命令、绝对路径或用户已有的启动器。格式见 [角色与工具配置](plugins/bottack/skills/bot-mode/references/agents.md)。

初始化检查命令版本、帮助及必要的进程能力。真实调用是否成功，在执行任务后单独报告。重复初始化保留已确认分工，调整一个角色时保留其他设置。已有项目指令文件会补充配置引用。

插件根目录的 `config.json` 提供初始化建议。已有项目配置优先保留，插件更新不会改变项目分工。`bot-mode` 派工时只读取项目配置。

用户仅为本次任务更换角色工具时，调整随简报传递并优先于项目配置。持久修改通过 `setup-bot` 保存。

## 项目仓库授权

用 `setup-bot` 配置[任务分支权限](plugins/bottack/skills/bot-mode/references/repository.md)。权限保存在 `.bottack/config.json` 的 `repository.authorization` 中，默认关闭。启用自动交付后，机器人先检查代码。检查通过后，机器人提交代码、推送任务分支并创建或更新合并请求。

有权人员在飞书将任务从**待验收**手动改为**待合并**，即授权机器人合并本次验收的版本。

## 项目验证技能

验证者先按[主动准备验证环境](plugins/bottack/skills/autonomous-execution/SKILL.md#主动准备验证环境)检查项目配置，在授权范围内搭建隔离环境、创建临时账号和测试数据并试录。仍无法验证时，报告实际尝试、失败证据和恢复条件。

`setup-bot` 检查已有验证技能。需要新建时，使用 `create-verification-skill` 调查启动方式、操作入口及证据，再生成项目内的 `verify` 技能。默认路径为 `.bottack/skills/verify/SKILL.md`，实际运行通过后写入 `verification.skillPath`。

`bot-mode` 和 `verification` 会话从项目根目录解析该路径，读取相关功能索引后验收。未生成技能时继续使用项目已有检查，不能假设客户端会自动发现 `.bottack/skills/`。

## 飞书需求管理

[lark-issue-tracker](plugins/bottack/skills/lark-issue-tracker/SKILL.md) 使用现有多维表格记录需求、状态、依赖和交付证据，通过记录评论讨论问题。

1. 使用 `setup-bot` 启用需求管理并提供任务表链接。它解析资源 ID，按[标准重置说明](plugins/bottack/skills/lark-issue-tracker/references/configuration.md#标准重置)预览并确认九列表结构。自动执行、更新记录、评论和提及分别按授权保存，重置表结构不会改变这些授权。重置会删除多余或定义不符的非主列及其数据，请先备份。标题直接填写在首列“文本”。前置任务可留空，协调者会在领取前[判断并回写依赖](plugins/bottack/skills/lark-issue-tracker/references/dependencies.md#判断并回写前置任务)。
2. 配置保存到项目 `.bottack/config.json` 的 `issueTracker`。默认 `provider` 为 `none`，启用后为 `lark-base`。缺少必要信息时报告未完成，角色分工可独立完成。
3. 协调者按[任务状态表](plugins/bottack/skills/lark-issue-tracker/references/states.md#按状态接续)接续任务。所有进展发到原记录评论区，有负责人时先提及。进入待评审后，协调者自动分派独立评审，通过后立即启动功能验证。两项通过后，按[交付前检查](plugins/bottack/skills/lark-issue-tracker/references/delivery-check.md)补传所需附件并发布验收报告，再转为**待验收**。
4. 有合并请求时，机器人等待人工将任务改为[待合并](plugins/bottack/skills/lark-issue-tracker/references/delivery.md#待合并)。下次巡检时，机器人核对授权、提交和目标分支，再执行合并。确认仓库已合并后，机器人发布完成报告并将任务改为**已完成**。无合并请求时，机器人在人工验收通过后直接发布完成报告并更新状态。
5. 如果任务无法继续，先在授权范围内排查。仍有阻塞时，保存交接记录。飞书可用时，按授权在原记录评论区发送交接内容，并将任务改为**已阻塞**。分别核对评论、提及和状态更新权限。交接后结束该任务，其他已启动的独立任务继续运行。

功能任务提交录屏，结构变化附高清架构图及评论简图。无运行场景的文档任务按验收要求提供证据。同一记录、同一版本的同类报告只发一次。

首次启用飞书时，选择应用直连或本地命令行。默认选中应用直连。直连配置示例如下。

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

选择命令行时省略整个 `app`。此方式需要安装 `lark-cli` 及 `lark-base`、`lark-drive`、`lark-shared`，查询人员时还需 `lark-contact`。重置不修改飞书平台权限，不发布测试评论。字段和授权说明见 [需求管理配置](plugins/bottack/skills/lark-issue-tracker/references/configuration.md)。

## 阻塞交接

所有最终阻塞使用 [固定 JSON 格式](plugins/bottack/skills/bot-mode/references/handoff.md)，默认保存到项目 `.bottack/handoffs/<blockerKey>.json`。任务标识与 `issueKey` 决定文件名，换会话不更换阻塞标识。

[handoff.py](plugins/bottack/skills/bot-mode/scripts/handoff.py) 提供 `init`、`read`、`list`、`write` 和 `validate`，只操作本地文件。它检查结构、恢复证据和修订冲突，以锁和原子替换写入，保留原有尝试、评论 ID 与已确认远端结果。

记录状态更新、评论、提及和恢复状态各自保存结果。超时记为 `unknown`，先核对远端再决定重试。飞书不可用或缺少授权时，仍保留本地交接并报告未同步项。后续调用先读取未完成交接，核对技术恢复检查或业务回复、依赖及授权，再恢复任务，不创建调度服务。

## 执行工具调用

Codex 使用 `codex exec`，Claude Code 使用 `claude --print`。简报通过标准输入传递，调用方记录进程、日志和最终结果。具体步骤见 [调用与交接](plugins/bottack/skills/bot-mode/references/execution.md)。

目标会话可以通过简报中的绝对路径读取技能和任务会话契约。并发写入使用独立工作目录。工具不可用或权限拒绝时，返回具体失败及未完成部分。

## Hook

| 宿主 | 配置 | 事件 |
|---|---|---|
| Claude Code | [hooks.json](plugins/bottack/hooks/hooks.json) | 启动、恢复、清空、压缩 |
| Codex | [codex-hooks.json](plugins/bottack/hooks/codex-hooks.json) | 启动、恢复、清空、压缩、分叉 |

两个配置都调用同一个 POSIX shell 脚本，输出 [入口路由文本](plugins/bottack/hooks/session-start-context.md) 和两个入口技能的绝对路径。它只读取插件文件，不运行工程任务。当前脚本面向 macOS 和 Linux，Windows 原生运行尚未适配。

通过环境变量 `BOTTACK_SESSION_HOOK=off` 可关闭路由文本注入。关闭 hook 不会禁用显式技能调用。两个入口技能均设置 `disable-model-invocation: true`，调用行为以客户端支持的策略为准。

## 验证

```bash
python3 -m unittest discover -s tests -v
claude plugin validate ./plugins/bottack
claude plugin validate ./.claude-plugin/marketplace.json
```

这些检查验证插件清单、技能路径、hook、机器人身份脚本、决策日志和交接脚本。飞书脚本测试使用替身 CLI，不访问真实飞书。交接测试覆盖跨运行复用、未知写入、恢复证据及并发修订冲突。真实客户端中的 hook 启用、模型工具调用和飞书资源访问分别验证。

编排思路参考 [pstack-claude](https://github.com/michael-denyer/pstack-claude/tree/main/plugins/pstack)。
