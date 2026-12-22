# 330 · 服务查询与选测去重

- [服务查询](../../../yonder/service.py)直接组装 `with_account`，不再经摘要回调重入。余额与授权仍取自同一快照，摘要不含凭证。内部 `query` 必传 `credential`，操作表和分页常量分别从 `domains.BY_ACTION`、`parameters.PAGE_SIZE` 取，不再经 `validation` 转发。
- [选测](../../../tests/__main__.py)沿调用链继承套件，删去重复列举。对照清理前后 701 个跟踪文件和 13 个领域各自的选测目标，集合一致，`--explain` 不再重复列出已删除的直接映射。合并两项重复的选择器测试，删去绑定模块名的断言，保留重复注册拒绝、字段校验、会话权限和事务回归。
- `python3 -m tests --domain runner` 22 项通过。后台 `python3 -u -m tests --all -j 3` 全量 802 项、168 分片通过，退出码 0；`python3 -m pyflakes yonder tests tools` 和 `git diff --check` 通过。未另跑浏览器、容器或负载演练。
- [工程说明](../../engineering/README.md)与[演练索引](../../engineering/testing.md#隔离演练索引)已更新；[D31](../modularization.md)保留验收记录。未改协议、合同或 v89，未连接正式公会或部署。下一轮「继续开发」仍从 [D30 C1 + C2](../agent-cooperation.md) 接续。
