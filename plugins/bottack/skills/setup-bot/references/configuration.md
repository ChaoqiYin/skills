# 配置读写

将 `manager` 设为[配置脚本](../scripts/config.py)的绝对路径，`config` 设为项目根目录下的 `.bottack/config.json` 绝对路径。脚本只需 Python 3 标准库。字段和类型以[配置结构](../assets/config.schema.json)为准。

## 创建与检查

从[模板](../../../config.json)生成用户确认过的完整配置文件 `draft`。首次创建使用 `init`。同内容重复执行不改写，已有不同内容时使用局部更新。

```bash
python3 "$manager" "$config" init < "$draft"
python3 "$manager" "$config" check
python3 "$manager" "$config" check --section roles
```

`check` 只读。省略模块时检查整份配置。角色和工具相互引用，检查任一模块时会同时核对两者。项目验证技能需提供可读取的项目内相对路径、名称和描述。交接目录遵守[本地交接规则](../../bot-mode/references/handoff.md)。

## 局部更新

模块名可选 `roles`、`tools`、`verification`、`issueTracker`。指定模块时只传该模块的内容。以下示例仅在用户选择调整评审工具后使用。

```bash
printf '%s\n' '{"review":"codex"}' | python3 "$manager" "$config" update --section roles
```

对象逐层合并，数组整体替换。未指定模块时传顶层局部对象，例如同时添加工具和调整分工。启用飞书时必须提供 `issueTracker.app` 和顶层 `envFile`，`issueTracker.app` 不能设为 `null`。已有飞书配置缺少应用凭据时，一次更新同时传入 `envFile` 和 `issueTracker.app`，保留原有目标和映射。其他可空字段传 `null` 时保留空值。

修改已有的 `baseToken` 或 `tableId` 时，脚本清空表链接、视图、字段映射和状态映射。更换多维表格时也清空数据表 ID。可在同一次更新中提供新目标的链接和各项 ID。核验新表的字段和机器人权限后再配置映射。

写入前校验结构。启用飞书后可以分步补齐目标、字段和状态，完成后再运行 `check --section issueTracker`。未通过完整检查或未回读远端时报告待核验，不推断目标、权限或数据已生效。局部更新不校验无关模块。

脚本以读取时的原始内容核对并发修改，使用写锁、同目录临时文件和原子替换，保存后回读。出现锁冲突或内容变化时重新读取并核对变更，不强拆锁或覆盖并发修改。脚本失败返回退出码 2。
