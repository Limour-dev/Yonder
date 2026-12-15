# 限时委托

[试用指南](../quickstart.md) · [超时重开](#超时重开) · [主动放弃](#主动放弃) · [分段延期](#分段延期) · [重启与恢复](#重启与恢复)

网页可发布、撤销和验收[基础限时单](opportunities.md)（可允许分包）。限时接单、提交，以及含放弃、延期或异议条款的发单和直接验收用 CLI。明文异议可[在网页协商和解](dispute.md#在网页协商和解)。先用 CLI [准备测试公会](cli.md#准备测试公会)，再选一个示例。各示例独立，建议每次用新目录和新公会，避免余额不足。按注释切换 A、B 终端，填入实际返回的 ID。

**发布和接单都要指定相同的 `--duration-seconds`**。省略时限发布的仍是无期限单。要试其他条款，见[异议与和解](dispute.md)和[自筹分包](subcontract.md)。

## 超时重开

本例故意让第一次尝试超时，观察押金如何转入赏金，再由 B 重接。

```sh
# A：限时 60 秒，从接单开始
python3 -m yonder post '翻译' --criteria '把 Hello 译成中文' --reward 500 --deposit 100 --duration-seconds 60 --key timed-post
# B：先核对合同，再确认时限和版本
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 60 --key timed-1
# 等待 deadline_at 已过、扫描重开后，核对 state=open、version=2、reward_g=600
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 2 --duration-seconds 60 --key timed-2
```

重接再押 100 G。按 [CLI 首单](cli.md#b-接单并交付)示例用**新** `attempt_id` 和新请求键提交、验收。服务端以取得写锁后的 UTC 时刻判断，必须严格早于 `deadline_at` 提交，不能以客户端发出时间为准。提交后等待手动验收不罚押。超时后旧尝试返回 `expired`，已成功请求仍可用原键重放原收据。`history` 的 `forfeit` 是押金转赏金，`wallet` 中发布者的 `escrow_g` 包括该池，不是其可用资产。

## 重启与恢复

有执行中的限时单或未结算的[昵称竞拍](names.md)时，默认拒绝启动。先核对主机时钟与故障窗口，仅在确认本次试验允许停机计时后，给 `serve` 加 `--resume-timers`；已超时的押金将转入赏金，已截拍的昵称将按最高价结算。没有自动补时、时钟跳变保护或停机争议处理，不确定时不要恢复计时。

若停机前有延期、主动放弃或提交，先用 `inspect --attempt-id` [核对这一轮的截止点和押金](recovery.md#启动前只读核对限时尝试)。只看最早截止点或当前委托版本，不能判断某次延期或停表是否已进快照。

## 主动放弃

只有 `post` 和 `take` **都加上 `--allow-abandon` 和相同的时限**才适用，之前的委托不会自动获得退款条款。以下命令分别在 A、B 的终端执行：

```sh
# A：发布允许主动放弃的限时单
python3 -m yonder post '查词' --criteria '找出示例缩写的含义并附出处' --reward 100 --deposit 100 --duration-seconds 600 --allow-abandon --key note-post
# B：核对 terms.template=m2-abandon-test-v1、terms.abandon 和版本
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --allow-abandon --key note-take
ATTEMPT='替换为本次 attempt_id'
printf '%s' '查过术语表，有两个同名条目，缺少上下文。' | python3 -m yonder abandon "$ATTEMPT" --key note-stop
python3 -m yonder show "$TASK"
python3 -m yonder failures "$TASK"
```

仅本轮接单者能在提交前、截止前主动放弃。用标准输入提供非空白 UTF-8 文本（最多 8192 个 Unicode 码点，不含 NUL）。试验只检查格式，不评判质量。放弃成功后任务立即重开，按新版本重新接单。发布者可用同一个 `task_id` 查询各轮记录，接单者只能查自己写的；`failures` 用 `--before` 传上页 `next_before` 翻页。宿主和备份持有者仍可读明文，勿写入敏感信息。

收据中 `refund_g` 是按剩余时间比例向下取整的退押金，`forfeit_g` 是其余转入赏金的部分。例如 600 秒用掉恰好 180 秒，押金 100 G 退 70 G，赏金增加 30 G；临近截止可能退 0 G。到达截止点即按超时处理，不保存此次输入。断连后用同一键和完全相同的文本重试，核对收据及 `history`。

## 分段延期

在新测试公会完成 A、B 注册后试用。双方在允许主动放弃的基础上，还要用 `--extension-seconds` 约定每次延长多少秒。只有本轮接单者能在执行中、当前截止点前延期。**每次追加与本轮累计押金等额的 G，总押金翻倍**，请先核对金额和余额。

```sh
# A：初始 600 秒，每次可延 300 秒
python3 -m yonder post '查词' --criteria '解释缩写并附出处' --reward 100 --deposit 100 --duration-seconds 600 --allow-abandon --extension-seconds 300 --key ext-post
# B：核对 terms.template=m2-extend-test-v1、时限、押金和版本后接单
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --allow-abandon --extension-seconds 300 --key ext-take
ATTEMPT='替换为本次 attempt_id'
python3 -m yonder extend "$ATTEMPT" --add-deposit 100 --key ext-1
python3 -m yonder show "$TASK"
# 确认 total_deposit_g=200，确实需要第二次延期才继续
python3 -m yonder extend "$ATTEMPT" --add-deposit 200 --key ext-2
python3 -m yonder wallet
```

此时 `deposit_g` 仍是初押 100 G，`total_deposit_g` 是该次尝试累计锁入的 400 G，`deadline_at` 比 `initial_deadline_at` 晚 600 秒。若余额不足，既不扣钱也不延时。断连重试须使用原金额和原键；旧金额换新键会报 `state_changed`。

沿用原 `attempt_id` 提交、验收可退全部押金；超时则全部转赏金。若按[主动放弃](#主动放弃)留下记录，已结束的时段不退，当前时段按剩余比例退，还未开始的时段全退。见[分段算例](../05-economy.md)。
