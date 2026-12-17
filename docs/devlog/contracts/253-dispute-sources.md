# 253 · G1.2 争议按来源结算与复审维持初裁

[合同日志](index.md) · [阻塞清单](../genesis.md) · [D19–D21](../../decisions/genesis.md) · [操作说明](../../quickstart/dispute.md)

**G1.2 部分完成，创世仍暂停。** 开发库 v67 在新隔离目录试验，旧库仍用匹配代码，不追溯改约。`dispute-sources-v1` 只覆盖已有异议的资金分配，不是完整创世合同。

## 变化

- [结算](../../../yonder/transitions.py)：没有和解和有效裁决时，初赏退钱包或预算，预算关闭退基金。和解即使退 0 G 也只分配初赏。当前试验金额票把退 0 G 明示为完整履约，只有该终局多数可在争议中支付全池；有退款的裁决、所有和解和无裁退出均按原事件退追加、按原尝试退历史罚押。本轮押金全退。预览及收据的 `extras_refund_g` 为两类退源合计，无则省略；`outcomes` 的追加和历史罚押仍是原池构成，不代表实付。
- [计时投影](../../../yonder/schema.sql)在申诉后保留初裁金额（含零）并切换时钟。复审多数立即替代，缺票或分裂则到期执行有效初裁。双方可查 `arbitration.upheld_initial`，不因此披露复审少数票。两轮皆无多数才按无裁退出。和解仍可先于裁决结算。
- [仲裁重放](../../../yonder/audit_disputes.py)分轮核对席位、票与有效裁决依据，[账本重放](../../../yonder/audit.py)另按原始资金逐笔核对退源、实付及退款上限。同步 Web、CLI、Skill 和合同原件。

## 验证

- [同一快照三种结案](../../../tests/test_arbitration.py)：500 G 初赏、100 G 历史罚押，零退款和解实付 500 G，完整履约裁决付 600 G，裁决退款 125 G 则付 375 G。覆盖复审缺票、分裂、改判、并发迟投与双扫描；[官方单](../../../tests/test_fund.py)覆盖预算关闭、501 G 公款和无人投票的复审；[损坏副本](../../../tests/test_audit.py)验证退款错户及收据金额异常会被拒绝。
- `python3 -m tests --all -j 4` 开发中运行，64/71 分片通过。更新旧分配断言并修正赠予上限测试使用的追加版次后，复跑全部 7 个失败分片及公款、审计：`python3 -m unittest -q tests.test_arbitration tests.test_attempts tests.test_backup tests.test_cli.TwoClients.test_fallback_cli_duration_and_restart_guard_without_panel tests.test_dispute tests.test_income tests.test_subcontract tests.test_fund tests.test_audit`，178 项通过。`node --test tests/web-smoke/arbitration.mjs` 3 项通过。未再跑整套、容器或跨机见证。

## 接续

继续 G1.2，先落实独立自愿席位、回避和人手不足时的签约限制，再接核验超时自动送裁与未交付判责。现有可选预定名单、可自定时限、自动罚押及旧计分、无异议领款仍是试验路径；未提出异议仍可能长期锁款。金额票和和解尚不能表达逐项许可、责任与扣额，不能把收据或可读交付当作已获授权。停机仍计时。跨模块复验用 `python3 -m tests --all -j 4`，浏览器另跑。
