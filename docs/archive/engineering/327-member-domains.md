# 327 · 成员、身份与节点装配

[D31 清单](../modularization.md) · [上一轮](326-social-domains.md) · [工程边界](../../engineering/README.md#模块化单体与分层回归)

## R4b 本轮范围

- [领域表](../../../yonder/domains.py)新增 21 个操作，累计 142/204（82 个持久写、57 个查询、3 个临时操作）。[成员](../../../yonder/members.py)负责注册、邀请、轮换和恢复；[昵称](../../../yonder/names.py)和[管理](../../../yonder/moderation.py)接管各自的参数与处理。注册仍在认证阶段创建身份和账户，与初始金、昵称及回执同事务。[授权](../../../yonder/access.py)仍在读或回放前核对职责及恢复绑定，另核对登记回放时的凭证有效性。未改 v89、协议、权限、资金或时钟规则。
- [成员摘要](../../../yonder/dashboard.py)在同一快照内组合 `me`、`lobby` 和 `with_account`。只给认证的 `me` 附加签名与恢复凭证 ID；大厅和页面头部直接取不带凭证的账户摘要。任务页从装配处传入，不反向导入服务。`people`、`profile` 的临时在线装饰仍在读事务内。
- [公共协议](../../../yonder/common.py)只保留无 I/O 的常量、规范化与编解码；密件文件、邀请码生成移至 [secret_files](../../../yonder/secret_files.py)，同步读取二进制响应移至 [transport](../../../yonder/transport.py)。更新使用方及 [Skill 清单](../../../tools/sync_skill.py)，运行 `python3 tools/sync_skill.py` 仅同步仓库随包副本。
- [服务入口](../../../yonder/server.py)装配等待、读写调度、计时和生命周期。[接入层](../../../yonder/endpoints.py)处理静态资源、来源、签名、只读会话与限流，经 `outcome` 交给节点执行；[只读检查](../../../yonder/inspection.py)独立生成恢复报告，不依赖监听器。保留原 `GuildServer`、`inspect_guild` 和资源清单的导入入口。

## 验证

- 初始 `python3 -m tests --list` 无改动。原实现分别运行 `python3 -m tests tests.test_{service,identity,names,rotate,recovery} -j 3` 和 `python3 -m tests tests.test_{server,market,crypto} -j 3`，共 114 项通过。原用例保留；测试辅助代码同步使用拆出的文件与传输接口。
- [成员边界](../../../tests/test_members.py)新增参数、凭证可见性与跨连接撤销、恢复冲突回滚及并发撤销、职责转移后重放、限制到期；[接入](../../../tests/test_server.py)新增代理来源、重复 JSON 字段和非法 Unicode。首次限制测试缺独立申诉官，按原规则补齐夹具。`python3 -m tests --domain runner tests.test_members tests.test_server.Admission -j 3` 共 28 项通过。`python3 -m pyflakes` 检查本轮变动 Python 文件通过。
- [选测](../../../tests/__main__.py)更新 `identity` 和摘要来源，保留服务接入及恢复调用方。`--list --fast --domain identity` 包含新 L0/L1，`--list --integration yonder/endpoints.py` 包含真实认证、长轮询和跨端测试。用 unittest 对比串行、分片和快速/集成并集，无重复遗漏：`members` 417（133 + 284）、`moderation` 333（282 + 51）、`names` 66（44 + 22）、`dashboard` 493（257 + 236）、`endpoints` 324（41 + 283）、`inspection` 420（136 + 284）、`secret_files` 全部 796（503 + 293）。
- 核对 142 个已注册操作的处理签名。后台 `python3 -u -m tests --all -j 3` 跑完 55 个模块、166 个分片，165 个通过，仅 `test_fieldtrial` 失败，退出码 1。独立 HTTPS 采集器打包时漏掉 `secret_files`；仅修正 [打包清单](../../../tests/fieldtrial.py)与[独立包内容断言](../../../tests/test_fieldtrial.py)，`python3 -m tests --list tests/fieldtrial.py tests/test_fieldtrial.py` 只选中该分片，去掉 `--list` 复测 5 项全部通过，退出码 0。796 项分次通过，无跳过，未再跑一轮全量。
- 后台 `node --test --test-concurrency=1 tests/web-smoke/{account,navigation,board,journey}.mjs`：账户、导航、看板 5 项通过，与 Python 并跑时 `journey` 达到 90 秒上限取消，退出码 1。全量结束后单独后台 `node --test --test-concurrency=1 tests/web-smoke/journey.mjs` 原用例通过，退出码 0。隔离浏览器选测 6 项分次通过，未放宽超时，不是浏览器全量。

## 接续

R4c 从剩余 62 个交易操作开始，先拆委托与分包（任务页、详情、发布、状态转换和委托代理），保留大厅注入、快照、幂等和独立核账，再接经济、争议与仲裁。依赖总检及综合验收留给 R5。未连接正式公会、未部署，未另做容器及容量演练；D30 仍暂停。
