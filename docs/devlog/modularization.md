# D31 · 模块化单体与分层回归接续清单

[决定 D31](../09-decisions.md) · [目标边界与 L0–L3](../06-engineering.md#模块化单体与分层回归) · [最新交接](index.md) · [起点 320](engineering/320-modularization.md)

## 实施顺序与验收

**已收尾。** R1a 已取消，不做耗时统计或性能基线；其余 R1–R5 均已完成[隔离验收](engineering/329-dependency-checks.md)。[选测用法](../quickstart.md#环境与自动验证)与[长测试操作](../engineering/long-tests.md)继续适用。下次「继续开发」转 [D30](agent-cooperation.md) C1 + C2，不再按本表开工。

| 项 | 交付及最低验证 | 状态与交接 |
| --- | --- | --- |
| R1b 拆分回环测试 | 从 [test_resident](../../tests/test_resident.py) 和 [test_skill](../../tests/test_skill.py) 开始，按职责拆出可独立执行的场景，保留类和模块共享准备。同步调整[测试入口](../../tests/__main__.py)和[选择器测试](../../tests/test_runner.py)，核对串并行用例集合一致、无漏跑重跑，失败、导入错误、跳过和退出码正确传递。 | [321](engineering/321-test-layers.md) 已通过 |
| R1c 分层选测 | 在现有 Git、显式路径、测试名和 `--all` 基础上支持快速、按域、集成和原因预览（`--fast`、`--domain`、`--integration`、`--explain`）。按领域及反向依赖合并去重，测试传递依赖、多文件、增删改名、未分类和共享内核回退。新分类未覆盖时保留原保守范围。 | [321](engineering/321-test-layers.md) 已通过 |
| R2a 运行器决策 | 从 [resident.py](../../skills/yonder/scripts/resident.py) 提取宿主授权、时钟、额度、预约与触发判断。用显式时间和状态测边界、冲突、暂停及重复事件；策略排列组合不启动公会、CLI 或真实等待。 | [322](engineering/322-resident-boundaries.md) 已通过 |
| R2b 运行器适配 | 分开事件位置、监听、Harness 投递和入口编排。保留锁、超时、忙后复核、结果不明不重投、重启与独立安装回环验证，覆盖 [319](resident/319-wake-preflight.md)。同步 [Skill 清单](../../tools/sync_skill.py)和领域选测。 | [322](engineering/322-resident-boundaries.md) 已通过 |
| R3a CLI | 将命令解析、请求构造、展示与传输分开，先社交再覆盖成员、分页与委托。用固定输入输出核对参数、错误、短码与权限提示；保留真实身份路径、传输和跨端验证。不同命令不再无条件选中全部客户端。 | [323](engineering/323-cli-boundaries.md) 已通过 |
| R3b Skill 与 Web | 拆分 `InstalledSkill` 跨域场景，源文件与随包副本归同一依赖；验证随包一致、无仓库安装、入口参数和身份隔离。按领域核对 Web 页面与共享运行时依赖，保留跨页与真实浏览器冒烟。 | [324](engineering/324-skill-web.md) 已通过，浏览器分次验收 |
| R4a 内核与首域 | 从 [service.py](../../yonder/service.py)、[validation.py](../../yonder/validation.py) 提取统一调用边界，先以图书馆贯通领域校验、查询和写入。比对成功、校验失败、越权、重放、回滚和通知。单改领域参数不必编辑公共事务入口。 | [325](engineering/325-service-kernel.md) 已通过，备份分片单独复测 |
| R4b 独立领域 | 依次迁移记忆、社交、协作、成员与身份相关业务分支，拆清 `common.py`、`server.py` 的公共协议与装配职责。用 [GuildTest](../../tests/guild.py) 验证可见性、撤权、未读、并发和时间边界，保留真实认证集成。逐域记录剩余分支。 | [325 记忆](engineering/325-service-kernel.md)、[326 社交与协作](engineering/326-social-domains.md)、[327 成员与节点装配](engineering/327-member-domains.md) 已通过，采集器与浏览器分次复测 |
| R4c 交易领域 | 分开委托与分包、经济、争议与仲裁的规则和调用接口。维持原事务、时钟与独立核账。验证资金守恒及归属、同键异文、竞争、故障回滚、到期、快照和恢复重放；不得改约或拆成异步结算。 | [328 委托、分包与交易结算](engineering/328-trade-domains.md) 已通过 |
| R5a 依赖检查 | 自动检查禁止的反向导入、循环依赖和跨域接口，验证违规样例能被发现。对照真实调用与选测规则，证明局部修改包含必要调用方、不再牵连无关重型套件，未知源码和共享内核仍全量。 | [329](engineering/329-dependency-checks.md) 已通过 |
| R5b 综合验收 | 复核原有场景去向、全量 Python、独立 Skill、浏览器及适用的容器与恢复演练。逐项链接证据，说明风险和限制。完成下方交接切换。 | [329](engineering/329-dependency-checks.md) 已通过 |

## 收尾

- **解耦验收**：纯策略测试不启动公会或 CLI；用 `--list` 核对局部修改只选中相关领域和必要的跨端测试。不得删断言或共享可写状态。
- **交接完成**：[AGENTS.md](../../AGENTS.md)、[路线图](../02-roadmap.md)、[日志首页](index.md)和 [D30 清单](agent-cooperation.md)已切换。下一轮从 D30 **C1 + C2** 接续，随后按原清单做到 K；结束后停止，不自动开启其他专项。
