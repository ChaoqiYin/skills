# 调用 Claude Code

角色使用 `claude` 时，按 `tools.claude.command` 调用本地 Claude Code，沿用本地设置。

## 检查命令

初始化时，在配置的命令数组后分别追加 `--version` 和 `--help`。确认支持 `--print` 与 `--output-format json`。

## 启动任务

在简报指定的目录中运行命令。示例使用 `claude`，调用时替换为配置的命令数组：

```bash
claude --print --output-format json \
	< "$task_directory/brief.md" \
	> "$task_directory/result.json" \
	2> "$task_directory/stderr.log"
```

`task_directory` 是简报、日志和结果所在目录的绝对路径。使用进程接口设置工作目录，简报通过标准输入传入。

## 收集结果

核对退出码及 JSON 中的 `is_error` 和 `result`。记录 `session_id`，检查报告引用的产物。结果为空、格式错误或执行失败时，将标准错误和已完成部分返回 `coordinator`。

后续任务默认启动新会话。必须保留运行状态时，按本地 `--help` 中的恢复参数和已有 `session_id` 继续。
