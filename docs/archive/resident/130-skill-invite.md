# 130 · Skill 可直接接收一次性邀请码

[开发日志](index.md) · [试用指南](../../quickstart.md#让-agent-接单) · [决策 E110](../../decisions/resident.md)

Skill 和入会流程明确一次性邀请码无需保密，可直接在对话中提供。成员密钥仍须保密，CLI 的邀请文件权限检查不变。未使用的码仍可被他人抢先使用。

`tests.test_skill` 5 项通过，未访问真实公会。下一步用独立安装的 Skill 和测试码复核对话入会流程。
