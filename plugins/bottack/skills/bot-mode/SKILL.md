---
name: bot-mode
disable-model-invocation: true
description: 按项目角色分工调用 Codex、Claude Code 或 Antigravity (agy)，协调工程任务并验收结果。启用飞书多维表格时，关联需求、进展、阻塞和验收状态。项目配置使用 setup-bot。
---

# 编排工程任务

显式调用 `bot-mode`、通过 [bot-start](../bot-start/SKILL.md) 巡检，或准备委派工程任务、启动多智能体协作时使用。单独调用辅助技能的派工按[辅助流程交接](references/execution.md#辅助流程交接)。

遵守用户指令和项目规则。禁止强推或部署，未获合并授权前不直接推送目标分支。讨论、计划或评审只交付请求的结果。

## 一、识别会话职责

仅从 `bot-start` 接续时巡检，沿用本轮同步结果和限制。其他请求只处理指定任务。

已有简报时，按来源、角色和绝对路径接续。派生、交接、恢复和上下文压缩后沿用原流程，并复核原简报和进度。`coordinator` 核对工具和项目路径后继续，无需再次交接。其他角色执行[任务会话契约](worker.md)。

## 二、核对配置和任务

确定项目根目录，按[角色与工具配置](references/agents.md)读取 `.bottack/config.json` 并应用本次调整。配置缺失或无效时，普通请求和只读巡检只报告缺项并暂停派工。其他任务用 [setup-bot](../setup-bot/SKILL.md) 补齐。当前工具与协调者分工一致时继续，否则按[总体调度](references/execution.md#交接总体调度)交接一次并收集反馈。

协调者完整读取[角色定义](references/roles.md)和[自主执行](../autonomous-execution/SKILL.md)，核对目标、现有改动、输入版本、交付物、验收条件和限制。恢复前核对[未完成交接](references/blockers.md#后续运行恢复)、活跃会话及已有产物。

## 三、应用触发规则

完整读取[任务触发规则](references/routing.md)，记录适用规则及所需证据。目标或重要前提变化时重新检查。

触发 R12 时读取[飞书需求管理](../lark-issue-tracker/SKILL.md)，按[状态](../lark-issue-tracker/references/states.md#按状态接续)接续。代码交付先查[仓库交付规则](references/repository.md)。原记录回读确认为进行中才实施。只读查询不领取、不改状态、不清理。

[巡检](../lark-issue-tracker/references/states.md#巡检查询)按下列顺序检查，即使没有剩余名额。只读巡检只查询。

1. 核对交接记录和活跃会话。
2. [处理已取消任务](../cleanup/references/cancellation.md)。
3. 按[交付流程](../lark-issue-tracker/references/delivery.md)接续待评审，核对待验收反馈，处理待合并。
4. [清理已完成任务的本地残留](../cleanup/SKILL.md#确定清理范围)。

按任务标识统计跨轮次活跃任务，恢复与领取共用剩余名额。飞书巡检和直接指定记录开工都用 `claim.py`，按[新领单](../lark-issue-tracker/references/claiming.md#判定脚本与必走步骤)核对共享独占、名额和写入。按[交接规则](../lark-issue-tracker/references/blockers.md#后续运行恢复)查证。持有同一项目独占权后，复核名额、依赖、交接、权限和任务状态，再执行恢复。登记占用并确认其他轮次可见后释放。无法确认独占、名额或状态时暂停恢复和领取。

## 四、组织独立会话

按[调用与交接](references/execution.md)准备简报和工作目录。所有工程修改均由独立 `implementation` 会话实现，另派 `verification` 会话验收。协调者遵守[角色边界](references/roles.md)。共享接口或状态先定契约，再派依赖工作。构建或验证前[分配运行目录](../cleanup/SKILL.md#分配与封存运行目录)。

## 五、收集与验收

核对报告、产物和证据，按[评审与验证](references/verification.md)验收最终版本。整合或修复需要改动时重新派给实现会话。写入结束后封存运行目录。

飞书按[交付流程](../lark-issue-tracker/references/delivery.md)接续，回读为 `done` 才算完成，为 `cancelled` 时按[取消流程](../cleanup/references/cancellation.md)处理。任务完成并写完收尾日志后立即[清理本地产物](../cleanup/SKILL.md)。用户要求停止或达到约定限制时结束执行，保留未完成任务的产物。

报告结果、取舍、会话记录、可访问的产物和缺口。关联需求时附原记录链接、核验状态和未完成的远端操作。

## 六、处理阻塞

排障后仍无法继续时，按[阻塞交接与恢复](references/blockers.md)保存交接并反馈。仅结束当前阻塞任务，继续管理其他已启动的独立任务。
