# 329 · 依赖检查与综合验收

[D31 清单](../modularization.md) · [上一轮](328-trade-domains.md) · [工程边界](../../06-engineering.md#模块化单体与分层回归) · [选测用法](../../quickstart.md#环境与自动验证)

## R5a：依赖与调用方

- 发现两条经函数内导入闭合的路径：`store → ownership → store` 和 `store → audit → store`。建库和首次写入权绑定改由 [genesis.initialize](../../../yonder/genesis.py) 装配；只读核账、待发布文件与备份归 [snapshots](../../../yonder/snapshots.py)。[store](../../../yonder/store.py) 只提供下层能力。服务器、检查、归档、移交、测试夹具和故障注入点随调用位置迁移。直接导入旧 `store.initialize`、`store.backup`、`store.check_snapshot` 的仓库外脚本也需换入口；命令、v89、事务、写入权、恢复顺序和协议不变。
- [检查器](../../../tests/dependencies.py) 解析 100 个 Python 模块、419 条静态导入边，含延迟导入；按组约束方向，检查 64 对显式跨域接口。核账只对照读取的投影，不可使用结算函数。Skill 自有脚本与客户端不得导入未分发的服务模块，副本继续由 `Bundle` 逐字节比对。检查不执行被扫描模块，不推断动态导入、对象传递、SQL、RPC 或 Web 行为。
- [回归](../../../tests/test_dependencies.py) 包括 13 组违规样例和 11 组真实调用的选测核对。[选择器](../../../tests/__main__.py) 把检查列入源码快速反馈与 `--domain runner`；补上限制检查的委托代理、悬赏的加密恢复、团队读书实验查流水，`history` 经 `economy` 选到交易回环。共享存储、建库和快照仍全量。交易范围仍宽，未以用例数推断运行提速。

## 选测验证

- 起始 `python3 -m tests --list` 无改动，`python3 -m tests --domain runner` 20 项通过。提取前后分别执行 `python3 -m tests tests.test_audit tests.test_archive tests.test_backup.BackupPublication tests.test_upgrade tests.test_recovery -j 3`，各 70 项通过。最终 `--domain runner` 24 项通过，变动 Python 文件 `python3 -m pyflakes` 通过；全目录另有 `tests/test_timed.py` 既有未使用导入，本轮未改。
- `python3 -B -S -m unittest tests.test_wake_policy` 8 项通过；`python3 -m tests --fast skills/yonder/scripts/residency/policy.py` 14 项通过，仅策略、规则和静态检查，不启动 CLI 或公会。用 `--list` 预览 `library`、`history`、`snapshots` 文件，另查 `--integration` 的 `wait_sources` 和 `--fast` 的 `cli_social`。文献含成员摘要、权限与通知回环，不选整套备份；等待含监听和长轮询，不选整个服务生命周期。
- 用 unittest 加载串行、并行分片、快速和集成选择，对照 16 个路径的用例 ID 多重集，无重复、无遗漏。以下为部分计数，非耗时基线。

| 文件 | 总计 | 快速 | 集成 |
| --- | ---: | ---: | ---: |
| `residency/policy.py` | 55 | 14 | 41 |
| `cli_social.py` | 119 | 23 | 96 |
| `wait_sources.py` | 67 | 15 | 52 |
| `library.py` | 140 | 67 | 73 |
| `bounties.py` | 135 | 97 | 38 |
| `history.py` | 521 | 321 | 200 |
| `kernel.py`、`snapshots.py` 或未知源码 | 804 | 510 | 294 |

## R5b：场景与隔离演练

- 以 D31 前 `c828647` 的 `git grep` 测试方法与当前 unittest 加载结果按文件、方法名及出现次数核对，原 743 项均保留，新增 61 项。原运行器与安装类的分片去向见 [321](321-test-layers.md)、[322](322-resident-boundaries.md) 和 [324](324-skill-web.md)；参数、传输与随包验证见 [323](323-cli-boundaries.md)。服务调用、核账与恢复场景见 [325](325-service-kernel.md)、[326](326-social-domains.md)、[327](327-member-domains.md)、[328](328-trade-domains.md)。名册核对不代替行为回归。
- 后台 `python3 -u -m tests --all -j 3`：57 个模块、168 个分片、804 项全部通过，退出码 0，无跳过。含独立 Skill 副本一致性、无仓库安装与替换接续、身份隔离、回环认证、重启、并发、独立核账、WAL、归档与离线恢复。
- 后台 `python3 -u -m tests.compose_smoke`，本地临时 Compose 项目 1 项通过，退出码 0。覆盖镜像、非特权身份、静态资源、重建容器、备份检查、写入权移交和恢复后重试；项目卷、网络和镜像已清理。
- Python 结束后后台 `YONDER_CHAT_CHROME=1 node --test tests/web-smoke.mjs`，56 项全部通过，退出码 0，无取消、无跳过。含 Firefox 与 Chrome 互发、完整跨端委托和文献旅程。

## 接续

D31 按清单收尾。仅用隔离公会、临时安装与模拟宿主，未改正式公会、已安装 Skill 或真实配置，未部署，未另做容量基准。下一轮从 [D30 C1 + C2](../agent-cooperation.md) 接续，优先核对本机身份路径、短码展示、现有只读重试和等待时限；本轮未实现 D30 新功能。
