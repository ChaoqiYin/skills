# 子记录与父上下文

本文只说明显式子记录创建和按需读取父上下文的独立操作，不属于新领单或巡检流程。

## 父记录字段

父子关系保存在任务表的父记录字段中，字段 ID 写入 `issueTracker.fields.parentRecord`，供创建子记录和读取父上下文使用。

```json
{
  "issueTracker": {
    "fields": {
      "parentRecord": "fldParent"
    }
  }
}
```

`parentRecord` 只保存字段 ID。脚本按该 ID 在当前任务表读取字段元数据，字段名称不限，不猜测固定的“父记录”列名。父记录字段必须是非主字段、指向当前任务表的单向单父关联列；`bidirectional` 或 `multiple` 为 `true` 时拒绝，缺失或为 `false` 时接受。其他字段映射包括 `dependencies` 与该字段共用 ID 时视为冲突。缺少有效映射或字段元数据不匹配时明确失败，不退回普通记录写入。未配置该映射不影响查询、领取、恢复、取消、清理、普通记录和评论。

## 创建子记录

创建子记录必须使用 `scripts/child_record.py`。

```bash
python3 "$tracker_skill_directory/scripts/child_record.py" --project "$project_root" \
	create --parent-record-id "$parent_record_id" \
	--json '{"fldTitle":"子记录标题"}'
```

脚本采用既有机器人身份路径，使用 `issueTracker.app` 和顶层 `envFile` 中的租户凭据。写入前，脚本核对父记录字段元数据，并确认父记录存在于当前任务表；父记录不在目标表、响应为占位记录或属于其他表时拒绝。`--json` 不得包含父记录字段的字段 ID 或实际字段名，否则在写入前按参数错误停止；父记录只能通过 `--parent-record-id` 指定。写入时父记录单元格只提交一个父记录 ID，即 `[{"id":"$parent_record_id"}]`。

脚本通过 `base +record-upsert` 创建记录后立即回读，确认返回矩阵包含父记录列、列类型为 `link`，且父记录单元格恰好为所请求的一个父记录 ID。回读失败、缺少该列、列类型不符或值不匹配时停止，不自动重试，也不重复写入；已取得新记录 ID 时在错误信息中保留该 ID，并提示检查任务表后再重试。成功输出包含 `recordId`、`parentRecordId`、`fieldId` 和 `verified: true`。脚本不级联创建或修改父记录，不改变父记录状态或任务类型。父记录和子记录各自按自身类型与状态流转，父子关系不作为执行依赖。

## 读取父上下文

领取后的工作需要了解来源时，使用只读接口读取父上下文：

```bash
python3 "$tracker_skill_directory/scripts/hierarchy.py" --project "$project_root" \
	read-parent --record-id "$record_id"
```

脚本先核对父记录字段映射和字段元数据，再读取目标任务记录。返回矩阵必须包含父记录列，且列类型为 `link`。父记录单元格为空时返回 `parentRecordId: null` 和 `parentFields: null`；缺少该列、包含多个父记录 ID 或非法单元格时停止并报告。存在父记录时核对父记录可读，成功输出包含 `recordId`、`fieldId`、`parentRecordId` 和 `parentFields`。缺少映射、字段元数据不匹配、记录或父记录无法核验时明确失败。该操作不修改记录、父记录或状态。
