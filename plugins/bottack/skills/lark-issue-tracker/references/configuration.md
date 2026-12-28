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
| `handoffDirectory` | 项目内的持久交接目录，默认为 `.bottack/handoffs`，文件使用 [固定交接格式](../../bot-mode/references/handoff.md) |

`fields.attachments` 映射“交付附件”，保存机器人上传的交付文件。`fields.userAttachments` 映射“用户附件”，保存需求方提供的原始资料。两个映射不能使用相同字段 ID。未配置 `userAttachments` 时视为未启用用户附件能力，不要求附加下载权限。启用用户附件但缺少有效映射时报告配置缺项。

`fields.parentRecord` 映射“父记录”，指向任务表内单向、单值关联列，保存字段 ID，不得与其他字段映射共用。该映射可留空；未配置时，已有任务表的查询、领取、恢复、取消、清理、普通记录和评论不受影响，只有显式创建子记录和读取父上下文要求有效父字段。父子关系不作为执行依赖，相关操作见[子记录与父上下文](child-records.md)。

未填写 `issueTracker` 时视为未启用。已选择 `lark-base` 但缺少有效 `app` 引用或顶层 `envFile` 时报告配置错误。缺少目标或访问权限时标记需求管理配置未完成，不改回 `none`。

未启用飞书时，最终阻塞也使用本地交接目录，不会因此发起远端操作。交接脚本校验目录在项目内，拒绝绝对路径及指向项目外部的路径。首次保存交接时才创建目录，不为初始化生成空交接。

## 应用凭据

启用飞书时，必须配置顶层 `envFile` 和 `issueTracker.app`。缺少任一项、缺少变量引用或路径无效时视为配置错误，脚本在调用飞书前停止，不切换到其他身份。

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

先通过[配置管理脚本](../../setup-bot/scripts/config.py)保存 `envFile` 和 `issueTracker.app`。再运行以下命令，把凭据文件加入忽略规则，缺少时先建立空白模板。用户在本地填写实际值，不在聊天中索取或显示密钥。

```bash
python3 "$tracker_skill_directory/scripts/credentials.py" --project "$project_root"
```

```dotenv
FEISHU_APP_ID=
FEISHU_APP_SECRET=
```

`envFile` 由各模块共用，支持项目相对路径、绝对路径和 `~/`。两个凭据字段用 `${变量名}` 引用文件中的不同变量。路径为空或为 `null`、缺凭据或请求失败时停止。禁止输出凭据，包括在诊断结果和日志中。

### 旧项目迁移

旧配置缺少应用凭据时，按上方示例准备补丁，只写 `envFile` 和 `issueTracker.app`，保留原目标、状态和字段映射。`config_script` 为配置脚本绝对路径。

```bash
python3 "$config_script" "$project_root/.bottack/config.json" update < "$patch_file"
python3 "$tracker_skill_directory/scripts/credentials.py" --project "$project_root"
```

本地填好凭据后重跑[项目升级](../../setup-bot/references/upgrade.md)。凭据配置仍无效时，检查和升级都在访问飞书及写配置前停止。不得自动导入全局或旧认证。

## 机器人命令

应用只需 Python 3 标准库和到 `open.feishu.cn` 的网络。统一运行 `python3 "$tracker_skill_directory/scripts/lark_bot.py" --project "$project_root" 域 操作 参数`。读取返回的 `data`，按服务端分页结果继续取数。仅使用已核验的资源标识。以下为支持的操作。

- 普通表格链接取路径中的表格标识及查询中的表和视图标识。知识库链接先用 `base +wiki-get --token` 核验节点类型和目标标识。
- 其余 `base` 操作传 `--base-token`，除 `+table-list` 外再传 `--table-id`。可用 `+table-get`、`+view-list`、`+view-get --view-id`、`+view-get-hierarchy --view-id`、`+field-list`、`+field-list-v1 --page-size --page-token`、`+field-get --field-id`。`+view-get` 保留 v3 视图元数据。`+view-get-hierarchy` 读取 v1 层级字段 ID，`+field-list-v1` 只读核实 v3 缺失的选项 ID。两者沿用机器人身份与响应校验，无通用原始接口。字段结构变更按[项目升级](../../setup-bot/references/upgrade.md)允许的范围或[标准重置](#标准重置)执行。
- `+record-list` 可带 `--filter-json` 和重复的 `--field-id`。`--filter-json` 传 Base v3 过滤 JSON，不接受 `@file`，映射为 `filter` 查询参数。`--field-id` 映射为重复的 `field_id` 查询参数。列表用 `--offset` 和 `--limit` 翻页。`+record-search --json` 接受包含 keyword、search_fields、offset、limit 的查询对象。`+record-get --record-id` 读取单条。`+record-upsert --json` 提交字段标识与值的对象，更新必须携带 `--record-id`。`+record-history-list --record-id` 用 `--max-version` 传下一页版本。交付附件按交付流程操作，用户附件按[用户附件流程](user-attachments.md)读取元数据和下载。
- `drive +list-comments --type bitable --token` 传表格标识，默认未解决，补查用 `--solved-status all`。按记录锚点筛选。读取回复用 `+list-replies` 并传 `--comment-id`，两者用 `--page-token` 翻页。
- 发布用 `drive +add-comment --type bitable --doc` 传表格标识，另传 `--block-id` 指定表、记录、视图。回复用 `drive +add-reply --type bitable --token` 传表格标识和 `--comment-id`。两者都用 `--content` 传数组，如 `[{"type":"mention_user","mention_user":"ou_example"},{"type":"text","text":"\nExample"}]`。按[评论与回复](comments.md#评论与回复)核对负责人和发送结果。
- `contact +user-get --user-id` 按应用内的 open_id 核验人员。

## 检查应用权限

确认任务表链接并准备好凭据后，在解析链接或预览重置前运行[权限检查脚本](../scripts/check_permissions.py)。将 `tracker_skill_directory` 设为本技能目录的绝对路径，`project_root` 设为项目根目录。

```bash
python3 "$tracker_skill_directory/scripts/check_permissions.py" --project "$project_root"
```

- 新链接含 `/wiki/` 时加 `--wiki`，普通表格链接加 `--base`。省略这两个参数时，脚本按配置中的链接判断。
- 本次要初始化或重置表结构时加 `--reset`，检查创建、更新和删除字段的权限。可与链接参数同时使用。

脚本按配置读取应用详情，只核对应用身份的权限。按输出的 `status` 处理结果。

| 结果 | 操作 |
|---|---|
| `ok` | 继续[核验与保存](#核验与保存)。应用权限无法证明机器人有权读写目标表。 |
| `missing` | 逐项列出 `missing_scopes` 中的权限标识和用途。提醒用户按下方步骤开通。 |
| `unverified` | 单独列出 `unverified_scopes` 中无法确认身份的权限。若同时有 `missing_scopes`，仍要列出缺项。查询失败时按 `error` 检查配置、凭据或网络，不推断缺权。 |
| `skipped` | 项目未启用飞书，跳过后续检查。 |

报告缺项时，按操作说明影响。只展示脚本列出的完整权限标识。

| 权限 | 用途 |
|---|---|
| `base:table:read`、`base:view:read`、`base:field:read` | 读取数据表、视图和字段 |
| `base:record:read`、`base:record:create`、`base:record:update` | 读取需求及用户附件元数据，创建和更新需求 |
| `base:history:read` | 核对人工操作 |
| `docs:document.comment:read`、`docs:document.comment:create` | 读取和发布评论与回复 |
| `docs:document.media:upload` | 上传交付附件 |
| `docs:document.media:download` | 下载用户附件内容。仅配置 `fields.userAttachments` 时要求。可用 `drive:drive:readonly` 或 `drive:drive` 替代 |
| `contact:user.base:readonly` | 核验负责人 |
| `wiki:node:read` | 解析知识库链接 |
| `base:field:create`、`base:field:update`、`base:field:delete` | 重置时创建、更新和删除字段 |

检查未通过时，保留配置并暂停飞书接入。告知用户如何补齐权限。

1. 在[飞书开放平台](https://open.feishu.cn/app)选择当前接入的应用。
2. 打开**权限管理**，在**应用身份权限**中搜索并开通列出的缺项。对无法确认的权限，先核实应用身份的授权状态。
3. 按平台提示发布版本并等待审批生效。使用原参数重新运行检查。

## 核验与保存

1. 复用已确认的表链接，缺少时询问。以机器人身份核验多维表格、数据表、评论视图和访问能力。通过[配置脚本](../../setup-bot/scripts/config.py)保存真实的 `url`、`baseToken`、`tableId`、`viewId`。更换目标时清空原字段映射和状态映射，重新核实人员与业务决定权限。
2. 重复初始化或调整角色时保留目标、表结构和映射，只读复核机器人访问能力和人员标识。修改凭据引用或 `envFile` 时同样保留原目标、表结构和映射。
3. 首次启用且用户选择初始化表结构，或明确要求重置时按[标准重置](#标准重置)预览，用户确认预览方案后再应用。其他情况只读核验字段和状态，缺项时报告未完成。目标读取失败时，核对链接、机器人协作权限和表内访问范围。将资源访问问题与应用权限缺项分开报告。禁止试写记录、上传测试附件或试发评论和提及。

向下列命令的标准输入传入只包含本次变更的模块对象，例如 `{"states":{"awaiting_merge":"待合并"}}`。完成配置后执行检查。命令中的 `config_script` 为配置脚本绝对路径。

```bash
python3 "$config_script" "$project_root/.bottack/config.json" update --section issueTracker < "$patch_file"
python3 "$config_script" "$project_root/.bottack/config.json" check --section issueTracker
```

## 待合并状态

将 `issueTracker.states.awaiting_merge` 映射到**任务状态**列的**待合并**选项。核对映射后，协调者按[待合并流程](delivery.md#待合并)处理合并请求。

## 标准重置

从项目配置读取已核验的目标表和视图。将 `tracker_skill_directory` 设为本技能目录的绝对路径，`project_root` 设为项目根目录。先预览并核对目标表和视图 ID、主字段、层级与受保护字段、删除、修改、新增列及摘要。重置会读取视图和层级配置。缺少 `base:view:read` 等必要权限或读取失败时，重置停止，不执行可能删除字段的操作。告知用户删除列会丢失数据。用户确认预览方案并备份完成后，执行第二条命令。`digest` 取自已确认的预览。项目配置、视图层级、字段定义或方案发生变化时，脚本拒绝执行。重新预览并核实范围。

```bash
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root"
python3 "$tracker_skill_directory/scripts/reset_table.py" --project "$project_root" --apply "$digest"
```

[任务表模板](../assets/table-ui.json)固定十二列。主字段“文本”直接保存标题，逻辑键为 `title`。任务编号自动生成。任务状态、任务类型和优先级用单选。负责人用单人。需求详情和验收标准分别用文本列。前置任务单向关联本表，由协调者[判断并回写](dependencies.md#判断并回写前置任务)。“父记录”单向、单值关联本表，用于显式创建子记录，不作为执行依赖。“交付附件”保存校验录屏、高清架构图和其他交付文件。“用户附件”保存需求方提供的原始资料，由[用户附件流程](user-attachments.md)按需读取。两个附件列必须使用不同的字段 ID。

将“任务类型”列的字段 ID 保存到 `issueTracker.fields.taskType`。新表该列提供“缺陷”“需求”“任务”三个选项。已有表只含其中部分选项时，升级在同一字段末尾追加缺少的“任务”等选项。升级保留原字段标识、原选项顺序、颜色和记录，不回填历史类型。重置复用并保留该列，追加缺少选项，不删除带数据的旧任务类型列。追加后回读逐项核对原选项顺序、标识、颜色等元数据及完整选项集合。不符时停止保存。已有表缺少该列时，按[项目升级](../../setup-bot/references/upgrade.md)补建。

重置优先复用已核实的父记录列：明确配置且有效的列，或未配置时唯一的现有“父记录”列（含原生层级字段），并能无歧义复用重命名过的原层级关联；配置的 `parentRecord` 可以指向受保护的层级字段，其他映射仍不能指向该字段。未配置明确映射且现有层级元数据不能确认归属时，若还有未映射、不是前置任务且符合父字段基本条件或归属元数据冲突的同表关联列，即使同时存在标准“父记录”列，也在写入前停止，先核实后显式配置字段 ID。显式配置且无已查明矛盾时保留独立关联；存在两个不同的父字段候选、单值或同表条件不符、字段归属冲突或映射冲突时，在写入前停止，不重命名或覆盖已有关系。已有唯一可证实层级字段照常复用，只有缺少父字段列时才补建标准“父记录”列。

所选视图的原生层级字段始终受保护。仅当存在 `fields.dependencies` 映射或名为“前置任务”的同表关联候选时，预览才分页遍历其他表格视图。遍历只检查 grid，并对相关视图读取 `+view-get-hierarchy` 收集层级字段 ID。没有这类候选时不遍历其他表格视图，只保护现有同表关联列。任何视图的层级字段都不可被删除，也不可被自动采纳或重新映射为前置任务。已有映射或同名候选引用这些层级字段时安全停止。现有真实“前置任务”列不涉及层级冲突时继续复用，缺失时正常补建。其他现有同表关联列保留且不被自动采纳，包括绑定在其他视图或自定义列名的关系。保留这些列可避免其他视图丢数据。受保护字段占用其他模板列名或映射冲突时，在写入前停止并报告。存在多个同名附件列，或“用户附件”列的字段类型不是附件时，同样停止重置并报告冲突。

进展只通过原记录评论发送。不另外创建任务标题、最新进展或后续任务列。

脚本要求接口明确标记唯一主字段，将它设为“文本”。脚本保留符合模板的列，保护旧任务类型列、层级字段和同表关联列及其数据，并按上述规则复用或补建“父记录”列。其余列会被删除，缺失列会被补建。预览校验不能锁定远端表。重置期间避免其他人修改表结构。任务类型、视图层级、父字段、受保护字段或同表关联列在预览后发生变化时摘要不匹配，重新预览。部分失败时不自动回滚。核对已执行的变更后重新预览，不重复已成功的写入。

核验成功后，脚本通过[配置管理脚本](../../setup-bot/scripts/config.py)写回真实字段 ID 和状态映射。

配置中不保存应用密钥、访问令牌或登录凭据。
