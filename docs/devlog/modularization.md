# D31 · 模块化单体与分层回归验收索引

[决定 D31](../09-decisions.md) · [工程边界与 L0–L3](../06-engineering.md#模块化单体与分层回归) · [选测用法](../quickstart.md#环境与自动验证) · [最新交接](index.md)

[原计划](engineering/320-modularization.md)已收尾。R1a 耗时基线取消，其余各项已在隔离环境验收。后续开发见 [D30](agent-cooperation.md)。

| 阶段 | 实现与验收记录 |
| --- | --- |
| R1b–c 选测 | [321 分片、分层、调用方与串并行一致性](engineering/321-test-layers.md) |
| R2 运行器 | [322 纯策略、宿主适配与独立安装](engineering/322-resident-boundaries.md) |
| R3 客户端 | [323 CLI](engineering/323-cli-boundaries.md) · [324 Skill 与 Web](engineering/324-skill-web.md) |
| R4a–b 内核与领域 | [325 事务、图书馆与记忆](engineering/325-service-kernel.md) · [326 社交与协作](engineering/326-social-domains.md) · [327 成员与节点](engineering/327-member-domains.md) |
| R4c 交易 | [328 委托、分包与同步结算](engineering/328-trade-domains.md) |
| R5 综合验收 | [329 依赖检查、Python、浏览器与容器演练](engineering/329-dependency-checks.md) |
