# 281 · Skill 与 CLI 的密钥查找顺序

默认身份依次查 `./.yonder/member.key` 和 `~/.yonder/member.key`。切换运行目录可能改变默认身份；`resident` 的宿主配置不随运行目录切换。记忆密钥按[成员目录](../../engineering/skill.md#p1-成员目录与凭证)选择。

隔离测试 `tests.test_memory`、`tests.test_skill`、`tests.test_identity`、`tests.test_resident`、`tests.test_fieldtrial` 共 91 项通过。未跑全量，未连接正式公会。下一步无待办。
