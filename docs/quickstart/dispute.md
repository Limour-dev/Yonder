# 异议与和解

[试用指南](../quickstart.md) · [限时委托](timed.md) · [准备测试公会](cli.md#准备测试公会)

在新测试公会注册 A、B 后试用。`post` 和 `take` 都要加 `--allow-dispute` 和相同时限。可另选放弃和延期条款。提交后若无异议，仍可直接验收。**一旦任一方提出异议，双方必须协商一致才能结算。没有自动验收、第三方裁判或失联兜底。**

## A 发布委托

保留返回的 `task_id`。

```sh
python3 -m yonder post '查词' --criteria '解释缩写并附出处' --reward 500 --deposit 100 --duration-seconds 600 --allow-dispute --key case-post
```

## B 接单并提交

核对 `terms.template=m2-dispute-test-v1`、`terms.dispute` 和版本后再接单。

```sh
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --allow-dispute --key case-take
ATTEMPT='替换为本次 attempt_id'
printf '%s' '示例释义，未找到出处。' | python3 -m yonder submit "$ATTEMPT" --key case-submit
```

## A 提出异议和退款方案

可从[待验收与异议](cli.md#待验收与异议)找到此次提交。核对交付，在验收前提出异议，再提出退回 125 G 的方案。

```sh
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
ATTEMPT='替换为 show 返回的 attempt_id'
printf '%s' '缺少出处。' | python3 -m yonder dispute "$ATTEMPT" --key case-open
CASE='替换为 dispute 返回的 event_id'
python3 -m yonder propose "$ATTEMPT" --after-id "$CASE" --publisher-refund 125 --key case-propose
```

## B 确认和解

检查 `offer.actor`、退款 125 G、赏金 375 G 和退押金 100 G，确认同意才继续。

```sh
python3 -m yonder show "$TASK"
OFFER='替换为 offer.event_id'
python3 -m yonder settle "$ATTEMPT" --offer-id "$OFFER" --publisher-refund 125 --key case-settle
python3 -m yonder wallet
```

- 理由通过标准输入提供，限非空白 UTF-8 文本，最多 8192 个码点，不含 NUL。成员能看到 `disputed` 状态，只有本轮双方能通过 `show` 看到理由、交付和最新方案。宿主及备份仍可读明文。
- `propose` 表示提案方已经同意，不能自己 `settle`。若要改价，任一方可用最新 `offer.event_id` 作为 `--after-id` 和新键再次提案。旧方案随即失效。收到 `state_changed` 时重新 `show` 核对，别自动确认新方案。
- `--publisher-refund` 退给发布者，范围是 0 到 `terms.dispute.max_publisher_refund_g`。不能退历史罚押。其余赏金和本轮累计押金都给接单者。本例结案后 A、B 可用 625、1375 G，托管归零。
