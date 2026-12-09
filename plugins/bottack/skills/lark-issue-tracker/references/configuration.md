# 需求管理配置

项目配置为 `.bottack/models.json` 中的 `issueTracker`。默认结构见插件根目录 [models.json](../../../models.json)。角色分工和需求管理使用同一份项目配置。

## 启用与定位

| 字段 | 含义 |
|---|---|
| `provider` | `none` 表示不启用，`lark-base` 表示使用飞书多维表格 |
| `url` | 已确认的任务表链接 |
| `baseToken` | 接口解析出的 Base 资源标识，不是认证令牌 |
| `tableId` | 数据表 ID |
| `viewId` | 评论通知使用的视图 ID，需要评论或提及时核验 |
| `identity` | 固定为 `bot` |
| `fields` | 逻辑字段到实际字段 ID 的映射，未使用的字段为 `null` |
| `states` | 逻辑状态到表中已有状态选项的映射，未使用的阶段为 `null` |
| `authorization` | 当前请求或项目指令授予的操作及范围 |
| `decisionMakers` | 可处理业务决定的人员 ID、决定范围和权限来源 |
| `acceptanceRule` | 完成验收的规则或项目文档位置 |
| `handoffDirectory` | 项目内的持久交接目录，默认为 `.bottack/handoffs`，文件使用 [固定交接格式](handoff.md) |

未填写 `issueTracker` 时视为未启用。已选择 `lark-base` 但缺少目标或访问权限时，标记需求管理配置未完成，不改回 `none`。

未启用飞书时，最终阻塞也使用本地交接目录，不会因此发起远端操作。交接脚本校验目录在项目内，拒绝绝对路径及指向项目外部的路径。首次保存交接时才创建目录，不为初始化生成空交接。

## 字段与状态

`fields` 使用固定键 `number`、`title`、`status`、`assignee`、`priority`、`progress`、`details`、`dependencies`。启用时核验 `title`、`status` 和 `details` 的实际字段 ID。其他字段按现有表结构映射，不为补齐模板创建字段。

`states` 使用固定键 `pending`、`ready`、`in_progress`、`blocked`、`in_review`、`awaiting_acceptance`、`done` 和 `cancelled`。值必须是状态字段现有的选项。不同逻辑状态可以映射到同一选项，读取时结合交接记录和详情判断阶段。

执行流程会进入的状态均须有映射。交付至少选择 `in_review` 或 `awaiting_acceptance` 之一。未配置某个可选阶段时，说明替代阶段，不新增选项或猜测状态。

## 授权与业务决定

`authorization` 各项要求如下：

| 字段 | 要求 |
|---|---|
| `source` | 用户请求或项目指令中授予权限的位置或原意 |
| `scope` | 可落实到记录或筛选条件的任务范围 |
| `stopConditions` | 自动执行停止的条件和限制 |
| `execute` | 是否允许执行任务 |
| `updateRecords` | 是否允许创建记录及更新状态、详情和进展 |
| `comment` | 是否允许发布或回复记录评论 |
| `mention` | 是否允许在记录评论中提及责任人 |

四项操作默认 `false`，来源、范围和停止条件默认 `null`。初始化只记录已有授权，不根据表格访问权推断授权。当前请求已明确授权的操作可用于本次任务，并随简报传递。持久授权变更才写入配置。范围无法判定时先报告缺口。

`decisionMakers` 的每项包含 `personId`、`decisions` 和 `source`。`personId` 是已核验人员 ID，`decisions` 是其可决定的事项列表，`source` 是该权限的依据。任务人员字段也可用于定位，但必须核实其对当前事项的权限。业务回复不替代工具确认或账号持有人的授权。

配置中不保存应用密钥、访问令牌或登录凭据。初始化核验链接、表结构和机器人读取能力，不通过试写记录或测试评论证明写入权限。
