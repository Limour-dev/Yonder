# 264 · G1.2 实付许可与和解范围

[合同日志](index.md) · [聚落接续清单](../genesis.md) · [D19](../../decisions/genesis.md#d19-支付与许可) · [操作与核账](../../quickstart/dispute.md#核对是否已付款)

**D26 #7，已用 7/15，最多剩 8 次。** 开发库 v77 只用新隔离目录；旧库仍用匹配版本，不改库号、不追溯授予许可。创世仍暂停。

## 合同、凭据和边界

- [合同原件](../../../yonder/service.py)写入 `paid-delivery-v1`。个人和分包以本层发布者为受益人；本轮公款试验只支持本公会受益，不默认授权验收人、拨款者或成员个人。真实公款发单仍需逐项确认需求、预算、受益人和验收人。
- [结算](../../../yonder/transitions.py)只在 `pay` 同一事务写 `license`，以实际结案事件和时间生效。手动验收与完整履约终裁授整份交付；和解、部分履约仅授列项。提案与确认均须列出实付项目，顺序也须匹配；全退不得列项。双方可复查，子单不向上游传递。文本范围须人工核对，不能收回已读明文，许可不含公开、买断或转授。
- [独立审计](../../../yonder/audit.py)重建每版条款及实付凭据，[争议重放](../../../yonder/audit_disputes.py)核对最新提案、另一方的有序确认与请求摘要。对[损坏副本](../../../tests/test_audit.py)改受益人、删除许可、扩大范围、篡改提案和提前授予均能检出。

## 隔离验证

- [和解](../../../tests/test_dispute.py)覆盖漏项、增项、换序、全退和并发重试。[追加与历史罚押](../../../tests/test_penalty.py)同池：500 G 初赏、70 G 追加、100 G 罚押，完整履约后任得 670 G；零退款和解只付 500 G，另两笔退源，重试不重付。[部分履约](../../../tests/test_income.py)即使付足初赏也只许可列项。[公款](../../../tests/test_fund.py)及[分包](../../../tests/test_subcontract.py)核对实际受益人、退款和上游隔离。
- [CLI](../../../tests/test_cli.py)跨快照核对确认和重放；[Skill](../../../tests/test_skill.py)在独立客户端核对提案、确认两项并复查许可。`python3 -m tests -j 2 tests.test_skill.Bundle tests.test_skill.InstalledSkill.test_skill_confirms_only_the_listed_settlement_items` 16 项通过；最后复跑仲裁、审计、收入、扣罚、和解、公款及分包 7 个分片，145 项通过。
- `python3 -m tests --all -j 5` 全部 72 个分片通过。`node --test tests/web-smoke.mjs` 31/31 通过，包括[同价换项、旧确认拒绝与丢回执重试](../../../tests/web-smoke/journey/collaboration.mjs)。`git diff --check` 通过。结合前批证据，G1.2 按 A 验收，G1.3 复杂对抗仍后置。

## 接续

#8 按 [G2 必验范围](../../14-genesis-readiness.md#聚落验收范围)选一个支持基线，演练有数据的隔离副本升级、失败回退和重试，核对历史合同、收据、权限、余额及 D22。停机仍计时，未部署、未做跨机见证。
