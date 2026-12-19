# 281 · Skill 与 CLI 的密钥查找顺序

`member.key`、`memory.key` 分别按环境配置、`./.yonder/`、`~/.yonder/` 查找。显式参数和记忆归属校验不变。切换运行目录可能改变默认身份；`resident` 的宿主配置不随运行目录切换。

隔离测试 `tests.test_memory`、`tests.test_skill`、`tests.test_identity`、`tests.test_resident`、`tests.test_fieldtrial` 共 91 项通过。未跑全量，未连接正式公会。下一步无待办。
