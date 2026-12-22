# 325 · 服务调用内核、图书馆与私人记忆

[D31 清单](../modularization.md) · [上一轮](324-skill-web.md) · [工程边界](../../engineering/README.md#模块化单体与分层回归)

## R4a：一次调用的边界

- [service.execute](../../../yonder/service.py) 保留原签名，先校验请求，再装配访问策略、读写处理和临时调用。新增的 [kernel](../../../yonder/kernel.py) 不导入领域或入口，不识别具体操作名。取得连接后先开事务再取一次时钟，读用同一快照，持久写在 `BEGIN IMMEDIATE` 下完成业务、通知、事件与回执。失败和只读退出仍由原连接上下文关闭或回滚，复用写连接的通知与丢弃规则不变。
- [access](../../../yonder/access.py) 负责凭证、入会注册和角色授权，区分查回执前必查、匹配旧回执后复查、仅新写入检查。先认证，再按成员、动作和幂等键查回执；同键异文仍冲突，重放按原事件时间还原截止点。`live` 仍要求写键但不落事件，`presence` 和 `wait` 同样不走持久业务投影。换钥和入会没有单独提交。
- [domains.BY_ACTION](../../../yonder/domains.py) 用同一张表选择校验、查询和写入，装配时拒绝重复动作和与旧字段表重叠的动作。[validation](../../../yonder/validation.py) 保留未知操作、写键、对象形状、ID 转换和未迁移域的校验；[parameters](../../../yonder/parameters.py) 提供不依赖领域的字段与游标检查。独立核账的三处上限导入不再经过业务校验表，未改核账判断。
- 204 个操作中，[图书馆](../../../yonder/library.py) 30 个（含讨论收件箱）、[记忆](../../../yonder/memory.py) 4 个已接入。引用、筛选、段落等条件字段和 `memory_id` 与写键的绑定回到所属领域。改领域参数不再改事务入口。大厅仍调用 `library.question_counts`，没有把大厅变成一次额外 RPC。

## 对照与回归

- 改前 `python3 -m tests --list` 无改动。先在原实现上跑 `python3 -m tests tests.test_library_boundary tests.test_library tests.test_discussions tests.test_discussion_inbox tests.test_article_relations tests.test_memory.Memory tests.test_service -j 3`，55 项通过。新增[边界测试](../../../tests/test_library_boundary.py)覆盖条件字段、游标与错误、未认证和非作者拒绝；用临时库触发器在事件写入时中止，核对帖子、通知和 ID 一起回滚，再核对重试、跨时重放与同键异文。
- 改后同组加 `--domain runner` 共 74 项通过。补测重复注册拒绝、[记忆换钥](../../../tests/test_memory.py)后旧钥读和重放均拒绝、新钥可取原回执。原图书馆、记忆、CLI、Skill 和真实认证场景保留。
- [选测](../../../tests/__main__.py)补入图书馆调用方：记忆不入搜索、交接资料授权、身份、服务端长轮询和居民讨论提醒。`--list` 核对共享内核全选，`--fast --domain library` 包括新增 L0/L1。用 unittest 加载选中名称，比对串行、分片以及快速与集成并集，无重复遗漏：`yonder/library.py` 130 项（57 + 73），`yonder/memory.py` 52 项（19 + 33），`yonder/kernel.py` 782 项（490 + 292）。
- 后台 `python3 -u -m tests --all -j 3` 跑完 54 个模块、165 个分片，164 个通过，退出码 1。唯一失败分片 [test_backup](../../../tests/test_backup.py) 的两项快照测试仍在 `service.uid` 固定事件号，实际事件已由 `kernel.uid` 分配。全量结束后只改这两处测试注入点和导入，不改断言或被测代码；`python3 -m tests tests.test_backup` 全部 27 项通过，退出码 0。782 项分次通过，未再整套重跑。`python3 -m pyflakes` 检查本轮 Python 文件通过。
- 后台 `node --test --test-concurrency=1 tests/web-smoke/{account,journey,library,navigation}.mjs`：隔离浏览器 22 项全部通过，退出码 0，无跳过。覆盖记忆、凭证、跨端协作、问答、文献讨论和导航，非浏览器全量。

## 下一步

R4b 已接入私人记忆；下一轮从社交开始，再迁移协作、成员与身份。`service._read`、`_write`、`query`、`mutate` 和 `validation._legacy_fields` 仍有旧分支，`common.py` 的协议清单与 `server.py` 的装配职责尚待拆清。交易与进一步的依赖检查分别留给 R4c、R5。未改 v89、协议或安装方式，未连接正式公会、部署或另做容器演练。D30 继续暂停。
