---
name: lark-issue-tracker
disable-model-invocation: true
description: 使用飞书多维表格管理需求和问题，维护记录、状态与依赖，读取用户附件，通过记录评论处理阻塞，并在后续运行中恢复任务。用于创建、更新、查询或执行项目配置范围内的飞书需求。
---

# 管理飞书需求

从项目 `.bottack/config.json` 的 `issueTracker` 读取目标表。未启用时由 `setup-bot` 配置。缺少目标、字段或权限时报告缺项，继续不受影响的工作。

单独调用时只处理用户指定的操作。只读查询不写入、不领单、不发通知。执行前核对未完成交接，不创建调度器或监听器。

[工程编排](../bot-mode/SKILL.md)中，协调者核对机器人权限和远端结果，通过原记录的[评论与回复](references/comments.md#评论与回复)反馈。已有讨论时回复原评论。需要用户介入时按[反馈规则](../autonomous-execution/SKILL.md#需要用户介入时)处理。用户资料和交付成果分别映射到“用户附件”和“交付附件”。

## 按操作读取

| 操作 | 说明 |
|---|---|
| 初始化、切换接入、重置表格 | [需求管理配置](references/configuration.md)，由 `setup-bot` 组织 |
| 查询、创建或更新需求 | [维护记录](references/records.md) |
| 列出用户附件元数据或按需下载 | [用户附件](references/user-attachments.md) |
| 分解或执行需求 | [前置任务](references/dependencies.md)、[状态接续](references/states.md#按状态接续) |
| 新领单或巡检 | [新领单](references/claiming.md)、[巡检查询](references/states.md#巡检查询) |
| 创建子记录或读取父上下文 | [子记录与父上下文](references/child-records.md) |
| 发布进展、回复或提及 | [评论与回复](references/comments.md#评论与回复) |
| 评审、验收、巡检待合并记录或完成交付 | [交付流程](references/delivery.md)、[交付报告](references/reports.md) |
| 执行或巡检时确认任务已取消 | [清理已取消的任务](../cleanup/references/cancellation.md) |
| 发生阻塞或恢复执行 | [飞书阻塞同步](references/blockers.md) |

## 使用机器人身份

按[应用凭据](references/configuration.md#应用凭据)读取 `issueTracker.app` 和顶层 `envFile`。引用或路径无效时在调用飞书前停止。机器人缺权时报告接口或资源权限缺项，不切换身份、不重新登录、不改全局认证。

用 [lark_bot.py](scripts/lark_bot.py) 读取、更新记录及操作评论。人员 ID 取自任务人员字段，经脚本核验，不用仅支持用户身份的姓名搜索。用户附件按[附件流程](references/user-attachments.md)用 `user_attachments.py` 以同一身份读取和下载。

```bash
python3 "$tracker_skill_directory/scripts/lark_bot.py" --project "$project_root" base +record-get \
	--base-token "$base_token" --table-id "$table_id" --record-id "$record_id"
```

`tracker_skill_directory` 是本技能绝对路径，`--project` 默认当前目录。脚本支持 `base`、`drive`、`contact`，接受业务 JSON，不接受身份、输出格式、输出过滤或输出文件参数。其他参数按需查[机器人命令](references/configuration.md#机器人命令)。

核对返回身份和退出码。脚本不自动重试写入，结果未知时先查远端再决定。缺写入确认参数时停止，不自动补加。

## 返回结果

返回任务编号、原记录链接、已核验状态和本次操作结果。交付时附提交编号、合并请求、附件和两份报告的评论 ID。获取用户附件时附缓存路径、文件状态和缺口。标明未完成、失败及结果未知的操作。
