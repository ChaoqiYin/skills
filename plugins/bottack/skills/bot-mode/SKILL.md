---
name: bot-mode
disable-model-invocation: true
description: 按项目角色分工调用 Codex 或 Claude Code，协调工程任务并验收结果。启用飞书多维表格时，关联需求、进展、阻塞和验收状态。项目配置使用 setup-bot。
---

# 编排工程任务

仅在用户显式启动 `bot-mode`，或接续该工作流派生、交接或恢复的任务时，执行以下规则。普通请求和单独调用的其他技能不进入本工作流。遵守用户指令、项目规则和授权。讨论、计划或评审只交付请求的结果。

## 一、识别会话职责

简报指定 `coordinator` 时，核对工具和项目路径，直接继续协调。指定辅助技能及阶段时，按[辅助流程交接](references/execution.md#辅助流程交接)继续。其他角色只执行[任务会话契约](worker.md)，不重新发起调度。

## 二、核对配置和任务

直接收到任务时，确定项目根目录，按[角色与工具配置](references/agents.md)读取 `.bottack/config.json`，应用本次角色调整。缺失或无效时使用 [setup-bot](../setup-bot/SKILL.md)。当前会话已使用指定工具承担协调者时继续，否则按[总体调度](references/execution.md#交接总体调度)交接一次，收集结果并向用户反馈。

协调者完整读取[角色定义](references/roles.md)和[自主执行](../autonomous-execution/SKILL.md)。核对目标、现有改动、输入版本、交付物、验收条件和授权。恢复任务时先核对[未完成交接](references/blockers.md#后续运行恢复)、活跃会话及已有产物。

## 三、应用触发规则

完整读取[任务触发规则](references/routing.md)，记录适用规则及所需证据。目标或重要前提变化时重新检查。

触发 R12 时读取[飞书需求管理](../lark-issue-tracker/SKILL.md)，按[任务状态表](../lark-issue-tracker/references/states.md#按状态接续)接续。代码交付先查[仓库授权](references/repository.md)。关联需求只有回读确认为进行中才能实施。只读查询不领取、不改状态、不清理。

例行巡检先核对交接和活跃会话，处理已有人工验收结论及所有[待合并](../lark-issue-tracker/references/delivery.md#待合并)记录，再[补清已完成任务的本地产物](../cleanup/SKILL.md#确定清理范围)。没有新任务名额也要完成这些检查。按任务标识统计跨轮次的活跃任务，恢复与领取共用剩余名额。领取前串行复核名额和状态，无法确认时暂停领取。

## 四、组织独立会话

按[调用与交接](references/execution.md)准备简报和工作目录。本工作流内的所有工程修改，包括局部修改，都要分派相互独立的 `implementation` 和 `verification` 会话。协调者不直接修改工程交付文件。多个部分共享接口或状态时先确定契约，再分派依赖工作。构建或验证前按[运行目录说明](../cleanup/SKILL.md#分配与封存运行目录)分配目录。

## 五、收集与验收

核对每份报告、产物及检查证据。整合或修复需要修改文件时，重新分派实现。按[评审与验证](references/verification.md)核实最终版本。飞书任务按[交付流程](../lark-issue-tracker/references/delivery.md)接续。报告实际结果、重要取舍、会话记录、产物路径和缺口，关联需求附原记录链接、核验状态及未完成的远端操作。

写入结束后封存运行目录。写完收尾日志并确认任务完成后，立即按授权[清理该任务所有版本的本地产物](../cleanup/SKILL.md)。飞书任务须回读原记录，确认状态为 `done`。报告清理结果时使用仍可访问的交付位置。用户要求停止或达到约定限制时结束执行，保留未完成任务的产物。

## 六、处理阻塞

排障后仍无法继续时，按[阻塞交接与恢复](references/blockers.md)保存交接并反馈。仅结束当前阻塞任务，继续管理其他已启动的独立任务。
