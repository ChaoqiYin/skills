---
name: bot-start
disable-model-invocation: true
description: 同步项目代码，启动一轮巡检和领单。默认跨轮次最多同时处理 5 个任务。
---

# 启动一轮巡检

跨轮次默认最多同时处理 5 个任务。调整上限或跳过同步仅对本轮生效。只巡检时不领单。只读时还须跳过同步，禁止写入。

先[同步代码](../bot-mode/references/repository.md#巡检前同步)，再交给 [bot-mode](../bot-mode/SKILL.md) 巡检，按[剩余名额](../bot-mode/SKILL.md#三、应用触发规则)领单。

飞书按[巡检查询](../lark-issue-tracker/references/states.md#巡检查询)分阶段筛选状态、分页去重。单条记录按记录 ID 核对。运行 `claim.py`，按[新领单](../lark-issue-tracker/references/claiming.md)执行判定和写入检查。无可执行任务时退出。
