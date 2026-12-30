# 飞书任务状态

## 按状态接续

每次执行先核对未完成交接，再按配置映射检查本次任务范围内的记录。只读查询不触发流转。每次调用只接续当前阶段，不重复领单。

| 当前状态 | 本次操作 |
|---|---|
| `pending` | [判断并回写前置任务](dependencies.md#判断并回写前置任务)，满足条件后按[领单脚本](claiming.md#判定脚本与必走步骤)晋级为 `ready`。 |
| `ready` | [复查并回写依赖](dependencies.md#判断并回写前置任务)，按需[读取用户附件](user-attachments.md#读取与获取)。有代码交付时先核对[仓库和平台权限](../../bot-mode/references/repository.md)，再按[领单脚本](claiming.md#判定脚本与必走步骤)领取。 |
| `in_progress` | 核对原会话、工作目录和版本，并[复查附件元数据](user-attachments.md#撤换与恢复)。仅原会话或已确认接管的会话可继续，不重复领单。 |
| `in_review` | 立即[自动评审并验证](delivery.md#自动评审与功能验证)。接续任务时从当前版本未完成的步骤继续。 |
| `awaiting_acceptance` | 核对验收反馈、决定权限及对应版本。附件变化影响验收时按[用户附件流程](user-attachments.md#撤换与恢复)重读远端并复核。有待合并代码分支时等待人工改为待合并，无代码合并需求的任务验收通过后执行完成步骤。 |
| `awaiting_merge` | 按[待合并流程](delivery.md#待合并)核验授权、比对报告并合并。 |
| `blocked` | 按[阻塞恢复规则](blockers.md)核对交接及恢复条件，恢复前重读远端用户附件。 |
| `done` | 跳过实施和交付。按本地清理清单对应记录 ID 回读确认后立即[清理该任务的本地产物](../../cleanup/SKILL.md)。巡检时补清残留。[巡检查询](#巡检查询)不扫描历史记录。 |
| `cancelled` | 停止执行和交付，不恢复任务。执行或巡检时，重新读取原记录并确认取消后，[清理已取消任务](../../cleanup/references/cancellation.md)。巡检查询见[巡检查询](#巡检查询)。 |

仅在待验收阶段等待人工验收。状态检查或更新失败时暂停相关操作。涉及用户附件时按[附件流程](user-attachments.md)核对来源、元数据和版本。

## 巡检查询

用 `claim.py scan` 按阶段查询。脚本按状态选项名称在服务端筛选，只取所需列，分页按记录 ID 去重。映射、筛选、分页或响应无法核实时停止本阶段，不回退到全表查询。指定单条记录时按记录 ID 核对。

| 巡检阶段 | 命令 | 范围与接续 |
|---|---|---|
| 新领单 | 默认 `scan` 或 `--phase new` | 只取状态与类型，返回 `pending`、`ready` 的“任务”候选，按[新领单](claiming.md)接续。 |
| 已取消 | `--phase cancelled` | 覆盖全部 `cancelled`，包括无本地产物的记录。按[取消清理](../../cleanup/references/cancellation.md)处理。 |
| 交付 | `--phase delivery` | 查 `in_review`、`awaiting_acceptance`、`awaiting_merge`，按[交付流程](delivery.md)核验授权、结论和版本。 |
| 恢复 | `--phase recovery` | 查 `in_progress`、`blocked`。按[交接](blockers.md#后续运行恢复)优先回读原记录，缺少共享索引时才查询候选。 |
| 已完成 | 不调用 `scan` | 按本地清单的记录 ID 回读为 `done` 后[清理](../../cleanup/SKILL.md)，不扫描历史。 |

仅新领单阶段筛选任务类型。默认输出 `data.records`、`pending`、`ready`、`skipped`、`pages`。`pending` 标记 `transition: "promote"`，`ready` 标记 `transition: "claim"`，冲突的重复记录列入 `skipped`。其他阶段按相应状态分组。查询不写入、不通知，某阶段失败时继续其他独立阶段。只读巡检只展示结果。

## 状态写入检查

每次写入前重读原记录，将当前状态和目标状态解析为逻辑键。用[状态检查脚本](../scripts/states.py)检查这一步。参数为两个逻辑键，恢复时还须传交接中的 `resumeState`。

```bash
python3 "$tracker_skill_directory/scripts/states.py" "$current" "$target"
python3 "$tracker_skill_directory/scripts/states.py" blocked "$target" --resume-state "$resume_state"
```

脚本只判断状态转换路径。失败时停止写入。协调者仍须核验平台权限、当前版本及对应阶段的[交付证据](delivery.md)，状态变更后回读。不重复提交已到达的目标状态。

- 取消时保存原因并停止执行。重新读取原记录，按上表处理。已取消或已完成的任务只有经有权人员明确重开后才能根据依赖回到 `pending` 或 `ready`。
- 评审、验证或人工验收确认需要修复时退回 `in_progress`。
- 待验收期间，经核实的任务分支最新提交或目标分支与验收报告记录不一致时，原评审、验证和验收结论失效；确认最新提交和目标分支后退回 `in_review`，重新评审、验证并取得人工验收。
- 已发生合并且结果存疑时先核实远端，不重复合并。
- 从待验收进入待合并只能由有权人员手动操作。机器人只能在[恢复阻塞](blockers.md#后续运行恢复)时还原已核实的原状态。恢复操作本身不能授予合并权限。
