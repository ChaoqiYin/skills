---
name: cleanup
disable-model-invocation: true
description: 清理已完成或已取消任务的本地产物。飞书任务取消后，核实归属后关闭合并请求、删除远端任务分支。支持预览和巡检。
---

# 清理任务产物

由协调者执行。将 `project` 设为项目根目录的绝对路径。临时工作树共用该路径。将 `script` 设为本技能的 [resources.py](scripts/resources.py) 绝对路径。

## 确定清理范围

- 任务完成时，写完收尾日志，立即清理该任务所有版本的本地产物。无需等待或另行归档。
- 执行或巡检时，若飞书任务已取消，先[核对合并请求和远端分支](references/cancellation.md)。保留重试所需的证据，再检查本地产物。
- 每次巡检都在领取任务前清理已完成或已取消任务的残留文件。即使没有待领取任务或空余名额，也要检查。
- 用户指定任务时，只清理指定任务。否则检查当前项目已完成的任务和飞书中已取消的任务。用户只要求清理本地文件时，不修改远端仓库。
- 用户要求只读、预览或禁止删除时，只列出候选项、可清理项和保留原因。

## 核对任务与文件

先列出本地候选项。脚本不查询飞书，也不判断任务是否完成。

```bash
python3 "$script" --project "$project" list
```

1. 按返回的 `task` 分组。使用[交接记录的任务标识](../bot-mode/references/handoff.md#文件与标识)。飞书任务通常使用 `baseToken/tableId/recordId`。任务后来才关联飞书时，沿用最初的 `task.id`。
2. 重新读取[飞书原记录](../lark-issue-tracker/references/states.md#按状态接续)。只清理状态为 `done` 的任务，以及满足[本地清理条件](references/cancellation.md#本地清理和重试)的 `cancelled` 任务。保留待验收、待合并及其他未完成任务的产物。非飞书任务须有明确的完成结论。状态不明时跳过。
3. 对照下表核实每项归属。若历史运行的 `record.json` 只记录了数据表和记录标识，先核对实际任务表及原记录。确认唯一对应后，使用原始 `task` 单独清理。禁止按标题、编号或前缀推断归属。
4. 检查活跃进程和其他任务的引用。确认写入结束且版本可查后，才可[封存运行目录](#分配与封存运行目录)。未登记或归属不明的文件只报告路径。

下表的路径均相对项目的 `.bottack/`。文件名使用 `taskKey`，传给脚本的 `task` 始终使用原始值。

| 路径 | 清理范围 |
|---|---|
| `audit/<taskKey>.tsv` | 该任务的决策日志 |
| `deliveries/<taskKey>/` | 该任务的交付副本和检查快照 |
| `handoffs/<blockerKey>.json` | 文件名与内容校验通过且 `task.id` 匹配的交接记录 |
| `resources/<run>/` | `record.json` 中的 `task` 匹配的整个已封存目录，包括缓存、证据和记录文件 |

保留项目配置、凭据、备份、`skills/`、自定义交接目录和飞书远端附件。禁止删除整个 `.bottack/` 或按目录批量清空任务文件。

## 预览并执行

将 `task` 设为已核实的任务标识。按实际状态将 `state` 设为 `done` 或 `cancelled`。用 `--keep` 保护共享文件、在用文件和唯一交付件。每个路径传一次 `--keep`，路径相对项目根目录。脚本会保留该路径所属的整项。

没有保留项时使用空数组。若交付目录仍供其他任务使用，将 `list` 返回的 `taskKey` 赋给 `task_key`。将数组改为 `keep=(--keep ".bottack/deliveries/$task_key")`。

```bash
keep=()
python3 "$script" --project "$project" clean "$task" --state "$state" "${keep[@]}"
```

核对 `preview` 和 `skipped`。删除前再次确认任务状态、归属及占用情况。无法确认时保留文件。检查通过后沿用预览时的保留项。

```bash
python3 "$script" --project "$project" clean "$task" --state "$state" "${keep[@]}" --apply
```

按 `removed` 报告已删除的路径。列出保留项和失败原因。某项失败时继续处理其他任务。下次巡检重新核对后重试。不要强拆锁、回退任务状态或为记录清理结果重建任务日志。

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
