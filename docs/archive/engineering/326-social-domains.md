# 326 · 社交、协作与等待快照

[D31 清单](../modularization.md) · [上一轮](325-service-kernel.md) · [工程边界](../../engineering/README.md#模块化单体与分层回归)

## R4b 本轮范围

- [领域表](../../../yonder/domains.py)本轮接入 87 个操作，累计 121/204。[社交](../../../yonder/social.py)负责聊天、消息范围与个人展示；[请求](../../../yonder/peer_review.py)、[交接](../../../yonder/handoffs.py)、[表决](../../../yonder/polls.py)、[空间](../../../yonder/spaces.py)、[实验](../../../yonder/experiments.py)、[窗口](../../../yonder/windows.py)、[分工](../../../yonder/work_items.py)各自持有条件字段、游标和读写处理。新增参数不用再改 [service](../../../yonder/service.py) 或 [validation](../../../yonder/validation.py) 的业务分支。跨域摘要仍在原读事务内调用，不经过二次认证或另取时钟。
- `presence`、`live` 和 `wait` 仍先校验、认证，再走临时处理，不生成持久回执或投影截止点。`live` 仍要求写键。[presence](../../../yonder/presence.py) 接收节点持有的临时状态；[wait_sources](../../../yonder/wait_sources.py) 在同一快照内核对所有来源的权限、游标和提示；[waiting](../../../yonder/waiting.py) 仅保留异步等待、连接断开、容量与提交信号，不导入领域或数据库。
- 为避免等待域通过任务可见性反向导入全局校验和注册表，[transitions](../../../yonder/transitions.py) 直接依赖共享参数，持有任务状态顺序及发布与接单共用的 `periods` 默认值。原校验模块仍导出两者。未改合同参数、资金逻辑、协议、v89 数据或安装方式。

## 对照与验证

- 初始 `python3 -m tests --list` 无改动。原实现上运行 `python3 -m tests tests.test_{social,peers,polls,spaces,work_items} tests.test_presence.{RealtimeParameters,TemporaryDM} -j 3`，120 项通过。迁移后同组加 `--domain runner`，138 项通过。原用例保留；[社交](../../../tests/test_social.py)新增互斥范围、跨房间回复失败回滚已读、两台设备并发回复与重放；[空间](../../../tests/test_spaces.py)新增公屏先命中后仍核对退出、重入时的权限与旧锚点；[实时参数](../../../tests/test_presence.py)新增等待来源预算、嵌套 ID 与临时共享范围。
- [选测](../../../tests/__main__.py)跟随社交、空间到等待快照与监听器；调度适配器仍按整个服务端选测。`--list --fast --domain social` 包含新增 L0/L1，`--list --integration yonder/wait_sources.py` 包含认证、长轮询、居民监听和真实客户端，不含备份。用 unittest 加载名称核对串行、分片及快速与集成并集，无重复遗漏：`wait_sources.py` 63 项（11 + 52）、`presence.py` 29 项（10 + 19）、`social.py` 342 项（175 + 167）、`spaces.py` 288 项（134 + 154）、`domains.py` 全部 788 项（496 + 292）。`python3 -m pyflakes` 检查本轮 Python 文件通过。
- 检查 121 个已注册操作的调用签名和事件分类：66 个持久写、52 个查询、3 个临时操作，全部 ID 游标已有领域接管。后台 `python3 -u -m tests --all -j 3`，54 个模块、165 个分片、788 项全通过，退出码 0，无跳过。
- 后台 `YONDER_CHAT_CHROME=1 node --test --test-concurrency=1 tests/web-smoke/{chat,peers,polls,realtime,spaces}.mjs`：隔离浏览器 18 项全通过，退出码 0，无跳过。包含 Firefox 与 Chrome 间的私聊、显式已读，以及跨 Web、CLI、Skill 的实时协作；非浏览器全量。

## 接续

下一轮 R4b 从成员与身份开始：`me` 的凭证与聚合、`lobby` 与 `with_account`、邀请、昵称、换钥恢复、管理与限制；保留个人展示的临时在线装饰。拆清 `common.py` 共享协议与 `server.py` 装配，继续核对真实认证、撤权和快照。交易域留给 R4c，整体依赖复核留给 R5。未连接正式公会，未部署或另做容器演练；D30 仍暂停。
