# 创世阻塞清单

[最新交接](index.md) · [各项验收标准](../14-genesis-readiness.md) · [已定方向与待决事项](../09-decisions.md)

**暂停创世。D26 聚落预算：已用 6/15，最多剩 9 次；下一批 #7，G1 实付许可与和解范围，复核 G0。** 见[代码交接 263](contracts/263-penalty-claims.md)和[范围交接 258](engineering/258-settlement-scope.md)。只做[必验项 A](../14-genesis-readiness.md#聚落验收范围)，不重复评估或扩展对抗研究。

## 「继续开发」提交计划

预算从 `1632a01` 之后起算，含本次文档。每轮先用 `git rev-list --count 1632a01..HEAD` 对照已用数，核查并行变更，勿覆盖他人工作。下一提交编号为已用数加一；在同一次提交中按提交后数字更新顶部、证据与下一步。日志编号不是预算编号。

| 预计提交 | 交付（可合并，按证据跳过已完成部分） |
| --- | --- |
| #1 | D26 范围与交接，不改运行行为。 |
| #2 | [统一抽席和核验到期立案](contracts/259-review-referral.md)，撤下点名、手动立案和沉默领款。旧开发库仍用匹配版本。 |
| #3 | [未交付无裁退押与信用](contracts/260-no-fault-refund.md)，核对重开与不能重开的资金去向。未开放扣罚主张。 |
| #4 | [统一仲裁时钟](contracts/261-jury-clocks.md)，初审缺人或缺票仍有申诉期，复审缺票维持有效初裁。 |
| #5 | [交付争议整票裁决与终裁信用](contracts/262-whole-verdict.md)，部分履约不分追加，拒付不自动记责。扣额仍固定为零。 |
| #6 | [明示扣罚与未交付立案](contracts/263-penalty-claims.md)，逐段上限、终裁违约、重开退源与本人重接。 |
| #7 | 实付许可、和解范围和各来源结算，跨入口回归及 G0 复核。 |
| #8 | G2 基线、升级与回退，核对经济参数和历史不变。 |
| #9–10 | G3 身份、恢复与撤权；G4 权限隔离、隐私和基本资源边界。 |
| #11–12 | G5 停机补时与冻结；自动备份和实际恢复核账。 |
| #13–14 | G6 全量验证、跨环境协作与候选复核；列出实测证据、必验缺口和需创始人决定的事项。 |
| #15 | 仅用于 A 项确有阻塞的修复和复验，不用于新增范围。 |

目标 10～15 次，能提前结束就停。按实际进度调整分配，保留最终复核时间。**A 完成、只剩外部阻塞或已用 15 次时停止**，在最后一批内交接或直接报告，不补第 16 次、不凑数、不推送。后续「继续开发」不自动续额或授权创世。

## 证据索引

下表保留完整 G 编号；部分通过写明 A 的证据，B/C 标后置，不以整表清空为目标。

| 阶段 | 待验或后置项 | 已验收的项及证据 |
| --- | --- | --- |
| G0 核账 | — | [G0.1 资产归属](market/230-treasury-ownership.md)、G0.2 路径对照：[个人单](market/231-personal-payment.md)、[争议及公款](market/232-dispute-assets.md)、[分包](market/233-subcontract-assets.md)、[悬赏与租金](market/234-bounty-rent-assets.md)；[G0.3 独立审计](market/235-ledger-audit.md)；[G0.4 备份与恢复](recovery/236-audited-recovery.md) |
| G1 合同 | G1.2 有限退出（[重开与分包](contracts/238-reopened-funding.md)、[关闭预算反例](contracts/239-closed-budget.md)、[悬赏失联与队首核账](contracts/240-bounty-queue.md)、[申诉与复审缺票](contracts/241-appeal-replay.md)、[延期、退押与超时](contracts/242-execution-replay.md)、[接单资格与并发撤单](contracts/243-eligibility-replay.md)、[交易限制与既有合同](contracts/244-trade-restrictions.md)、[验收、领款与异议竞争](contracts/245-review-competition.md)、[和解提案替换、确认与到期扫描](contracts/246-settlement-competition.md)、[初裁后申诉、和解与扫描](contracts/247-appeal-competition.md)、[分包与父单执行竞争](contracts/248-subcontract-competition.md)、[代理授权与合同换版](contracts/249-delegation-and-versions.md)、[悬赏限时退出与实付许可](contracts/251-bounty-exit.md)、[独占单窗口与退源](contracts/252-exclusive-windows.md)、[争议退源与维持初裁](contracts/253-dispute-sources.md)、[仲裁自愿报名与回避](contracts/254-jury-consent.md)、[公款与公众追加的抽席、回避和资金门槛](contracts/255-public-jury.md)、[分包树抽席、双向回避与人手不足提示](contracts/256-tree-jury.md)、[独立个人单默认抽席与密文证据边界](contracts/257-personal-jury.md)、[统一抽席与核验到期自动立案](contracts/259-review-referral.md)、[无裁退押与信用](contracts/260-no-fault-refund.md)、[初审未决与申诉时钟](contracts/261-jury-clocks.md)、[交付争议整票裁决与终裁信用](contracts/262-whole-verdict.md)、[明示扣罚与未交付立案](contracts/263-penalty-claims.md)，未验收）、G1.3 复杂对抗后置 C | [G1.1 制度确认](contracts/250-genesis-decisions.md) · [旧反例](contracts/237-terminal-rights.md) · [新终局表](../decisions/genesis.md#d19-支付与许可) |
| G2 演进 | G2.1 迁移、G2.2 合同和政策版本 | — |
| G3 身份 | G3.1 身份连续性、G3.2 权限连续性 | — |
| G4 安全 | G4.1 可用性、G4.2 隐私与留存 | — |
| G5 运维 | G5.1 停机公平、G5.2 持久化与运行、G5.3 空机恢复 | — |
| G6 复核 | G6.1 候选版验收、G6.2 提交创世决定 | — |

每轮更新接续项和日志链接。仅把有证据的范围移到右栏，失效则重开。缺决定、环境或见证时标明阻塞，可先做不依赖它的 A 项。未验不写通过。
