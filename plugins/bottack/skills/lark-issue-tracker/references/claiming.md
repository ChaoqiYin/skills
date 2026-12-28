# 新领单

## 新领单判定

只看记录自身，包括父记录和子记录。`issueTracker.fields.taskType` 的值须精确等于“任务”。按 `issueTracker.states` 映射，`pending` 可晋级为 `ready`，`ready` 才可领为 `in_progress`。两步都须满足项目规则、前置任务、交接、权限和名额要求。在途任务、阻塞恢复、交付、取消和清理不按新领单条件过滤。

## 判定脚本与必走步骤

`bot-mode` 巡检和直接指定记录开工都用 `claim.py`，共享同一项目独占边界。以下命令中，`tracker_skill_directory` 是本技能目录的绝对路径，`project_root` 是项目根目录。

巡检先按[阶段](states.md#巡检查询)取候选。指定单条记录时直接按记录 ID 核对。

```bash
python3 "$tracker_skill_directory/scripts/claim.py" --project "$project_root" scan
```

每次流转一条记录。持有独占权后复核名额、[前置任务](dependencies.md)、[未解决交接](blockers.md#后续运行恢复)、权限和状态，立即重读检查。退出码为 `0` 且 `data.eligible` 为 `true` 才继续。

```bash
python3 "$tracker_skill_directory/scripts/claim.py" --project "$project_root" \
	check --record-id "$record_id" --transition claim
```

按[状态写入检查](states.md#状态写入检查)只更新状态，紧接着回读。退出码为 `0` 且 `data.verified` 为 `true` 表示自身类型仍为“任务”，状态已到达目标。

```bash
python3 "$tracker_skill_directory/scripts/claim.py" --project "$project_root" \
	verify --record-id "$record_id" --transition claim
```

晋级只转为 `ready`，两条命令均用 `--transition promote`，通过后释放独占权，不派工。领取转为 `in_progress` 后登记占用，确认其他轮次可查到，再释放独占权并派工。

无法确认独占、名额、状态、身份或响应时停止流转。类型缺失、改变或不符，以及配置、查询或解析失败，都不得派工。结果不明时先核对远端，再决定是否重试写入。状态选项名称或唯一 ID 都可配置，无法解析时核对状态字段并改用实际选项名称。
