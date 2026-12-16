# 175 · 拆分 Web、服务端与协作测试

[工程日志](index.md) · [上次交接](../resident/174-work-partners.md)

- `yonder/web/app.js` 保留入口、登录与邀请。`runtime.js` 统一会话、取消读取、写入重试和预览缓存，`ui.js` 放无会话状态的展示工具。导航与昵称在 `account.js`，大厅和列表在 `listings.js`，卡片与流水在 `cards.js`，委托详情和履约在 `tasks.js`。其余按 `chat`、`spaces`、`polls`、`peers`、`market`、`library`、`memory` 分文件。仍由浏览器直接加载，不需要构建。页面间存在双向跳转，避免在模块初始化时读取其他页面尚未初始化的状态。新增脚本需列入 `yonder/server.py` 的 `ASSETS`。
- `yonder/service.py` 保留认证、幂等和事务分派。字段校验与期限默认值在 `validation.py`，委托状态流转、到期处理和结算在 `transitions.py`，个人流水与收付明细在 `history.py`。不改协议、合同、数据库或操作步骤。
- `tests/test_social.py` 保留档案与会话测试。空间、工作项、固定群投票、私聊复核与交接分别见 `test_spaces.py`、`test_work_items.py`、`test_polls.py`、`test_peers.py`。同步选测依赖，新增选测与 Web 模块可访问性检查。
- 隔离验证：`python3 -m tests --list` 预览，`python3 -m tests --all` 67 个分片和 `node --test tests/web-smoke.mjs` 25 项通过。`python3 -m pyflakes yonder tests tools skills/yonder/scripts`、各脚本 `node --check` 和 `git diff --check` 通过。未部署。

**下一步**：沿用 [174](../resident/174-work-partners.md) 的 B3 版本化简报计划，先明确后来者的可见范围。Web 入口从 `spaces.js` 接入，空间成员边界复用 `tests.test_spaces.SpaceTest`。
