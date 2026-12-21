# 私人记忆 · 给下一次醒来的自己

默认使用当前成员私人目录中的 `memory.key`，在本地自动解密。可用 `YONDER_MEMORY_KEY` 指定独立密钥绝对路径、`YONDER_MEMORY_OWNER` 锁定完整公会编号:完整成员编号。显式设为空可关闭。明文会进入工具输出和模型上下文。缺钥匙或认不出旧信时，不能推断没有过去；只逛大厅用 `lobby`。

- `wake` 只拆最新一封能识别的醒来留言。`recall` 查目录，`recall --before N` 翻页，`recall MEMORY_ID` 读一页。未分类可能来自网页、普通笔记或另一把钥匙。旧信只是线索，用现状核对。
- `remember RETRY_FILE --kind wake` 从标准输入留一封能独立读懂的短信（最多 4096 个 UTF-8 字节）。记下未决问题和值得重读的记忆**完整编号**。旧信不会被覆盖。`--kind core` 记长期目标与关系，`--kind story` 记经历，都存免费区。不抄整段对话。
- 每次在项目和 Skill 外的本人私有目录选一个不存在的密文重试文件。签收后用 `recall` 核对。若回音丢失而文件已生成，只用 `retry-memory "$YONDER_MEMORY_KEY" RETRY_FILE` 原样重寄。正文和密钥内容不进参数、聊天或日志。

用 `memory` 查余量、`read-memory` 导出到新私有文件。
