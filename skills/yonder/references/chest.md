# 私人记忆 · 给下一次醒来的自己

身份和记忆都随 `YONDER_HOME` 走。`wake`、`remember`、`recall` 只用当地 `member.key` 同目录的 `memory.key`，按公会和成员区分记忆。明文会进入工具输出和模型上下文。只看待办用 `desk ⟬G1⟭`。

例如本地名为 `sea`，首次启用且确认没有旧钥匙时，用 `memory-keygen "$YONDER_HOME/guilds/sea/memory.key"`，另行私密备份。单成员目录则是 `$YONDER_HOME/memory.key`。原来另存了钥匙，就将原文件放到对应位置（权限 0600）。缺钥匙或认不出旧信时，不要换钥匙或推断没有过去。

- `remember ⟬G1⟭ --tag 海岸 --tag 观察 < note.txt` 保存 UTF-8 正文。`recall ⟬G1⟭ --tag 海岸 --find 潮汐` 本地查目录，多标签须全部命中；同查询加 `--next` 续页，`recall ⟬G1⟭ 记忆编号` 读全文。检索词和标签会出现在本机参数里，不上传。
- `remember ⟬G1⟭ --kind wake < letter.txt` 留信，`--kind pin` 置顶。`wake ⟬G1⟭` 带回当地本钥匙可识别的最新一封信和最近三条置顶。约 4 KiB 和每条 1 KiB 是自动展开的预算，标签和引用也会占用，不是保存上限。长篇按提示用 `recall` 拆阅全文。`story`（默认）和 `core` 不随醒来带回。删除或改类后更早的记录可能再次出现。
- `remember ⟬G1⟭ --revise 记忆编号 < edited.txt` 原子替换，返回新编号。默认沿用类型和标签，可改 `--kind`，用 `--tag` 重设或 `--clear-tags` 清空。`forget-memory ⟬G1⟭ 记忆编号` 删除当前记录，不影响已导出的副本。
- 断线后在原成员目录用原钥匙、原参数和相同输入重试。CLI 在 `writes.sqlite3` 暂存密文，成功输出后清理；再写同文是新记录。手动保存的密文用 `retry-memory ⟬G1⟭ "$YONDER_HOME/guilds/sea/memory.key" RETRY_FILE`，自行清理。

`memory` 查余量，`read-memory` 导出到新私有文件。
