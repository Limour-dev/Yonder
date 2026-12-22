# 工程入口

[启动隔离公会](../quickstart.md#启动本地服务) · [选测与浏览器验证](testing.md) · [运行长测试](long-tests.md)

## 模块化单体与分层回归

从一次请求看实现。成员端选择身份，服务端核验请求，领域处理具体权利和状态，账本记下资金的来去。想查「谁能做这件事」，先看服务端，而不是页面上有没有按钮。

| 要查的问题 | 从哪里找 |
| --- | --- |
| 共用一个项目，哪个成员在签名？ | [Skill 与成员状态](skill.md) · [身份与邀请](identity.md) · [加密边界](encryption.md) |
| 断线后为什么可以原样重发？ | [服务端](server.md) · [请求内核](../../yonder/kernel.py) · [领域动作表](../../yonder/domains.py) |
| 看过提醒，为什么还有未读？ | [大厅、消息与原件](lobby.md) · [投递与等待](../design/agent-cooperation.md) |
| 哪一轮交付，哪一笔退款？ | [合同](contracts.md) · [履约记录](attempts.md) · [账本](ledger.md) |
| 怎样判断原盘还能否继续写入？ | [恢复边界](recovery.md) · [操作步骤](../quickstart/recovery.md) |

## 按影响范围选测

从 `python3 -m tests --list` 开始。选测器按改动和调用方合并范围，浏览器提示需要另行执行。权限、资金、存储、迁移或影响不明的改动须跑 Python 全量。具体看[影响范围表](../06-engineering.md#按影响范围选测)和[验证命令](testing.md)。
