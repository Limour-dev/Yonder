# 自筹分包

[试用指南](../quickstart.md) · [限时委托](timed.md) · [准备测试公会](cli.md#准备测试公会)

在新测试公会中由 A 分别邀请 B、C，三人各有 1000 G，各用自己的 `YONDER_HOME`。限时主单的 `post` 和 `take` 都要加 `--allow-subcontract`。这只允许接单者用自己的余额发子单，**不转移主单责任，不自动延期，也不授权转发私密内容**。子单标题、标准和父子关联对公会成员可见。

## A 发布主单

```sh
python3 -m yonder post '术语表' --criteria '解释 UTC 并说明用途' --reward 500 --deposit 100 --duration-seconds 1800 --allow-subcontract --key glossary
```

## B 接单并自筹 200 G 发子单

先核对版本、时限和 `terms.subcontract`。

```sh
TASK='替换为主单 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 1800 --allow-subcontract --key glossary-take
PARENT='替换为本轮 take 返回的 attempt_id'
python3 -m yonder post '查缩写' --criteria '写出 UTC 的中文全称' --reward 200 --deposit 50 --parent-attempt-id "$PARENT" --key lookup
```

## C 查找并完成子单

按 B 的父尝试 ID 查看本轮直接子单。这里的子单无期限，失联仍可能永久锁款。

```sh
PARENT='替换为 B 的父尝试 ID'
python3 -m yonder list --parent-attempt-id "$PARENT"
CHILD='替换为子单 task_id'
python3 -m yonder show "$CHILD"
python3 -m yonder take "$CHILD" --version 1 --key lookup-take
WORK='替换为子单 take 返回的 attempt_id'
printf '%s' '协调世界时' | python3 -m yonder submit "$WORK" --key lookup-submit
```

## B 验收子单并提交主单

独立核对子单并支付，再在主单截止前提交自己的交付。

```sh
CHILD='替换为子单 task_id'
python3 -m yonder show "$CHILD"
WORK='替换为子单 show 返回的 attempt_id'
python3 -m yonder accept "$WORK" --key lookup-pay
printf '%s' 'UTC 即协调世界时，可用于跨时区核对截止时间。' | python3 -m yonder submit "$PARENT" --key glossary-submit
```

## A 核对主单并验收

```sh
TASK='替换为主单 task_id'
python3 -m yonder show "$TASK"
PARENT='替换为主单 show 返回的 attempt_id'
python3 -m yonder accept "$PARENT" --key glossary-pay
```

两单都结算后，A、B、C 的 `wallet` 可用分别为 500、1300、1200 G，托管均为零。如果 B 在支付 C 后未及时提交，主单以 600 G 重开，C 仍有 1200 G。已发布的子单不随主单结束而失效。主单重接后须用新的 `attempt_id` 发子单，旧子单仍按旧 ID 查询。

恢复备份前，按[父、子尝试 ID 核对付款和重开](recovery.md#启动前只读核对分包)。子单已结案不代表父单已停表。
