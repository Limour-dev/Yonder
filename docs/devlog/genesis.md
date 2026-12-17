# 创世阻塞清单

[最新交接](index.md) · [各项验收标准](../14-genesis-readiness.md) · [已定方向与待决事项](../09-decisions.md)

**暂停创世。D26 聚落预算：已用 14/15，最多剩 1 次；下一批 #15，核查 G5.2–3 缺口并作 G6 最终复核。** 见[代码交接 271](engineering/271-compact-storage.md)和[范围交接 258](engineering/258-settlement-scope.md)。只做[必验项 A](../14-genesis-readiness.md#聚落验收范围)，不重复评估或扩展对抗研究。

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
| #7 | [实付许可与和解范围](contracts/264-paid-license.md)，跨入口回归、各来源结算与 G0 复核。 |
| #8 | [G2 支持基线、升级回退与经济核对](engineering/265-upgrade.md)，固定初始基金承诺，核验历史不变。 |
| #9 | [G3 本人恢复、撤权、职责移交与回避](identity/266-recovery.md)，v79 重验升级。 |
| #10 | [G4 入口限流、权限与隐私核对、D23 新业务限制](performance/267-admission.md)，合成成员结算与到期扫描。 |
| #11 | [G5.1 停机补时、异常冻结和 v80 升级复验](recovery/268-outages.md)。 |
| #12 | [按要求清理 D23 已停试验和开发结构，v81 升级复验](engineering/269-cleanup.md)。 |
| #13 | [按要求统一整数 ID 和 JSON 十六进制传输，v82 升级复验](engineering/270-integer-ids.md)。 |
| #14 | [按要求压缩枚举、时间和摘要，v83 升级复验](engineering/271-compact-storage.md)。 |
| #15 | 核查 G5.2–3 自动加密备份、密钥分存、唯一写入者与空目录恢复核账；G6 最终复核，列出实测证据、必验缺口和需创始人决定的事项，停止。 |

目标 10～15 次，能提前结束就停。按实际进度调整分配，保留最终复核时间。**A 完成、只剩外部阻塞或已用 15 次时停止**，在最后一批内交接或直接报告，不补第 16 次、不凑数、不推送。后续「继续开发」不自动续额或授权创世。

## 证据索引

下表保留完整 G 编号；部分通过写明 A 的证据，B/C 标后置，不以整表清空为目标。

| 阶段 | 待验或后置项 | 已验收的项及证据 |
| --- | --- | --- |
| G0 核账 | — | [G0.1 资产归属](market/230-treasury-ownership.md)、G0.2 路径对照：[个人单](market/231-personal-payment.md)、[争议及公款](market/232-dispute-assets.md)、[分包](market/233-subcontract-assets.md)、[悬赏与租金](market/234-bounty-rent-assets.md)；[G0.3 独立审计](market/235-ledger-audit.md)；[G0.4 备份与恢复](recovery/236-audited-recovery.md)；[实付许可与资金复核](contracts/264-paid-license.md) |
| G1 合同 | G1.3 复杂对抗后置 C | [G1.1 制度确认](contracts/250-genesis-decisions.md) · [旧反例](contracts/237-terminal-rights.md) · [新终局表](../decisions/genesis.md#d19-支付与许可)；G1.2（A）：[悬赏退出](contracts/251-bounty-exit.md)、[独占单窗口](contracts/252-exclusive-windows.md)、[争议退源](contracts/253-dispute-sources.md)、[抽席回避](contracts/256-tree-jury.md)、[核验自动立案](contracts/259-review-referral.md)、[退押与信用](contracts/260-no-fault-refund.md)、[缺席与申诉](contracts/261-jury-clocks.md)、[整票终裁](contracts/262-whole-verdict.md)、[明示扣罚](contracts/263-penalty-claims.md)、[实付许可、和解与资金复核](contracts/264-paid-license.md)；[其他路径与历史反例](contracts/index.md) |
| G2 演进 | 通用政策演进后置 B | G2.1、G2.2（A）：[隔离升级与失败回退、D22 核账](engineering/265-upgrade.md)，[v79](identity/266-recovery.md)、[v80](recovery/268-outages.md)、[v81](engineering/269-cleanup.md)、[v82](engineering/270-integer-ids.md)、[v83 重验](engineering/271-compact-storage.md)；后续改表须重验 |
| G3 身份 | D24 多方管理恢复后置 B；未演练跨域换址 | G3.1、G3.2（A）：[本人恢复与旧钥、会话撤销，管理职责和回避](identity/266-recovery.md) |
| G4 安全 | 恶意负载及规模压力后置 C；自动加密备份见 G5 | G4.1、G4.2（A）：[入口限流、20 个合成身份结算、日志和快照边界](performance/267-admission.md)、[D23 免费配额与昵称](engineering/269-cleanup.md) |
| G5 运维 | G5.2 持久化与运行、G5.3 空机恢复；跨故障域零丢失后置 B | G5.1（A）：[经核实的停机顺延一次、异常冻结与重启](recovery/268-outages.md) |
| G6 复核 | G6.1 候选版验收、G6.2 提交创世决定 | — |

每轮更新接续项和日志链接。仅把有证据的范围移到右栏，失效则重开。缺决定、环境或见证时标明阻塞，可先做不依赖它的 A 项。未验不写通过。
