# Bottack

面向 Claude Code 和 Codex 的工程协作插件，支持角色分工、任务编排和飞书多维表格需求管理，配套共享默认配置及会话启动 hook。技能文档使用简体中文。

入口为 [bottack:bot-mode](plugins/bottack/skills/bot-mode/SKILL.md)。[bottack:setup-bot](plugins/bottack/skills/setup-bot/SKILL.md) 配置各角色使用哪个执行工具，`bot-mode` 按分工调用本地 Codex 或 Claude Code。模型、认证、权限和运行环境沿用工具已有设置。

## 插件结构

仓库根目录提供插件市场清单，安装包为 [plugins/bottack](plugins/bottack/)。安装时保留整个插件目录。

| 插件内路径 | 用途 |
|---|---|
| `.claude-plugin/plugin.json` | Claude Code 插件清单 |
| `.codex-plugin/plugin.json` | Codex 插件清单 |
| `models.json` | 默认工具命令、角色分工和可选的需求管理配置 |
| `skills/` | `setup-bot`、`bot-mode`、`lark-issue-tracker` 及引用文档 |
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

## 使用

先在实际目标项目中使用 `/bottack:setup-bot` 完成初始化，再用 `/bottack:bot-mode` 执行工程任务。Codex 中输入 `$`，从技能列表选择对应的 `bottack:setup-bot` 或 `bottack:bot-mode`。

例如：请检查这个接口的并发问题，明确根因，修复后验证实际行为。

启用会话 hook 后，初始化和角色分工配置路由到 `setup-bot`，工程执行路由到 `bot-mode`。简单任务可以直接处理。hook 提供入口提示，具体调用由技能执行。

## 编排规则与任务会话

角色键、职责和边界统一定义在 [角色定义](plugins/bottack/skills/bot-mode/references/roles.md)。两个技能、配置和任务简报共用其中的固定英文键。

[任务触发规则](plugins/bottack/skills/bot-mode/references/routing.md) 规定设计前置条件、实现与诊断委派、局部修改例外、独立候选比较、敏感变更评审和最终验证。`coordinator` 记录已触发条件及证据；缺少专用技能时仍完成必要动作。

总体调度使用 `coordinator` 指定的工具。普通入口将目标、授权范围和项目路径交给 `coordinator` 会话，由 `coordinator` 派工、整合和验收。已承担该角色的会话直接继续协调流程。

每份任务简报第一行要求先读取 [worker.md](plugins/bottack/skills/bot-mode/worker.md)。各任务角色使用同一契约，按 `PASS`、`ISSUES` 或 `BLOCKED` 返回证据。新任务默认新会话，恢复任务会话须核对状态与输入版本。

## 配置角色分工

`setup-bot` 读取 [models.json](plugins/bottack/models.json) 中的默认工具命令和角色分工，检查本地命令，确认后保存到项目根目录 `.bottack/models.json`。所有入口共用这份项目配置。

例如，`coordinator` 使用 Codex，`implementation` 使用 Claude Code，`review` 使用 Codex。`candidates` 列表至少两项，每项启动独立会话，可以使用相同或不同工具。

模板和项目配置保存工具命令、角色映射及可选的 `issueTracker`，模型沿用本地设置。可使用 PATH 中的命令、绝对路径或用户已有的启动器。格式见 [角色与工具配置](plugins/bottack/skills/bot-mode/references/agents.md)。

初始化检查命令版本、帮助及必要的进程能力。真实调用是否成功，在执行任务后单独报告。重复初始化保留已确认分工，调整一个角色时保留其他设置。已有项目指令文件会补充配置引用。

插件根目录的 `models.json` 提供初始化建议。已有项目配置优先保留，插件更新不会改变项目分工。`bot-mode` 派工时只读取项目配置。

用户仅为本次任务更换角色工具时，调整随简报传递并优先于项目配置。持久修改通过 `setup-bot` 保存。

## 飞书需求管理

[lark-issue-tracker](plugins/bottack/skills/lark-issue-tracker/SKILL.md) 使用现有多维表格记录需求、状态、依赖和交付证据，通过记录评论讨论问题。

1. 使用 `setup-bot` 启用需求管理并提供任务表链接。它解析资源 ID，映射现有字段和状态，记录已有授权及业务决定权限。
2. 配置保存到项目 `.bottack/models.json` 的 `issueTracker`。默认 `provider` 为 `none`，启用后为 `lark-base`。缺少必要信息时报告未完成，角色分工可独立完成。
3. `bot-mode` 关联需求后，由 `coordinator` 按授权更新进展。交付进入评审或验收阶段，满足项目验收规则后才标记完成。
4. 缺少业务决定时，保存阻塞和恢复条件，按授权在记录评论中提及责任人，然后结束本次任务运行。后续已有调用核验回复、依赖及权限后恢复任务，不创建定时器或监听器。

需求操作通过技能内的 `lark_bot.py` 固定使用机器人身份。需要已安装的 `lark-cli` 及 `lark-base`、`lark-drive`、`lark-shared`，查询人员时还需 `lark-contact`。初始化只核验读取能力，不发布测试评论。字段和授权说明见 [需求管理配置](plugins/bottack/skills/lark-issue-tracker/references/configuration.md)。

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

这些检查验证插件清单、技能路径、hook 和机器人身份脚本。脚本测试使用替身 CLI，不访问真实飞书。真实客户端中的 hook 启用、模型工具调用和飞书资源访问分别验证。

编排思路参考 [pstack-claude](https://github.com/michael-denyer/pstack-claude/tree/main/plugins/pstack)。
