# 升级已有项目配置

客户端更新插件后，在每个需要升级的项目中运行[升级脚本](../scripts/upgrade.py)。脚本按配置内容和实际表结构识别差异，无需输入起始插件版本。它优先读取 `.bottack/config.json`。只有该文件不存在时，才读取 `.bottack/models.json`，升级后保留原件并生成 `.bottack/config.json`。两个文件都不存在时，使用[项目初始化](../SKILL.md#完整初始化)。

升级脚本不修改项目指令。若已读取的 `AGENTS.md` 或 `CLAUDE.md` 仍有旧版 Bottack 的全局派工指令，指出位置并建议将该要求限定在 `bot-mode` 工作流内。保留项目自身的规则。

## 预览

将 `upgrade` 设为本技能目录下 `scripts/upgrade.py` 的绝对路径，`project_root` 设为目标项目根目录。默认只读。仅启用飞书时，脚本会以机器人身份读取任务表的状态列和字段列表。

```bash
python3 "$upgrade" --project "$project_root"
```

核对输出中的 `actions` 和 `remote`。若 `changed` 为 `false`，无需写入。检查时注意以下情况。

- 保留角色、工具和验证技能。预览会列出要删除的旧 `repository` 模块和 `issueTracker.authorization`。升级后，旧设置中的 `scope`、`source` 和 `stopConditions` 不再生效。需要限定任务来源、范围或停止条件时，在本轮指令中写明。
- 保留命令行接入。应用直连时，将 `issueTracker.app.envFile` 移到顶层，将旧变量名转换为变量引用。两处都未指定路径时采用模板路径。旧路径显式为 `null` 时，先核实并指定凭据文件。不要在聊天中发送凭据。
- 将旧附件映射 `fields.recordings` 迁到 `fields.attachments`，沿用原字段标识，不改动附件。仅移除值为 `null` 的 `fields.progress`，保留远端进展列。
- 飞书表已有“任务类型”列时，核实它是单选列，选项为“缺陷”和“需求”，顺序不限。缺少该列且没有旧映射时，补建该列。回读确认后保存 `fields.taskType`。升级不填写历史记录的任务类型。
- 启用飞书时，按 `baseToken`、`tableId` 和 `fields.status` 核对单选列。已有自定义映射必须能按名称或标识定位到唯一选项。缺少映射时按[任务表模板](../../lark-issue-tracker/assets/table-ui.json)补齐。只在原列表末尾追加缺少的标准选项，例如“待合并”。不删列、不重置任务表、不改记录。

无法识别的格式、映射冲突或字段类型不符时停止。报告需要核实的具体字段，保留原配置。不要用默认配置覆盖已有文件。

## 应用与复核

确认用户同意预览中的本地改动和飞书字段更新。将 `digest` 设为已核对的预览输出中的顶层 `digest` 值。追加状态选项时，脚本会提交完整的状态列定义。执行期间避免其他人同时改表。

```bash
python3 "$upgrade" --project "$project_root" --apply "$digest"
```

脚本在写入前备份原配置。备份文件位于 `.bottack/`，以原文件名开头、以 `.bak` 结尾。妥善保管，勿提交。执行后报告备份路径和实际变更，再次预览确认没有遗漏。若项目指令或自定义脚本仍引用 `.bottack/models.json`，另行改为 `.bottack/config.json`。

若摘要不匹配，重新预览并核对差异。若远端写入超时、回读失败或本地保存失败，先核实状态列、任务类型列及本地文件，再预览剩余改动。不要原样重发写入或删除已追加的选项。需要恢复本地配置时，先比较备份与当前文件，保留期间新增的改动。恢复本地文件不会撤销飞书变更。
