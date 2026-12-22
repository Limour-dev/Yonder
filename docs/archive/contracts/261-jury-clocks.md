# 261 · G1.2 初审未决与申诉时钟

[合同日志](index.md) · [聚落接续清单](../genesis.md) · [D20–D21](../../decisions/genesis.md#d20-判责与复审) · [申诉操作](../../quickstart/dispute.md#补选与申诉)

**D26 #4，已用 4/15，最多剩 11 次。G1.2 部分完成，创世仍暂停。** 开发库 v74 只在新隔离目录试用。旧开发库用匹配版本，不改库号或追溯改约。

## 交付争议的时钟

- 初审和复审每轮默认、最多 72 小时，双方可签更短的 `fallback_seconds`。以前缺席、缺票会在初审截止直接退款，提前三票分歧有时又会延迟退出。现在初审结果或期满未决起统一留 48 小时申诉，双方合计一次，复审从申诉受理起另算。复审无多数则维持有效初裁；两轮均无多数、未和解则退源。迟扫不顺延，提交后最晚 11 天到结算点。
- [立案收据](../../../yonder/transitions.py)分别固定 `initial_until` 和未决时的 `release_at`。到期未决按立案编号[直接申诉](../../../yonder/arbitration.py)，不造票、不靠扫描另发决定。初审到点即关闭待投席位，不公开零散票面。同步 Web、CLI、Skill、[恢复检查](../../quickstart/recovery.md)和[独立重放](../../../yonder/audit_disputes.py)。

## 验证

- [仲裁](../../../tests/test_arbitration.py)：缺票、空席、提前分歧、截止微秒边界、双方并发申诉、恢复后独立复审与迟扫。核对席位权限、托管、信用和不重复支付。[异议](../../../tests/test_dispute.py)和[公款](../../../tests/test_fund.py)复核和解竞争、福利计时、追加和关闭预算退源。
- [独立审计](../../../tests/test_audit.py)拒绝改动两段截止、越期投票和过早申诉。[浏览器](../../../tests/web-smoke/arbitration.mjs)从空席初审进入未决申诉，复审仍无席到期退款。
- `python3 -m tests --all -j 5` 首轮 71 分片中 69 通过，收入和分包两组还按旧截止点断言。改为核对申诉期内继续托管及期满退款，复跑 `tests.test_income`、`tests.test_audit`（含新增反例）、`tests.test_subcontract` 共 83 项通过。
- `node --test tests/web-smoke.mjs` 30/30 通过，`git diff --check` 通过。

## 接续

#5 依 [D20](../../decisions/genesis.md#d20-判责与复审) 实现整票判责。当前仍按退款同额计票，不据此认定违约。履约范围、实付、许可项目、责任和扣额必须整票一致。按 [260](260-no-fault-refund.md#接续) 接入明示扣罚、未交付立案、有效终裁才扣押和记责；不能重开时仍须退押。复用本轮时钟，未交付不走核验期。实付许可、和解范围和停机补时仍待验；目前停机计时。未做部署或跨机见证。
