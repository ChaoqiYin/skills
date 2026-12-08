# 调用 Codex

角色使用 `codex` 时，按 `tools.codex.command` 调用本地 Codex，沿用本地设置。

## 检查命令

初始化时，在配置的命令数组后分别追加 `--version`、`--help` 和 `exec --help`。确认支持 `exec`、标准输入提示、`--cd` 和 `--output-last-message`。

## 启动任务

示例使用 `codex`，调用时替换为配置的命令数组：

```bash
codex exec --cd "$work_directory" \
	--output-last-message "$task_directory/result.md" - \
	< "$task_directory/brief.md" \
	> "$task_directory/stdout.log" \
	2> "$task_directory/stderr.log"
```

`work_directory` 是工作目录的绝对路径。`task_directory` 是简报、日志和结果所在目录的绝对路径。调用进程也使用 `work_directory`，使工具加载该项目的配置。

## 收集结果

核对退出码、最终报告和产物，记录进程标识。使用事件输出时，按本地帮助确认格式，记录返回的会话标识。进程失败或缺少最终报告时，将日志和已完成部分返回 `coordinator`。

后续任务默认启动新会话。必须保留运行状态时，按本地 `codex exec resume --help` 中的参数和已有会话标识继续。
