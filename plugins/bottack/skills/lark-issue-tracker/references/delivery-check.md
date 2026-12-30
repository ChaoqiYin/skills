# 交付前检查

协调者把本轮核实的证据交给[检查脚本](../scripts/delivery.py)。脚本只读标准输入，不连接飞书。协调者核实平台权限、版本及验收结果。每次上传、发报告或流转后先回读，再用最新结果重新检查。

```bash
python3 "$tracker_skill_directory/scripts/delivery.py" < "$snapshot"
```

下例为同一记录的录屏和架构图。替换示例值，缺少证据时不得编造。将脱敏快照保存在[该任务的交付目录](delivery.md)中。

```json
{
  "record": "recExample",
  "version": "commit-id",
  "state": "in_review",
  "implementers": ["implementation-session"],
  "reviews": [
    {"session": "review-session", "version": "commit-id", "status": "PASS", "evidence": "review.log"}
  ],
  "verification": {"session": "verification-session", "version": "commit-id", "status": "PASS", "evidence": "checks.log"},
  "recordingRequired": true,
  "recording": "task-commit-id-demo.mp4",
  "diagramRequired": true,
  "diagram": "task-commit-id-flow.png",
  "files": ["task-commit-id-demo.mp4", "task-commit-id-flow.png"],
  "fields": {"attachments": "fldExample"},
  "attachmentFieldIds": ["fldExample"],
  "confirmed": [
    {"record": "recExample", "version": "commit-id", "kind": "attachment", "file": "task-commit-id-demo.mp4", "id": "file-token"}
  ],
  "reconciled": true
}
```

- 填入所有产出交付物的会话和必需评审的会话标识。会话标识必须是互不重复的非空字符串，不得含首尾空白。协调者不执行工程修改。核对各份证据的实际内容。只用本次交付范围内的记录和版本。
- 按验收要求填写两个必需标志。无需文件时清单填空数组，省略对应文件名。提供配置中的字段映射和实表中已确认的附件列编号。用户附件是需求方资料，不列入交付文件清单或 `confirmed`，也不通过交付上传接口回写。
- 分页读取原记录评论及附件。按记录、版本、报告类型核对机器人发布的正文、提及和评论编号。附件再核对文件名、文件标识及内容。旧报告按合并请求链接、提交、目标分支与当前核实结果匹配，任一不符时排除原报告。只把当前范围内的核实项放入 `confirmed`。验收报告用 `acceptance`，完成报告用 `completion`。仍有未知写入结果时将 `reconciled` 设为 `false`。
- 人工验收通过后才填写 `acceptedVersion`。脚本只返回下一项操作。遇到错误先查明原因，不继续写入。

## 检查失败、等待与阻塞

检查脚本以非零状态退出时，先核实并补齐。本轮无法解决时，待合并走[阻塞反馈](delivery.md#阻塞反馈)，其他走[退回和重试](delivery.md#退回和重试)。

待验收脚本返回 `wait` 时保留等待人工验收。

## 合并请求证据

从待验收开始，有代码分支待合并的任务每次都要提供 `pullRequest`。确认无代码合并需求时，将 `pullRequest` 设为 `null`。查询失败时停止交付。

进入[待合并](delivery.md#待合并)后，将以下字段合入同一份证据快照。示例中的提交编号对应上文的 `version`。从人工变更历史及当时的验收报告取得 `manualMergeApproval`，其中 `actor` 为已核实有权操作的人。独立执行 `git fetch` 查询远端取得 `pullRequest`，不得用当前远端值反推历史授权。未创建合并请求时可省略 `url` 或设为 `null`，用 `branch` 标明来源分支。

```json
{
  "state": "awaiting_merge",
  "acceptedVersion": "commit-id",
  "manualMergeApproval": {
    "record": "recExample",
    "actor": "person-id",
    "version": "commit-id",
    "branch": "feat/example",
    "url": "https://example.org/org/project/pull/4",
    "target": "main"
  },
  "pullRequest": {
    "branch": "feat/example",
    "url": "https://example.org/org/project/pull/4",
    "target": "main",
    "head": "commit-id",
    "status": "open",
    "ready": true
  }
}
```

通过 Git 核实来源分支、目标分支、已验收提交且无合并冲突后将 `ready` 设为 `true`。未创建合并请求时可省略 `url` 或设为 `null`，用 `branch` 标明来源分支。脚本返回 `merge` 时，由协调者按[仓库合并流程](../../bot-mode/references/repository.md#合并授权)执行合并。回读确认远端目标分支已合入后，将 `status` 设为 `merged`，填入合并结果提交编号 `mergeCommit`，保留已验收的 `head` 和原授权，再次检查以补发完成报告或更新状态。
