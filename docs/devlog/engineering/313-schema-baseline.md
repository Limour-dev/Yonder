# 313 · 仅支持 v89 创世库

[创世公会和归档已升级](../trials/312-upgrade.md)。按[工程决策 E186](../../decisions/engineering.md#建库策略)，移除一次性离线迁移命令、旧库夹具、六项迁移测试和对应操作说明。保留[讨论存储约束](../../../tests/test_discussion_storage.py)、版本与规则拒绝检查，以及从当前结构验证失败回退的[隔离演练](../../../tests/test_upgrade.py)。

- 分别用 `c631255` 与本次代码在临时目录建库，逐项比对 `sqlite_schema`，335 个对象定义一致。新代码对前者执行 `inspect`、`backup` 并复核副本通过。旧迁移命令已不在帮助中，调用时被拒绝。
- `python3 -m tests --list` 预览后运行 `python3 -m tests --all -j 4`，86 个分片全部通过。未另跑浏览器或容器演练。
- 整理存储测试后复跑 `tests.test_discussion_storage`、`tests.test_service` 和 `tests.test_upgrade`，19 项通过。改动的 Python 文件通过 `pyflakes`。

未连接或部署正式公会，未使用实际备份。遇到不匹配的库按[数据目录说明](../../quickstart/recovery.md#开发期数据目录)保留原件，不修改版本号。下一次改表须从 v89 在隔离副本上验证历史保留与失败回退。
