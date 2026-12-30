---
name: cleanup
disable-model-invocation: true
description: 预览、巡检和清理已完成或已取消任务的本地产物。飞书任务取消时，经归属核验后删除远端任务分支，存在合并请求且平台工具可用时关闭。
---

# 清理任务产物

由协调者执行。将 `project` 设为项目根目录的绝对路径。临时工作树共用该路径。将 `script` 设为本技能的 [resources.py](scripts/resources.py) 绝对路径。

## 确定清理范围

- 任务完成并写完收尾日志后，立即清理其所有版本的本地产物，无需另行归档。
- 回读确认飞书任务已取消时，先按[取消流程](references/cancellation.md)核对合并请求和远端分支，保留重试证据。
- [巡检](../lark-issue-tracker/references/states.md#巡检查询)在领单前补清已取消和已完成任务，即使没有候选或名额。
- 指定任务时限于该任务，否则检查当前项目的已完成任务及飞书已取消任务。仅清理本地时保持远端不变。只读、预览或禁止删除时只列候选、可清理项及保留原因。

## 核对任务与文件

先列出本地候选项。脚本不查询飞书，也不判断任务是否完成。

```bash
python3 "$script" --project "$project" list
```

1. 按原始 `task` 分组和传参。常见飞书标识为 `baseToken/tableId/recordId`，事后关联仍沿用[最初的任务标识](../bot-mode/references/handoff.md#文件与标识)。
2. 使用清单中经校验的 `record` 坐标。核对同组交接、运行记录和当前任务表一致，再按记录 ID 去重回读[原记录](../lark-issue-tracker/references/states.md#按状态接续)，不扫描历史。坐标冲突时保留并报告。无 `record` 或只有 `recordHint` 时先报告，由人工核实实际表及原记录。确认唯一对应且回读为 `done` 后，用原 `task` 单独清理。禁止按标题、编号或前缀推断归属。
3. 状态为 `done` 或满足[取消清理条件](references/cancellation.md#本地清理和重试)的 `cancelled` 才清理。非飞书任务须有明确完成结论。状态不明及待验收、待合并等未完成任务保留。
4. 按下表核对归属、活跃进程和其他任务引用。确认写入结束且版本可查才[封存](#分配与封存运行目录)。未登记或归属不明的文件只报告路径。

下表的路径均相对项目的 `.bottack/`。文件名使用 `taskKey`，传给脚本的 `task` 始终使用原始值。

| 路径 | 清理范围 |
|---|---|
| `audit/<taskKey>.tsv` | 该任务的决策日志 |
| `deliveries/<taskKey>/` | 该任务的交付副本和检查快照 |
| `handoffs/<blockerKey>.json` | 文件名与内容校验通过且 `task.id` 匹配的交接记录 |
| `resources/<run>/` | `record.json` 中的 `task` 匹配的整个已封存目录，包括缓存、证据和记录文件 |

保留项目配置、凭据、备份、`skills/`、自定义交接目录和飞书远端附件。禁止删除整个 `.bottack/` 或按目录批量清空任务文件。

## 预览并执行

令 `task` 为已核实的原始值，`state` 为实际的 `done` 或 `cancelled`。用相对项目根目录的路径逐项传 `--keep`，保护共享文件、在用文件和唯一交付件。脚本保留该路径所属整项。例如其他任务仍需交付目录时，将 `list` 返回的 `taskKey` 赋给 `task_key`，使用 `keep=(--keep ".bottack/deliveries/$task_key")`。无保留项时用空数组。

```bash
keep=()
python3 "$script" --project "$project" clean "$task" --state "$state" "${keep[@]}"
```

核对 `preview`、`skipped`，复查状态、归属和占用。无法确认时保留。通过后沿用同一组保留项。

```bash
python3 "$script" --project "$project" clean "$task" --state "$state" "${keep[@]}" --apply
```

按 `removed` 报告删除路径、保留项及失败原因。继续其他任务，下轮复核后再重试。禁止拆锁、回退任务状态或重建日志记录清理结果。

## 清理用户附件缓存

用户附件下载到运行目录的 `cache/user-attachments/`。使用结束后等待最后一个读写会话退出，由协调者清理该任务该运行的缓存。

```bash
python3 "$script" --project "$project" clean-user-attachments --task "$task" --run "$run"
python3 "$script" --project "$project" clean-user-attachments --task "$task" --run "$run" --apply
```

核对预览后再执行 `--apply`。只清理已登记且确认闲置的附件缓存。遇清理锁或运行标记时跳过。保留证据、运行记录、其他运行及飞书附件。本地删除不会清除模型上下文、会话记录或日志中的附件内容。

巡检用下列命令只读检查已登记的缓存、任务、版本和忙碌状态，只补清确认闲置的残留。

```bash
python3 "$script" --project "$project" list-user-attachments
```

命令不可用或归属不明时保留并报告。任务完成或取消时按[预览并执行](#预览并执行)将缓存随所属运行目录一起清理。

## 分配与封存运行目录

构建或验证前，为每次运行分配独立目录。

```bash
python3 "$script" --project "$project" init "$task"
```

1. 将返回的 `run` 和 `directory` 写入简报。将 `taskKey` 保存为 `task_key`。若在分配运行目录前就要记录日志，使用 Python 的 `urllib.parse.quote(task, safe='')` 生成相同的 `taskKey`。
2. 将可再生缓存放入 `directory/cache`。将录屏、截图和脱敏日志放入 `directory/evidence`。唯一交付件、共享依赖和凭据应放在清理范围外。
3. 确认写入进程已退出。将 `version` 设为实际运行版本。执行以下命令封存目录。后续运行使用新目录。

```bash
python3 "$script" --project "$project" seal "$run" "$task" "$version"
```
