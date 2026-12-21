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
| `handoffDirectory` | 项目内的持久交接目录，默认为 `.bottack/handoffs`，文件使用 [固定交接格式](../../bot-mode/references/handoff.md) |

未填写 `issueTracker` 时视为未启用。已选择 `lark-base` 但缺少目标或访问权限时，标记需求管理配置未完成，不改回 `none`。

未启用飞书时，最终阻塞也使用本地交接目录，不会因此发起远端操作。交接脚本校验目录在项目内，拒绝绝对路径及指向项目外部的路径。首次保存交接时才创建目录，不为初始化生成空交接。

## 接入方式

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

先通过[配置管理脚本](../../setup-bot/scripts/config.py)保存已选接入方式。直连时运行以下命令，把凭据文件加入忽略规则，缺少时先建立空白模板。用户在本地填写实际值，不在聊天中索取或显示密钥。

```bash
python3 "$tracker_skill_directory/scripts/credentials.py" --project "$project_root"
```


```dotenv
FEISHU_APP_ID=
FEISHU_APP_SECRET=
```

所有模块共用顶层 `envFile` 指定的文件。相对路径以项目根目录为准，也支持绝对路径和以 `~/` 开头的路径。两个凭据字段用 `${变量名}` 引用文件中的不同变量。路径缺失、为空或为 `null` 时，脚本报错。

选择命令行时省略整个 `app`。凭据缺失或请求失败时停止，不切换接入方式。禁止输出凭据。

直连只需 Python 3 标准库和到 `open.feishu.cn` 的网络。统一运行 `python3 "$tracker_skill_directory/scripts/lark_bot.py" --project "$project_root" 域 操作 参数`。读取返回的 `data`，按服务端分页结果继续取数。仅使用已核验的资源标识。以下为直连支持的操作。

- 普通表格链接取路径中的表格标识及查询中的表和视图标识。知识库链接先用 `base +wiki-get --token` 核验节点类型和目标标识。
- 其余 `base` 操作传 `--base-token`，除 `+table-list` 外再传 `--table-id`。可用 `+table-get`、`+view-list`、`+view-get --view-id`、`+field-list`、`+field-get --field-id`。[项目升级](../../setup-bot/references/upgrade.md)只允许向现有状态列追加选项。其他字段结构变更仅走标准重置流程。
- `+record-list` 可带 `--view-id`。列表用 `--offset` 和 `--limit` 翻页。`+record-search --json` 接受包含 keyword、search_fields、offset、limit 的查询对象。`+record-get --record-id` 读取单条。`+record-upsert --json` 提交字段标识与值的对象，更新必须携带 `--record-id`。`+record-history-list --record-id` 用 `--max-version` 传下一页版本。附件按交付流程操作。
- `drive +list-comments --type bitable --token` 传表格标识，默认未解决，补查用 `--solved-status all`。按记录锚点筛选。读取回复用 `+list-replies` 并传 `--comment-id`，两者用 `--page-token` 翻页。
- 发布用 `drive +add-comment --type bitable --doc` 传表格标识，另传 `--block-id` 指定表、记录、视图。回复用 `drive +add-reply --type bitable --token` 传表格标识和 `--comment-id`。两者都用 `--content` 传数组，如 `[{"type":"mention_user","mention_user":"ou_example"},{"type":"text","text":"\nExample"}]`。遵守评论授权和回读规则。
- `contact +user-get --user-id` 按应用内的 open_id 核验人员。

## 核验与保存

1. 复用已确认的表链接，缺少时询问。以机器人身份核验多维表格、数据表、评论视图和访问能力。通过[配置脚本](../../setup-bot/scripts/config.py)保存真实的 `url`、`baseToken`、`tableId`、`viewId`。更换目标时清空原字段映射、状态及授权，重新核实人员与业务决定权限。
2. 仅切换接入方式时保留目标、表结构、映射和已有授权，只读复核机器人访问能力和人员标识。命令行模式在更新时传 `{"app":null}` 移除直连设置。重复初始化或调整角色不重置已有表。
3. 首次启用或明确要求重置时按下节预览，取得对应授权后再应用。其他情况只读核验字段和状态，缺项时报告未完成。项目授权与平台权限分开核验，禁止试写或试发提及。

向下列命令的标准输入传入只包含本次变更的模块对象，例如 `{"authorization":{"comment":false}}`。完成配置后执行检查。命令中的 `config_script` 为配置脚本绝对路径。

```bash
python3 "$config_script" "$project_root/.bottack/config.json" update --section issueTracker < "$patch_file"
python3 "$config_script" "$project_root/.bottack/config.json" check --section issueTracker
```

## 待合并状态

将 `issueTracker.states.awaiting_merge` 映射到**任务状态**列的**待合并**选项。核对映射后，协调者按[待合并流程](delivery.md#待合并)处理合并请求。

## 标准重置

从项目配置读取已核验的目标表和视图。将 `tracker_skill_directory` 设为本技能目录的绝对路径，`project_root` 设为项目根目录。先预览并核对目标、主字段、删除、修改和新增列。告知用户删除列会丢失数据。备份后按授权执行第二条命令，`digest` 取自已确认的预览。项目配置、字段定义或方案发生变化时脚本会拒绝执行，重新预览并核实范围。

```bash
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root"
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root" --apply "$digest"
```

[任务表模板](../assets/table-ui.json)固定九列。主字段“文本”直接保存标题，逻辑键为 `title`。任务编号自动生成。任务状态和优先级用单选，负责人用单人。需求详情和验收标准分别用文本列。前置任务单向关联本表，由协调者[判断并回写](dependencies.md#判断并回写前置任务)。“交付附件”是唯一的附件列，统一存放校验录屏、高清架构图和其他交付文件。

进展只通过原记录评论发送。不另外创建任务标题、最新进展或后续任务列。

脚本要求接口明确标记唯一主字段，将它设为“文本”，保留符合模板的列，删除其他列并补建缺失列。预览校验不能锁定远端表，重置期间避免其他人修改表结构。部分失败时不自动回滚，核对已执行的变更后重新预览。

核验成功后，脚本通过[配置管理脚本](../../setup-bot/scripts/config.py)写回真实字段 ID 和状态映射。重置不修改授权、范围、停止条件或验收规则。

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

四项操作默认 `false`，来源、范围和停止条件默认 `null`。初始化时可一次确认表结构与授权，分别保存。仅重置表格时保留全部授权。当前请求已明确授权的操作可用于本次任务，并随简报传递。持久授权变更才写入配置。范围无法判定时先报告缺口。

`decisionMakers` 的每项包含 `personId`、`decisions` 和 `source`。`personId` 是已核验人员 ID，`decisions` 是其可决定的事项列表，`source` 是该权限的依据。任务人员字段也可用于定位，但必须核实其对当前事项的权限。业务回复不替代工具确认或账号持有人的授权。

配置中不保存应用密钥、访问令牌或登录凭据。初始化核验链接、表结构和机器人读取能力，不通过试写记录或测试评论证明写入权限。
