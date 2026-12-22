# 254 · G1.2 仲裁自愿报名、签约复核与无候补回避

[合同日志](index.md) · [阻塞清单](../genesis.md) · [D20](../../decisions/genesis.md#d20-判责与复审) · [报名和回避](../../quickstart/dispute.md#正式仲裁)

**G1.2 部分完成，创世仍暂停。** 开发库 v68 用新的隔离目录，旧合同用匹配的代码，不改写旧名单。本轮先收紧可选的预定仲裁，不把预定名单当作独立抽席。

## 行为与证据

- [报名](../../../yonder/arbitration.py)默认关闭。本人通过 `volunteer-jury`、`withdraw-jury` 选择是否允许新约列名；`jury.volunteering` 查本人当前意愿，旧键重试不改变后续选择。报名不授证据读取权。Web、CLI 和 Skill 同步入口。
- 发单与每次接单（含重开）在写锁内检查初审、候补和复审员全员报名，公款授权人不能占该预算的任何席位。有人退出时发现和详情不再提示可接，待接单仍可撤或到期退源。退出不撤销已接尝试的约定。独立审计按事件顺序重建意愿，不拿今天的报名状态核对历史。
- 待投清单可先核对双方 ID，不附交付或异议。无须打开证据即可回避，未约候补也能退席；立即失去证据和投票权。没有候补时留空，不降低多数门槛；当事人仍不能无候补或提前换人。

## 验证

[仲裁](../../../tests/test_arbitration.py)覆盖三类席位、退出与接单竞争、重开、撤单退款、旧收据与无候补退席；[公款](../../../tests/test_fund.py)覆盖授权人回避；[审计](../../../tests/test_audit.py)验证删除候补报名会被检出。待投清单补充双方 ID 后复跑 `python3 -m unittest -q tests.test_arbitration tests.test_audit tests.test_fund tests.test_cli.TwoClients.test_arbitration_replacement_and_appeal_restore tests.test_cli.TwoClients.test_arbitration_full_refund_and_replay_after_restore` 83 项通过。`node --test tests/web-smoke/arbitration.mjs` 3 项通过，含网页报名、退出与未读证据回避。

开发中执行 `python3 -m tests --all -j 4`，70/71 分片通过，唯一失败为 Skill 的 `cases` 帮助页超过 12 个动作。将 `court` 归到委托档案后，`python3 -m unittest -q tests.test_skill` 41 项全部通过。未再跑整套、容器或跨机见证。

## 接续

继续 G1.2：从报名池抽三席，补选和复审也独立抽取；按当次双方、代理、出资与上下游关系回避，不能假定能识别所有关联人。当前无名单仍能发公款单、追加和自动罚押，尚不满足 D20。需在承诺资金前和接单时落实席位不足的限制，保留个人单和自筹子单明示风险的出口。再接 D21 自动立案、未交付判责、整票裁决与实付许可。无异议领款、可选时限、旧计分和停机计时仍是试验路径。
