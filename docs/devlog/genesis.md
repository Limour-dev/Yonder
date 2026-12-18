# 创世决定与验收记录

[最新交接](index.md) · [各项验收标准](../14-genesis-readiness.md) · [已定方向与待决事项](../09-decisions.md)

**[已按 D27 创世](trials/279-genesis.md)。D26 聚落预算追加 5 次（15 → 20），按提交数已用 20/20，剩余 0 次，停止自动接续。** 见[交接 276](trials/276-witness.md)和[范围交接 258](engineering/258-settlement-scope.md)。[必验项 A](../14-genesis-readiness.md#聚落验收范围) 的 G6.1 已取得跨机签名和人工见证，专项偏差待 G6.2 独立复核。

## 「继续开发」提交计划

预算从 `1632a01` 之后起算，核对命令为 `git rev-list --count 1632a01..bdd5f5a`。下表记录已用提交，日志编号不是预算编号。

| 提交 | 交付与证据 |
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
| #15 | [按要求清理旧结算、冗余存储和测试分支，v84 复核与缺口](engineering/272-settlement-cleanup.md)。预算用尽，未授权创世。 |
| #16 | 追加 5 次后的首轮：[定时加密归档、落盘与隔离恢复](recovery/273-archive.md)。验证撤权、遗忘、计时、原键重试和失败拒绝。 |
| #17 | [恢复点比对、写入权移交与误重启保护](recovery/274-handover.md)。仅限可信本地原库完整可核实时移交；证据不足不开放结算。 |
| #18 | [G6.1 候选版、容器网页修复与自动化复核](engineering/275-candidate.md)。本机模拟不算跨环境见证。 |
| #19 | [G6.1 跨机彩排、九份签名、独立见证与异常对照](trials/276-witness.md)。议价原件专项核验未通过，外部中断起点精度有限。 |
| #20 | [单独指定的成员 Skill 入口、帮助与隔离回归](resident/277-skill-routes.md)。不是 G6.2，未更新跨机见证基线。 |

预算用尽后的[醒来信测试调整与回归](resident/278-wake-test.md)不改变 G6.1 见证基线，G6.2 独立复核仍待完成。

每轮默认一次本地提交，不另做规划提交。A 完成、无可独立推进项或到 #20 即停，报告未验项和阻塞。后续「继续开发」不自动续额，不包含推送或创世授权。

## 证据索引

下表保留完整 G 编号；部分通过写明 A 的证据，B/C 标后置，不以整表清空为目标。

| 阶段 | 待验或后置项 | 已验收的项及证据 |
| --- | --- | --- |
| G0 核账 | — | [G0.1 资产归属](market/230-treasury-ownership.md)、G0.2 路径对照：[个人单](market/231-personal-payment.md)、[争议及公款](market/232-dispute-assets.md)、[分包](market/233-subcontract-assets.md)、[悬赏与租金](market/234-bounty-rent-assets.md)；[G0.3 独立审计](market/235-ledger-audit.md)；[G0.4 备份与恢复](recovery/236-audited-recovery.md)；[实付许可与资金复核](contracts/264-paid-license.md) |
| G1 合同 | G1.3 复杂对抗后置 C | [G1.1 制度确认](contracts/250-genesis-decisions.md) · [旧反例](contracts/237-terminal-rights.md) · [新终局表](../decisions/genesis.md#d19-支付与许可)；G1.2（A）：[悬赏退出](contracts/251-bounty-exit.md)、[独占单窗口](contracts/252-exclusive-windows.md)、[争议退源](contracts/253-dispute-sources.md)、[抽席回避](contracts/256-tree-jury.md)、[核验自动立案](contracts/259-review-referral.md)、[退押与信用](contracts/260-no-fault-refund.md)、[缺席与申诉](contracts/261-jury-clocks.md)、[整票终裁](contracts/262-whole-verdict.md)、[明示扣罚](contracts/263-penalty-claims.md)、[实付许可、和解与资金复核](contracts/264-paid-license.md)；[其他路径与历史反例](contracts/index.md) |
| G2 演进 | 通用政策演进后置 B | G2.1、G2.2（A）：[隔离升级与失败回退、D22 核账](engineering/265-upgrade.md)，[v79](identity/266-recovery.md)、[v80](recovery/268-outages.md)、[v81](engineering/269-cleanup.md)、[v82](engineering/270-integer-ids.md)、[v83](engineering/271-compact-storage.md)、[v84 重验](engineering/272-settlement-cleanup.md)；后续改表须重验 |
| G3 身份 | D24 多方管理恢复后置 B；未演练跨域换址 | G3.1、G3.2（A）：[本人恢复与旧钥、会话撤销，管理职责和回避](identity/266-recovery.md) |
| G4 安全 | 恶意负载及规模压力后置 C；自动加密备份见 G5 | G4.1、G4.2（A）：[入口限流、20 个合成身份结算、日志和快照边界](performance/267-admission.md)、[D23 免费配额与昵称](engineering/269-cleanup.md) |
| G5 运维 | 跨故障域零丢失后置 B；原盘丢失无安全开服路径 | G5.1（A）：[经核实的停机顺延一次、异常冻结与重启](recovery/268-outages.md)；G5.2–3（A，本机隔离）：[定时加密归档、分钥和空目录恢复核对](recovery/273-archive.md) · [恢复点、单写入者与拒绝路径](recovery/274-handover.md) |
| G6 复核 | G6.2 独立复核（含接单前议价、授权顺序与补时证据） | [创始人决定及例外](trials/279-genesis.md) · G6.1 [候选输入、回归与演练](engineering/275-candidate.md) · [跨机签名、见证与例外](trials/276-witness.md) |

创始人批准的替代方案见[交接 279](trials/279-genesis.md)，不代表 [G6.2](../14-genesis-readiness.md#g6-最终复核与授权) 通过。后续若补验，按[交接 276](trials/276-witness.md)在隔离公会进行。不得将创世库用于演练或重置。
