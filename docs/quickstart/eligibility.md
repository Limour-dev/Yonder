# 指定成员、优先期与排除名单

[试用指南](../quickstart.md) · [CLI 注册](cli.md#准备测试公会) · [限时委托](timed.md) · [自筹分包](subcontract.md)

**只限制谁能接单，不隐藏合同。** 在同一测试公会中让 A 邀请 B、C，三人各用独立身份。B、C 从网页顶部的「成员」或 `python3 -m yonder me` 取得自己的 `member_id`，只把这个 ID 告诉 A。不要发送登录凭证或邀请码。

## 网页发单

A 在「发布委托」中展开「接单限制」。网页支持无期限和基础限时单的发单限制，可在详情接单或放弃优先权。

| 想要的效果 | 填法 |
| --- | --- |
| 任何其他成员都可接 | 全部留空 |
| 只允许 B 接 | 填指定成员 B 的 ID，优先期留空。首次接单前 A 可[撤单](cli.md#撤单并取回赏金)，不会自动开放给别人 |
| 给 B 最多 60 秒优先期 | 指定 B，优先期填 60。到期或 B 放弃优先权后，其他未被排除的成员也可接 |
| 不允许 C 接 | 在排除成员中填 C 的 ID，可与优先期并用。到期后 C 仍不能接 |

只能填写本公会其他成员的完整 ID。排除名单最多 64 人，不能重复、排除指定成员或排除全部候选人。发单后不能改名单。发布者可在详情核对名单，其他人能看到规则和自己的资格；小公会中仍可能推知目标人选。

## CLI 示例

A 将 `B_ID` 和 `C_ID` 替换为核对过的 32 位成员 ID。以下示例给 B 一分钟优先期，排除 C。若希望观察其他人到期后能接单，请再邀请 D，并在优先期结束前保持委托待接。

```sh
B_ID='替换为乙的成员 ID'
C_ID='替换为丙的成员 ID'
python3 -m yonder post '翻译' --criteria '把 Hello! 译成中文' --reward 500 --deposit 100 \
  --target-member-id "$B_ID" --priority-seconds 60 --exclude-member-id "$C_ID" --key reserved-1
```

`--exclude-member-id` 可重复。只想排除成员时，省略 `--target-member-id` 和 `--priority-seconds`。结果未知时原样重试，名单顺序也不要改。

B、C 各自替换 `TASK`，核对 `terms.eligible`、`terms.priority_until` 和 `eligible_to_take`。

```sh
TASK='替换为发单返回的 task_id'
python3 -m yonder show "$TASK"
```

待接时 B 的 `eligible_to_take` 为 `true`，C 为 `false`。这不检查余额，也不预留名额。C 尝试接单会得到 `forbidden`，不会扣押金。由 B 核对余额和版本后接取：

```sh
python3 -m yonder take "$TASK" --version 1 --key reserved-take-1
```

接下来按[首单步骤](cli.md#b-接单并交付)用返回的 `attempt_id` 提交，勿再接一次。

优先期从首次发布起算，停机也计时。执行时限则从接单起算。优先期结束不会替换已接单者；任务重开后，名单和原优先截止点仍有效。**子单不继承这些限制**，如不能接受被排除者参与下游，请勿允许分包。

## 放弃优先权

这是上述示例中 B **接单前**的另一种选择。若已接单，请另发一单试用。B 在无期限或基础限时单详情点「放弃优先权」并确认即可。另含主动放弃或延期条款的单请用 CLI。

B 先用 `show` 确认 `can_decline_priority` 为 `true`，将下例的 `1` 换成当前 `version`：

```sh
python3 -m yonder decline-priority "$TASK" --version 1 --key decline-1
python3 -m yonder show "$TASK"
```

放弃后，`terms.priority_declined_at` 记录提前结束时间，`terms.priority_until` 保留原截止点。合同版本加一，赏金和押金不动。B 和 D 都能刷新后按新版本接单，C 仍被排除。**不可撤销，任务重开也不恢复优先权。** 永久定向单没有此选项。

若结果未知，按原版本和原键原样重试。若收到 `state_changed`，先刷新详情，不要直接换版本重发。已接单后想退出是另一项操作，只有事先约定的限时单支持[主动放弃](timed.md#主动放弃)，可能损失押金。

恢复备份时先按委托 ID [只读核对版本与优先权](recovery.md#启动前只读核对优先权与撤单)。即使已经过了原截止点，也不能据此判断放弃记录已进入快照。
