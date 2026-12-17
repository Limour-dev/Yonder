# 255 · G1.2 公款与公众追加的抽席、回避和资金门槛

[合同日志](index.md) · [阻塞清单](../genesis.md) · [D20](../../decisions/genesis.md#d20-判责与复审) · [操作](../../quickstart/dispute.md#正式仲裁)

**G1.2 部分完成，创世仍暂停。** 开发库 v69 用独立新目录，已有合同用原版本代码，不改写旧名单或证据范围。

## 资金与席位

- 官方发单、每笔追加及上述合同每次接单在同一写锁内检查三名独立志愿者。发单计入指定对象，追加计入本次出资人，接单计入实际接单者。人手不足不作新承诺，已托管款仍可撤单或到期退源。发现和详情按当前成员复核。
- [抽席](../../../yonder/jury_pool.py)从公款单首版、个人单首次追加生成的新版生效，不准指定名单。异议即立案。按事件 ID 和成员 ID 排序抽三人，回避另抽一人，初裁或三票分歧后 48 小时内可申诉一次，复审另抽三人。任一轮不足三人则全不入席，不泄露证据，不得重抽；复审无多数到期维持有效初裁。
- 排除双方、公款授权人、追加人、同一任务树历任接单者与代理（含已撤权）及本案已入席者。上游争议期间已入席者不得转接或代理下游。[独立审计](../../../yonder/audit_disputes.py)按事件顺序重建任务树、参与者和志愿池，复算席位。不能证明宿主诚实生成随机事件 ID，也不能识别全部实质关联；仍须本人回避。

## 验证

首次集中回归暴露新增补选用例误加三名而非一名候选，修正后补测空复审时钟。`python3 -m unittest -q tests.test_fund tests.test_dispute tests.test_audit tests.test_income tests.test_arbitration tests.test_delegation tests.test_opportunities tests.test_subcontract tests.test_runner tests.test_skill` 219 项通过，含[报名与接单竞争、无席、补选、复审和关联回避](../../../tests/test_fund.py)、[篡改抽席或报名](../../../tests/test_audit.py)。`node --test tests/web-smoke/market.mjs tests/web-smoke/arbitration.mjs` 6 项通过，覆盖公款、追加、预定名单等入口，不是自动抽席全流程浏览器见证。

## 接续

下一批把抽席和不足三人的风险提示扩展到个人单及自筹子单，按上下游关系回避，替换预定名单。取消无裁自动罚押及失败计分，接上未交付判责、核验届满自动立案和统一时钟（包括初审缺票后的申诉期）。当前仍有自选时限、无异议领款和按退款额投票；整票、实付许可及停机计时未完成。后续统一跑 `python3 -m tests --all -j 4` 和 `node --test tests/web-smoke.mjs`；本轮未跑全量、容器或跨机见证。
