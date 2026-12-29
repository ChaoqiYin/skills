# 调用 Antigravity

角色使用 `agy` 时，按 `tools.agy.command` 调用本地 Antigravity CLI，沿用本地设置。

## 检查命令

初始化时，在配置的命令数组后分别追加 `--version` 和 `--help`。确认支持 `--input-format`、`--output-format`、`--disable-slash-commands` 和 `--conversation`。

## 启动任务

在简报指定的目录中运行命令。示例使用 `agy`，调用时替换为配置的命令数组：

```bash
agy --input-format text --output-format json --disable-slash-commands \
	< "$task_directory/brief.md" \
	> "$task_directory/result.json" \
	2> "$task_directory/stderr.log"
```

`task_directory` 是简报、日志和结果所在目录的绝对路径。使用进程接口设置工作目录。简报文件须非空并通过标准输入传入（空标准输入会进入交互模式；`--print` 接收行内提示字符串，不与纯文本标准输入混用；`--disable-slash-commands` 避免将简报中的斜杠内容按斜杠命令展开）。

## 收集结果

核对退出码及 JSON 中的 `status`（成功为 `SUCCESS`）、`response` 和 `error`。记录 `conversation_id`，检查报告引用的产物。结果为空、状态非 `SUCCESS`、格式错误或执行失败时，将标准错误和已完成部分返回 `coordinator`。

后续任务默认启动新会话。必须保留运行状态时，按本地 `--help` 中的恢复参数（`--conversation`）和已有 `conversation_id` 继续。
