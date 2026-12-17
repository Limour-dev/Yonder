# 263 · G1.2 明示扣罚与未交付立案

[合同日志](index.md) · [聚落接续清单](../genesis.md) · [D19–D21](../../decisions/genesis.md#d20-判责与复审) · [操作说明](../../quickstart/timed.md#未交付扣罚)

**D26 #6，已用 6/15，最多剩 9 次。G1.2 部分完成，创世仍暂停。** 开发库 v76 只用新隔离目录；旧库仍用匹配版本，不改库号或追溯改约。

## 条款和资金

- 默认无扣罚。双方在 `post`、`take` 明示 `penalty: true` 才适用 `adjudicated_v1`；两次签约都检查回避后的独立志愿者。Web、CLI 和 Skill 同步。自愿池不保证日后到席。
- [执行结束](../../../yonder/transitions.py)时按放弃受理时刻或最后执行截止立案，赏金和押金继续托管。底层 `submitted` 为停表状态，外显 `disputed`，不写交付记录。裁判只见本案时间、各段实押与上限、系统事由和适用的申诉依据，不开放失败笔记。`missing` 整票只裁责任与扣额，不分初赏或许可，不接受交付和解。
- [初审与复审](../../../yonder/arbitration.py)共用原时钟。有效终裁违约按尝试记一次，不能重开也保留责任。能重开才将有效扣额转入赏金，重开窗口从终裁生效或无裁到期起算，不从迟扫时重新计时。撤单退源；本人重接成功用 `forfeit_refund` 单独返还其本人罚押，不重复算报酬。[独立核账](../../../yonder/audit_execution.py)用已用时长向上取整重算上限，核对签约摘要、每轮投票、终局与流水。

## 隔离验证

- [未交付回归](../../../tests/test_penalty.py)：签约门槛、缺席、申诉改判、重试与并发扫描。三段押金 100/100/200 G，第二段走过 1 秒另 1 微秒时放弃，上限 100/4/0 G。终裁扣 104 G，重接成功退 104 G，另付报酬 500 G。另一单由后任实收 500 G 初赏、70 G 追加与 100 G 罚押。另验重开撤单、不能重开全退仍记违约。
- [损坏副本](../../../tests/test_audit.py)改大上限、篡改实际退扣比例或删除重开条款均检出。[浏览器](../../../tests/web-smoke/arbitration.mjs)核对双签、放弃、待投席位不见失败笔记、Web 与 CLI 同票。
- `python3 -m tests --all -j 5` 首轮 72 分片中 69 通过。普通验收记录漏取结案事件，影响实收展示，不影响账本；Skill 的退押说明也需区分默认条款和明示送裁。修正后 `python3 -m tests -j 3 tests.test_skill tests.test_backup tests.test_attempts` 复跑三个失败分片，88 项通过。另跑 `attempts`、`arbitration`、`penalty`、`audit`、`income` 及 `skill.Bundle` 共 125 项通过。
- `node --test tests/web-smoke.mjs` 首轮 30/31 通过。验收确认框恢复明确的退还押金文案，另列本人罚押；`node --test tests/web-smoke/journey.mjs` 复跑通过。`git diff --check` 通过。

## 接续

#7 按 D19 补实付许可凭据、官方受益人、和解授权范围与逐项确认；复核多来源（含判责转入的历史罚押）、公款和分包退出，回归 Web、CLI、Skill 与 G0。未部署，未做跨机见证，停机仍计时。