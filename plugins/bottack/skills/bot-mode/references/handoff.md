# 交接数据与本地脚本

将 `bot_mode_directory` 设为 `bot-mode` 技能目录的绝对路径，`project_root` 设为项目根目录。结构定义在 [handoff.schema.json](../assets/handoff.schema.json)，通过 [handoff.py](../scripts/handoff.py) 创建、读取和更新。脚本只操作本地文件，不调用飞书，不授予操作权限。

## 文件与标识

脚本从项目 `.bottack/config.json` 读取 `issueTracker.handoffDirectory`，默认使用 `.bottack/handoffs`。尚未生成项目配置时也使用该默认目录。目录必须位于项目内，不能指向插件安装目录或项目外部。

配置损坏或无法读取时，记录该错误，使用 `--handoff-directory .bottack/handoffs` 显式选择项目内目录。已有交接位于其他已确认目录时沿用其路径。该参数跳过配置读取，但仍检查目录在项目内。保留原配置，修复后先核对本次显式目录中的未完成交接。

任务未完成且未取消时，即使已解除阻塞，也要保留交接记录。若任务已取消，按[取消清理流程](../../cleanup/references/cancellation.md)保留重试依据。确认任务完成后，协调者立即按[清理技能](../../cleanup/SKILL.md)清理默认目录中属于该任务的交接记录。自定义目录不在自动清理范围内。

每份文件命名为 `<blockerKey>.json`。`blockerKey` 由 `task.id` 和 `issueKey` 计算，不包含运行编号、时间、阶段、摘要或问题类别。后续运行先查已有交接，沿用原来的两项标识。

- `task.id` 是任务的稳定标识。已关联飞书记录时使用 `baseToken/tableId/recordId` 组合，任务编号另存为 `task.number`。只有编号相同不代表同一任务。尚未关联记录时使用项目内唯一的任务标识，之后补充资源 ID，保留原 `task.id`。
- `issueKey` 是问题的英文标识，如 `claude-launch`、`install-dependency` 或 `verify-startup`。同一问题跨运行复用该值。已解决后再次发生的独立问题，确认是新事件后使用有区别的标识，不能只因换了会话就改名。
- `runId` 标识当前运行。优先使用客户端会话标识，没有时生成并注明本地运行标识。原有尝试保留各自的 `runId`。

## 固定字段

| 字段 | 内容 |
|---|---|
| `version`、`revision` | 格式版本与文件修订号，由脚本管理 |
| `task` | 稳定任务标识、展示编号、原记录链接及已核验的资源 ID |
| `runId`、`blockerKey`、`issueKey` | 当前运行、稳定阻塞标识和问题标识 |
| `phase`、`category`、`status` | 当前阶段、问题类别及 `open` 或 `resolved` |
| `summary`、`evidence` | 问题说明及证据路径或链接，至少提供一项证据 |
| `attempts` | 追加式尝试记录，每项包含 `runId`、`action`、`result`、`evidence` |
| `resumeConditions` | 恢复条件列表，每项包含固定 `id`、`description`、`status` 和证据 |
| `resumeState`、`nextStep` | 恢复后的逻辑状态和下一条可执行步骤 |
| `completedWork`、`dependencies` | 已完成内容及前置任务链接 |
| `decision` | 业务决定的问题、建议、人员及权限依据和回复 ID；技术问题为 `null` |
| `remoteOperations` | 写回阻塞、评论、提及和恢复状态的独立结果 |
| `remoteHistory` | 脚本追加的历史远端结果，保留先前成功及失败记录，调用方不得改写 |
| `createdAt`、`updatedAt` | 带时区的创建与更新时间，由脚本管理 |

`category` 使用 `business_decision`、`tool`、`dependency`、`verification`、`permission`、`remote_write` 或 `other`。`phase` 使用 schema 中的固定值，不能把问题说明写成新的阶段键。

恢复条件的 `status` 为 `pending` 或 `met`。标为 `met` 时必须附核验证据，全部条件满足后才能把交接标为 `resolved`。这只表示该问题已解决，不代表整个需求已验收。

`remoteOperations` 固定包含 `blockRecord`、`comment`、`mention` 和 `resumeRecord`，每项有 `status`、`id`、`error`、`evidence`。`comment.id` 保存原记录评论 ID，回复 ID 保存在 `decision.replyIds`。

| 远端结果 | 含义 |
|---|---|
| `pending` | 需要执行，尚未获得结果 |
| `succeeded` | 操作已确认成功，必须有证据；评论还须有评论 ID |
| `failed` | 已确认失败，保存原因 |
| `unknown` | 超时或响应无法确认，保存原因，先核对远端再重试 |
| `not_authorized` | 用户限制或平台权限不允许操作，记录具体原因 |
| `not_required` | 该操作不适用，例如已确认任务无负责人且无需提及其他人员 |

关联记录的提及操作初始为 `pending`。确认没有负责人且无需提及其他人员后改为 `not_required`。`pending` 只表示待处理。用户限制或平台权限不允许操作时记为 `not_authorized`。没有关联远端记录时，远端操作默认为 `not_required`。

## 创建交接

关联飞书时，先将阻塞前核实的逻辑状态传给 `--resume-state`。无法确认时用 `unknown` 保存本地交接。核对原记录、评论或状态历史后补齐，才能解除阻塞。更正已有状态时追加证据。未关联飞书时可省略该参数。

```bash
python3 "$bot_mode_directory/scripts/handoff.py" init \
	--project-root "$project_root" \
	--task-id "$task_id" --run-id "$run_id" --issue-key "$issue_key" \
	--phase verification --category verification --resume-state "$resume_state" \
	--summary "$problem_summary" --evidence "$evidence_path" \
	--attempt "$attempted_action" --attempt-result "$attempt_result" \
	--condition "$resume_condition" --next-step "$next_step" \
	--task-number "$task_number" --record-url "$record_url" \
	--base-token "$base_token" --table-id "$table_id" --record-id "$record_id"
```

阶段和类别按实际问题选择，重复 `--evidence`、`--condition`、`--completed` 或 `--dependency` 可增加条目。没有记录关联时省略相应参数，不传空字符串。业务决定使用 `--category business_decision`，再补充 `decision` 中的人员和权限依据。

`init` 返回路径、是否新建及交接内容。同一任务和问题已经存在时，返回原内容，不清空证据、评论 ID 或远端结果。后续运行通过 `read` 和 `write` 补充进展。

## 读取、校验和更新

```bash
python3 "$bot_mode_directory/scripts/handoff.py" list --project-root "$project_root"
python3 "$bot_mode_directory/scripts/handoff.py" read \
	--project-root "$project_root" --blocker-key "$blocker_key" > "$pending_file"
python3 "$bot_mode_directory/scripts/handoff.py" validate --file "$pending_file"
python3 "$bot_mode_directory/scripts/handoff.py" write \
	--project-root "$project_root" --input "$pending_file"
```

读取后修改临时副本，保留旧证据、恢复条件证据和尝试，在列表末尾追加新内容。保留 `revision`、创建时间、任务和问题标识，更新 `runId`、阶段、远端结果及已核验的恢复条件。`write` 校验后以锁和原子替换保存，自动增加修订号和更新时间。内容未变时不改写文件。

修订冲突时重新读取，再核对本次差异。不能用旧副本覆盖新结果。已成功的评论和提及不重置为待执行。原记录后续同步或恢复状态再次写入时，可以记录新的结果，脚本将旧结果追加到 `remoteHistory`，保留先前成功证据。未知结果须先核对，附新增证据，不能直接改为 `pending` 重发。

关联远端记录的交接写成 `resolved` 时，脚本在同一次写入中将尚未登记的 `resumeRecord` 设为 `pending`。用户限制或平台权限不允许恢复时由调用方标记 `not_authorized`，待恢复事项仍会出现在 `list` 中。该意图不触发远端操作，也不表示同一任务的其他阻塞已解决。

`list` 默认返回未解决交接，以及问题已解决但远端操作仍未完成的交接。`--all` 返回全部记录。`read`、`list` 和 `validate` 不创建目录或文件。

脚本面向 macOS 和 Linux，使用 Python 标准库。成功退出码为 `0`，结构、读取、路径或修订冲突退出码为 `2`，错误写入标准错误。脚本不验证飞书权限或代替远端核对。
