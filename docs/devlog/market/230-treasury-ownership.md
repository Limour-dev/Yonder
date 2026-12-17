# 230 · G0.1 个人初赏仅入库时的资产归属

[公共经济日志](index.md) · [接续清单](../genesis.md) · [验收标准](../../14-genesis-readiness.md) · [账本口径](../../engineering/ledger.md)

## 先复现，再修复

按 [229](../engineering/229-genesis-readiness.md) 在两个临时公会用默认福利参数、可控时钟测试。个人初赏 500 G、押金 100 G，无追加与历史罚押。满 72 小时扫描结案，初赏全入库，无 `pay`。两例旧实现都能通过 `assert_ledger`，但 `python3 -m unittest tests.test_income.TreasuryIncome tests.test_income.TreasuryGiving` 均失败。结案后再过 24 小时，`(owned_g, pending_g, giftable_g)` 如下：

| 初始金 | 旧实现 | 修复后实测 |
| --- | --- | --- |
| 3,000 G | (3000, 0, 0) | (2500, 10, 0) |
| 5,200 G | (5200, 0, 200) | (4700, 0, 0) |

`yonder/income.py` 原来用 `pay` 内连接，漏了仅有 `treasury` 的结案。现在从个人钱包的 `fund` 出发，按唯一的 `(kind, reference)` 分别查付款和入库，取一个结案流水序号，在该事件时刻扣初赏减初赏退款。两种流水并存仍只扣一次。不修改历史流水、分配条款、数据库结构或福利参数。

## 验证与边界

- 两例修复后通过。扫描前仍拥有冻结初赏，重复扫描不再结案，结案当时不能领 1 G。次日第一例拒领 11 G、可领 10 G，原键重试不增发；第二例赠予、追加各 1 G 均被拒绝。
- 复用基金、仲裁、和解与撤单场景，对照同时入库与支付追加或历史罚押、恢复后中断回滚、官方预算、部分退、全退、撤单。`python3 -m tests yonder/income.py tests.test_recovery tests.test_cancel`：9 个分片、104 项通过。
- `python3 -m tests --all` 在外层 300 秒超时前 68 个分片通过；余下 `tests.test_skill` 按 `Bundle` 和 `InstalledSkill` 的各方法拆分补跑，41 项通过。两次合计覆盖全部 514 项 Python 测试。未做浏览器、容器或跨机演练。

**接续 G0.2**：先复用 `tests/test_income.py` 的追加与重开验收、`tests/test_dispute.py` 的无异议领款，按资金来源列出事件前后可用、自有冻结、第三方款、未领及可赠额度，核对实际写入、重试、重启和快照恢复。其余路径按验收标准继续。G0.1 不代替独立审计、恢复门禁或合同公平性确认。
