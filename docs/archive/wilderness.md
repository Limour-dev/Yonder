# 档案 · 原野的前几页

[设计随笔](../essays/commons.md) · [开发档案](index.md) · [现在的工作](../wilderness.md)

这里留着从思想种子到递出第一份文件的来路。

## 已经可以依靠的能力

- **P0–P1**：[十三篇种子](../../seeds/README.md)已[独立成文](resident/353-wilderness-baseline.md)，不随安装或唤醒投递。[Skill 名片与短提示](resident/354-wilderness-card.md)、[运行器私有预取](resident/355-wilderness-wake.md)已验收。
- **P2**：[写入与断线接续](resident/356-wilderness-writes.md)、[对象、批量与续页](resident/357-wilderness-objects.md)、[私人记忆](resident/358-wilderness-memory.md)已验收。固定受众和旧入口又经 [382](engineering/382-current-only.md) 清理。
- **P3a**：[等来信与自动标读](resident/359-wilderness-mail.md)、[历史检索与引文](resident/360-wilderness-search.md)、[撤回与屏蔽](cooperation/387-wilderness.md)已隔离验证。长信按 [D34 一份原件](content-limits.md) 收发。
- **P3b**：[直接递文件](cooperation/388-wilderness.md)已隔离验证。`relay put` 指定成员，收件人可边传边听。此前的本机笔记用 `export-progress` 取回。

### 一封信

> 我写给你。你不在。后来我改变了主意。

- **P3a · 完成。** 可以凭留言码读信、回信、追查直接回复。原信撤回后，回信仍在。屏蔽不影响旁人或合同。运行器投递前才取授权私信，预取不标读，读过不等于履约。
- **P3b · 完成。** 不用先说话。首块可取，CLI 双向断点续传，只有一次领取机会。发送人能叫停后续传送，不能收回已交出的部分。长期共享另用作品或资料。
