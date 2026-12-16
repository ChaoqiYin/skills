---
name: cleanup
description: 在领取任务前或验收完成后，检查并清理任务专属的构建缓存和本地验收证据。支持只读预览和重试。
---

# 清理已验收任务的本地文件

由协调者执行。只检查用户指定的项目和任务。只读请求只运行 `list` 和不带 `--apply` 的预览。没有删除授权时，报告可清理项并保留文件。

将 `script` 设为本技能的 [resources.py](scripts/resources.py) 绝对路径。将 `project` 设为各轮巡检共用的项目根目录。临时工作树沿用该路径。

## 为新任务分配目录

1. 使用稳定的任务标识 `task`。飞书任务用数据表 ID 和记录 ID 组合，避免使用标题。
2. 在构建或验证前运行下列命令。每次独立执行使用新目录。

```bash
python3 "$script" --project "$project" init "$task"
```

3. 保存输出中的 `run` 和 `directory`。将目录写入简报。把可再生的构建缓存写入 `directory/cache`。把录屏、截图和脱敏日志写入 `directory/evidence`。不得放入唯一交付件、共享依赖、交接记录或凭据。不要提交 `.bottack/resources/`。
4. 确认所有写入进程已退出。用实际交付版本 `version` 封存目录。封存后禁止复用。

```bash
python3 "$script" --project "$project" seal "$run" "$task" "$version"
```

## 在领取前或验收后检查

1. 列出未清理完的目录。即使没有可领取任务，也执行这一步。

```bash
python3 "$script" --project "$project" list
```

2. 跳过缺少版本、仍在使用、存在未解决交接或记录损坏的目录。对未登记的历史文件只报告路径和归属依据。保留共享缓存和工作树。
3. 按任务和版本核对验收结论。飞书任务按[交付流程](../lark-issue-tracker/references/delivery.md)回读原记录。仅处理状态为 `done` 且验收版本一致的任务。其他任务须有该版本的明确验收结论。
4. 分别用 `cache` 和 `evidence` 作为 `kind` 预览待删目录。跳过 `removed` 中已有的类别。核对目录内容、项目保留要求和其他任务的引用。

```bash
python3 "$script" --project "$project" clean "$run" "$task" "$version" "$kind"
```

## 删除已核实的文件

脚本只检查本地记录。协调者须在每次删除前复核授权、验收状态和版本。无法核实时保留文件。

1. 确认缓存可再生且无人使用后，删除任务缓存。

```bash
python3 "$script" --project "$project" clean "$run" "$task" "$version" cache --accepted --apply
```

2. 逐项核对证据归档位置、版本和可读性。保留仍被本地索引引用的证据。只有整目录都可删除时才执行下列命令。不得删除远端附件。

```bash
python3 "$script" --project "$project" clean "$run" "$task" "$version" evidence --accepted --archived --apply
```

3. 按 `removed` 报告删除时间和文件字节数。列出保留项及原因。遇到占用或错误时跳过该目录，下轮重新核验。不要强拆锁或回退需求状态。继续处理其他任务。
