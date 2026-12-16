# 需求管理配置

项目配置为 `.bottack/config.json` 中的 `issueTracker`。默认结构见插件根目录 [config.json](../../../config.json)。角色分工和需求管理使用同一份项目配置。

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

## 接入方式

首次启用飞书时询问接入方式，默认选中应用直连。用户确认直连后，在 `issueTracker` 中写入以下配置。仅当用户明确指定本地命令行时省略整个 `app`。两个凭据字段分别引用不同的变量。空对象、空值、变量缺失、认证或请求失败均停止，不切换方式。禁止输出环境变量值。

```json
{
  "app": {
    "envFile": ".bottack/.env",
    "appIdEnv": "${FEISHU_APP_ID}",
    "appSecretEnv": "${FEISHU_APP_SECRET}"
  }
}
```

在项目的 `.bottack/.env` 中填写实际值，勿提交此文件。

```dotenv
FEISHU_APP_ID=
FEISHU_APP_SECRET=
```

变量引用必须完整写成 `${变量名}`。旧配置中的裸变量名需要改为此格式。省略 `envFile` 时默认读取 `.bottack/.env`，相对路径从项目根目录解析，也支持绝对路径和 `~/`。文件模式只读取指定文件，不执行命令、不展开变量、不回退到全局环境。要沿用进程环境变量，请显式设置 `"envFile": null`。

直连只需 Python 3 标准库和到 `open.feishu.cn` 的网络。统一运行 `python3 "$tracker_skill_directory/scripts/lark_bot.py" --project "$project_root" 域 操作 参数`。读取返回的 `data`，按服务端分页结果继续取数。仅使用已核验的资源标识。以下为直连支持的操作。

- 普通表格链接取路径中的表格标识及查询中的表和视图标识。知识库链接先用 `base +wiki-get --token` 核验节点类型和目标标识。
- 其余 `base` 操作传 `--base-token`，除 `+table-list` 外再传 `--table-id`。可用 `+table-get`、`+view-list`、`+view-get --view-id`、`+field-list`、`+field-get --field-id`。字段创建、更新、删除仅走重置脚本。
- `+record-list` 可带 `--view-id`。列表用 `--offset` 和 `--limit` 翻页。`+record-search --json` 接受包含 keyword、search_fields、offset、limit 的查询对象。`+record-get --record-id` 读取单条。`+record-upsert --json` 提交字段标识与值的对象，更新必须携带 `--record-id`。`+record-history-list --record-id` 用 `--max-version` 传下一页版本。附件按交付流程操作。
- `drive +list-comments --type bitable --token` 传表格标识，默认未解决，补查用 `--solved-status all`。按记录锚点筛选。读取回复用 `+list-replies` 并传 `--comment-id`，两者用 `--page-token` 翻页。
- 发布用 `drive +add-comment --type bitable --doc` 传表格标识，另传 `--block-id` 指定表、记录、视图。回复用 `drive +add-reply --type bitable --token` 传表格标识和 `--comment-id`。两者都用 `--content` 传数组，如 `[{"type":"mention_user","mention_user":"ou_example"},{"type":"text","text":"\nExample"}]`。遵守评论授权和回读规则。
- `contact +user-get --user-id` 按应用内的 open_id 核验人员。

## 附件列改名

已有项目只改名时，先用第一条命令预览，确认授权和目标后执行第二条。保留字段 ID、已有文件、其他列和授权。脚本回读成功后把 `fields.recordings` 替换为 `fields.attachments`。新旧列同时存在时停止，避免误删文件。

```bash
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root" --attachments-only
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root" --attachments-only --apply
```

## 标准重置

从项目配置读取已核验的目标表和视图。将 `tracker_skill_directory` 设为本技能目录的绝对路径，`project_root` 设为项目根目录。第一条命令预览，第二条应用同一个重置方案。

```bash
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root"
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root" --apply
```

[任务表模板](../assets/table-ui.json)固定九列。主字段“文本”直接保存标题，逻辑键为 `title`。任务编号自动生成。任务状态和优先级用单选，负责人用单人。需求详情和验收标准分别用文本列。前置任务单向关联本表，由协调者[判断并回写](../SKILL.md#判断并回写前置任务)。“交付附件”是唯一的附件列，统一存放校验录屏、高清架构图和其他交付文件。

进展只通过原记录评论发送。不另外创建任务标题、最新进展或后续任务列。

强制重置要求接口明确标记唯一主字段，缺失或冲突时停止。脚本忽略旧映射，将主字段设为“文本”，原地改名旧录屏附件列，保留符合模板的列。删除其他列后补建缺失列。删除列会丢失其中的数据。脚本不迁移旧标题，也不回滚远端变更。执行前核对预览并备份，部分失败时重新预览。

重置并核验成功后写回真实字段 ID 和状态，同时开启下列四项项目授权。保留已有范围、停止条件和验收规则，缺省范围为目标表，默认要求评审和验收通过。平台侧机器人权限仍需由飞书授予。重置本身不触发任务执行或发送消息。

## 授权与业务决定

`authorization` 各项要求如下：

| 字段 | 要求 |
|---|---|
| `source` | 用户请求或项目指令中授予权限的位置或原意 |
| `scope` | 可落实到记录或筛选条件的任务范围 |
| `stopConditions` | 自动执行停止的条件和限制 |
| `execute` | 是否允许执行任务 |
| `updateRecords` | 是否允许创建记录、更新状态、需求详情、验收标准和前置任务，以及追加交付附件 |
| `comment` | 是否允许发送进展评论或回复记录评论 |
| `mention` | 是否允许在记录评论中提及责任人 |

四项操作默认 `false`，来源、范围和停止条件默认 `null`。应用标准重置时按上述授权写入，不根据表格访问权推断授权。当前请求已明确授权的操作可用于本次任务，并随简报传递。持久授权变更才写入配置。范围无法判定时先报告缺口。

`decisionMakers` 的每项包含 `personId`、`decisions` 和 `source`。`personId` 是已核验人员 ID，`decisions` 是其可决定的事项列表，`source` 是该权限的依据。任务人员字段也可用于定位，但必须核实其对当前事项的权限。业务回复不替代工具确认或账号持有人的授权。

配置中不保存应用密钥、访问令牌或登录凭据。初始化核验链接、表结构和机器人读取能力，不通过试写记录或测试评论证明写入权限。
