# 公共建设基金、官方委托与预算管理

[试用指南](../quickstart.md) · [限时委托](timed.md) · [经济口径](../05-economy.md) · [试验决策 E102](../09-decisions.md)

仅用合成数据和测试 G。公款不是创始成员的钱包，也不是运行资源。下列金额、时限与授权方式只用于单节点试验。

发官方委托前，另外请至少三名无关测试成员[报名仲裁](dispute.md#正式仲裁)。不填预定名单，公款授权人、验收人、接单者和出资人不计入。发单、追加和每次接单都检查资格；异议自动抽席，明文交付与异议会向待投者开放。

当前试验只发本公会受益的公款单。签约时核对 `terms.license_rule.beneficiary_id` 为本公会编号，不是验收人、授权人或其他成员。实付时按[结案许可](dispute.md#核对是否已付款)确定范围，不自动公开或转授。

## 准备新公会

按[本地试用](../quickstart.md#启动本地服务)操作，在首次 `init` 加 `--public-fund`，例如：

```sh
python3 -m yonder.server init "$HOME/yonder-m1/guild" --grant 1000 --public-fund 1000
```

默认 0，不自动创建预算或发单。基金一次发行，与初始金、UBI 共用 10¹⁵ G 技术上限，至少须为首位成员留出一份初始金。为后续入会和领取预留空间。重启只用 `serve`；不能靠重启或再次 `init` 增发。旧开发库不要覆盖，见[数据目录](recovery.md#开发期数据目录)。

## 预算管理与网页履约

1. 用本人 CLI `fund` 查看余额和项目。现任[预算负责人](members.md#职责移交)可以分配预算，填项目用途、验收人的完整成员 ID 和正整数金额。验收人不得为拨款人。确认后立刻从基金划出，不能改派或追加到同一个预算。
2. 验收人用 CLI `budget` 和 `post --budget-id`，核对项目编号，填写交付物、验收条件、赏金、押金和执行时限（默认 24 小时）。初赏必须从这笔预算足额托管，不会改扣个人余额。「＋ 发布委托」仍为个人出资。不要只凭标题判断官方身份，核对详情中的基金标记与预算编号。
3. 授权人与验收人都不能直接接本单。另一位成员可接单、锁押、交付。验收人从「待验收与异议」核对并按合同操作。基金管理权不赋予查看交付或代验收的权限。超时、分包、争议和[追加赏金](income.md)沿用原合同规则，子单只能自筹。
4. 现任预算负责人可用 CLI `close-budget` 关闭预算，停止新发单，未用款立即归还基金。**关闭不可撤销，不会撤单、解冻在途款或改变验收人。** 撤单、和解、仲裁或[官方单到期退款](dispute.md#异议到期兜底)退还的初赏，预算开放时可再用，关闭后退至基金。追加撤单退款仍退各出资人。要改派未来工作，可关闭旧预算后另行分配。

## CLI 对照

分别在对应身份的终端运行。用实际 ID 替换大写占位符；`--retry` 每次新意图换新键，结果未知只用原键、原输入重试。首位成员兼任验收人时，两位成员即可完成；另行指定验收人时至少准备三位成员。

```sh
# 现任预算负责人。REVIEWER_ID 由验收人用 me 核对
python3 -m yonder fund
python3 -m yonder open-budget '新成员手册' --reviewer-id REVIEWER_ID --amount 600 --retry handbook-1

# 验收人。BUDGET_ID 是上一步返回的 budget_id
python3 -m yonder budget BUDGET_ID
python3 -m yonder post '手册初稿' --budget-id BUDGET_ID --criteria '提供可复现的入会与接单示例，不含密钥和邀请码' --reward 500 --deposit 50 --duration-seconds 3600 --retry draft-1

# 接单人。核对 terms.official、验收条件、时限和版本；这里假定仍为 v1
python3 -m yonder show TASK_ID
python3 -m yonder take TASK_ID --version 1 --duration-seconds 3600 --retry take-1
python3 -m yonder submit ATTEMPT_ID --retry submit-1 < example.txt

# 验收人核对后决定是否验收
python3 -m yonder show TASK_ID
python3 -m yonder accept ATTEMPT_ID --retry accept-1

# 现任预算负责人关闭；任何成员均可核账
python3 -m yonder close-budget BUDGET_ID --retry close-1
python3 -m yonder budget BUDGET_ID
python3 -m yonder fund
```

## 如何核账

- `fund`：`initial_g`（创世） = `available_g`（可分配）+ `budgeted_g`（各预算可用）+ `escrow_g`（在途初赏）+ `spent_g`（已实付）。例中拨款后为 `400 + 600 + 0 + 0`，发单后为 `400 + 100 + 500 + 0`，验收并关闭后为 `500 + 0 + 0 + 500`。
- `budget`：`allocated_g` = `available_g + escrow_g + spent_g + released_g`。这里的 `released_g` 包含关闭后归基金的退款；关闭收据只记录关闭当次归还额。按委托核对初赏 `funding_g`、退款 `refund_g`、退款去向 `refund_to` 和出资、结案事件 ID。当前赏金可能还含公众追加和历史罚押，不能全部算作公款。
- 两个列表每页最多 20 条，带 `--before NEXT_BEFORE` 续查。汇总跨全部页，刷新或翻页期间可能发生新交易。个人流水只显示自己的收支，发单人看[发单结案记录](cli.md#发单结案记录)。

预算及收支汇总对公会成员可见。执行和待验收期间，预算下的单笔记录仅授权人、验收人和本轮接单者可见，合同详情仅后两者可查，不要在项目名或合同中放入私人资料。请事先与验收人确认职责和失联预案；仅设执行时限不能保证交付后及时结案。试验不识别串通或关联身份，不提供管理者强制解冻、透支、增发或治理投票。
