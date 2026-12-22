---
name: lark-issue-tracker
disable-model-invocation: true
description: 使用飞书多维表格管理需求和问题，维护记录、状态与依赖，通过记录评论处理阻塞，并在后续运行中恢复任务。用于创建、更新、查询或执行项目配置范围内的飞书需求。
---

# 管理飞书需求

读取项目 `.bottack/config.json` 中的 `issueTracker`，使用配置指定的多维表格。需求保存在记录中，讨论保存在该记录的评论中。

单独调用本技能时，只处理用户指定的需求管理操作。只读请求不改记录、不发通知。

[工程编排](../bot-mode/SKILL.md)启动后，协调者使用机器人身份更新记录，通过原记录的[评论与回复](references/comments.md#评论与回复)发布进展。已有相关讨论时，回复原评论。协调者核对机器人权限和远端结果。

需要用户介入时，遵循[反馈规则](../autonomous-execution/SKILL.md#需要用户介入时)。

## 按操作读取

| 操作 | 说明 |
|---|---|
| 初始化、切换接入、重置表格 | [需求管理配置](references/configuration.md)，由 `setup-bot` 组织 |
| 查询、创建或更新需求 | [维护记录](references/records.md) |
| 分解、领取或恢复需求 | [前置任务](references/dependencies.md)、[状态接续](references/states.md#按状态接续) |
| 发布进展、回复或提及 | [评论与回复](references/comments.md#评论与回复) |
| 评审、验收、巡检待合并记录或完成交付 | [交付流程](references/delivery.md)、[交付报告](references/reports.md) |
| 执行或巡检时确认任务已取消 | [清理已取消的任务](../cleanup/references/cancellation.md) |
| 发生阻塞或恢复执行 | [飞书阻塞同步](references/blockers.md) |

未启用时由 `setup-bot` 配置。缺少目标、字段或权限时报告缺项，继续其他不受影响的工作。执行前核对未完成交接。查询不触发领取、状态变更或外部通知。不要创建调度器或监听器。

## 使用机器人身份

存在 `issueTracker.app` 时按[接入方式](references/configuration.md#接入方式)使用内置接口，跳过外部飞书技能检查。仅省略该成员时读取 `lark-base`、`lark-drive` 和 `lark-shared`，需要核验人员标识时再读取 `lark-contact`。先检查简报传递的已定位绝对路径，没有可读路径时从当前技能列表按名称查找。缺少依赖时报告对应能力，不假设它们安装在本插件内。

所有需求读取、更新、评论、回复和人员查询都通过 [lark_bot.py](scripts/lark_bot.py) 执行：

```bash
python3 "$tracker_skill_directory/scripts/lark_bot.py" --project "$project_root" base +record-get \
	--base-token "$base_token" --table-id "$table_id" --record-id "$record_id"
```

`tracker_skill_directory` 是本技能目录的绝对路径。脚本从指定项目根目录（默认当前目录）读取配置。应用直连固定使用租户凭证，命令行模式固定追加 `--as bot --format json`，核对响应身份，保留失败退出码。它只允许 `base`、`drive` 和 `contact`，不接受身份、输出格式、过滤或输出文件参数。业务 JSON 参数仍可传入。

仅命令行模式调用前读取对应命令帮助或 schema。`lark-base` 示例中的用户身份和 NDJSON 输出不适用于此流程。保留 JSON 信封，以 `ok`、`identity` 和退出码判断结果。

机器人缺少权限时，记录缺少的接口权限或资源访问权限。不得切换为用户身份、重新登录或更改全局认证。从任务的人员字段获取并核验人员 ID。不要使用仅支持用户身份的姓名搜索。

命令行模式每次只调用一次 CLI。两种模式都不重试写入，不自动切换。响应无法核验时，先查远端实际结果再决定是否重试。退出码 `10` 按 CLI 的确认流程处理，不自动追加确认参数。

## 返回结果

返回任务编号、原记录链接、已核验状态和本次操作结果。交付时附提交编号、合并请求、附件和两份报告的评论 ID。标明未完成、失败及结果未知的操作。
