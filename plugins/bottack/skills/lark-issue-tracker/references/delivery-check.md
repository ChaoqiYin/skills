# 交付前检查

协调者把本轮核实的证据交给[检查脚本](../scripts/delivery.py)。脚本只读标准输入，不连接飞书，也不替代授权、版本或验收判断。每次上传、发报告或流转后先回读，再用最新结果重新检查。

```bash
python3 "$tracker_skill_directory/scripts/delivery.py" < "$snapshot"
```

下例为同一记录的录屏和架构图。替换示例值，缺少证据时不得编造。快照保存在任务工作目录，不含凭据。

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

- 填入所有产出交付物的会话和必需评审的会话标识。协调者自行完成改动时也要列入实现者。核对各份证据的实际内容。只用本次交付范围内的记录和版本。
- 按验收要求填写两个必需标志。无需文件时清单填空数组，省略对应文件名。提供配置中的字段映射和实表中已确认的附件列编号。
- 分页读取原记录评论及附件。按记录、版本、报告类型核对机器人发布的正文、提及和评论编号。附件再核对文件名、文件标识及内容。只把核实项放入 `confirmed`。验收报告用 `acceptance`，完成报告用 `completion`。仍有未知写入结果时将 `reconciled` 设为 `false`。
- 人工验收通过后才填写 `acceptedVersion`。脚本只返回下一项操作。遇到错误先查明原因，不继续写入。
