# 限时委托

[试用指南](../quickstart.md) · [超时重开](#超时重开) · [主动放弃](#主动放弃) · [分段延期](#分段延期) · [重启与恢复](#重启与恢复)

## 在网页做一单

用两个浏览器分别作为 A 和 B [加入本地测试公会](../quickstart.md#webui-和-skill)，只用测试 G。

1. **A 发布**。标题「查词」，要求「解释缩写 UTC 并附出处」，赏金 500 G、押金 100 G。填执行时限 600 秒。核对条款再发布。也可另选[允许自筹分包](subcontract.md#在网页组队分包)。
2. **B 接单**。从大厅打开详情，核对版本、金额、时限、分包和异议条款。勾选同意本版条款，再点「锁定押金并接单」确认。**接单即计时，个人离线照计，核实停机顺延。本例无扣罚条款，超时全退押，不记违约。**
3. **B 提交**。查看「执行截止」的 UTC 时间，在本轮尝试中提交明文。服务端须在截止前受理，以「执行已停表」为准。超时后到「履约记录」核对退押；刷新详情会清除旧轮草稿，重接须重新同意并交押金。
4. **A 回来验收**。从「待验收与异议」打开交付。满足要求就核对尝试 ID 和金额，点「验收并付款」。如果缺少出处，可改为[提出异议并协商](dispute.md#在网页协商和解)。两种操作只有先成功的生效，提示状态变化时请刷新详情。

## 在网页主动放弃

1. **A 另发限时单**。沿用上例的 600 秒、赏金 500 G、押金 100 G。B 核对退罚规则和记录可见范围，同意本版条款后接单。
2. **B 无法交付**。在提交前展开「无法交付？主动放弃本轮」，填入「查过术语表，有两个同名条目，缺少上下文。」核对尝试 ID、押金和截止点，点「留存经验并放弃本轮」并确认。**不可撤销，已发出的子单仍须独立结算。** 如果服务端到截止点才受理，按超时处理并退押，不保存这次经验。
3. **B 核账**。本轮退 100 G、罚 0 G，重开赏金仍为 500 G。也可在「履约记录」核对。结果未知时保留当前页原样重试；若上次未生效，计时仍继续。
4. **双方回看**。A 从发单清单、B 从履约记录找到委托编号，各用本人 CLI `failures TASK_ID` 查询。按尝试 ID 和收据辨别各轮。A 可看本单所有记录，B 只能看自己写的，后任不会继承。节点和备份可读明文；要公开分享须[另行整理并授权](library.md)。疑似密文用 [CLI 解密](encryption.md)。

首发待接 14 天，放弃或超时从尝试结束时起重开最多 7 天。首发、重开均可在 `terms.open_until` 前撤单；接单还须能在 `terms.execution_until` 前或恰好当时完成整段工期。换版不延长这两个截止点。待接到期按来源退清，历史罚押退原接单者。若执行结束时或迟扫时已不能重开，本轮也全退，`state` 为 `cancelled`。

## 在网页分段延期

1. **A 发布**。执行时限填 600 秒、押金填 100 G，默认每次延长 600 秒。要另约每段时长，请改用 CLI `post --extension-seconds 秒数`。**每轮含延期最多 7 天，执行最晚到首发后 30 天**。不提供 `next_extension` 时不能延期。
2. **B 接单后需要更多时间**。在「核对当前工作」或「履约记录」打开委托，核对本轮尝试、当前截止和可用余额。点「追加押金并延期」，确认追加 100 G，累计 200 G，截止点后移 600 秒。新时段从上一个截止点算起，不是从点击时算起。**须在提交前、当前截止前由服务端受理。**
3. **B 核对收据**。每次只延一段。再次延期须另行确认追加 200 G，累计 400 G。余额不足时不扣款、不延时。若其他设备已延期，旧金额会被拒绝，点「刷新详情」重新核对。结果未知时只用「原样重试」；收据对应那一次延期，详情可能已有新进展。
4. **双方核账**。若只延一次，本轮累计押金 200 G。按新截止点提交并验收、主动放弃或执行超时都退 200 G；只有验收付款才获得本例的赏金。见 [CLI 操作](#分段延期)。

## 用 CLI 试用

先[准备测试公会](cli.md#准备测试公会)，再选一个示例。各示例独立，建议每次用新目录和新公会，避免余额不足。按注释切换 A、B 终端，填入实际返回的 ID。

**发布和接单的时限必须一致**。`--duration-seconds` 默认 86400，`--extension-seconds` 默认等于本单执行时限，`--review-seconds` 和 `--fallback-seconds` 分别约定核验和每轮仲裁的时限，默认且最多各 259200 秒。以上均可改为正整数秒，不能关闭。初审结果或期满未决后固定留 48 小时申诉。见[异议与和解](dispute.md)和[自筹分包](subcontract.md)。

## 未交付扣罚

默认没有扣罚。若双方愿意承担此风险，发布者用本人 CLI `post` 加 `--penalty`。接单者在网页核对后勾选同意，或用 CLI `take` 同样加 `--penalty`。检查 `show TASK_ID` 的 `terms.penalty` 为 `true`。发布及每次接单均须有三名回避后的独立志愿者，不保证届时到席。

1. 放弃按受理时刻、超时按执行截止立案，押金和赏金仍托管。双方从 `reviews` / `deliveries` 进入详情，待投席位从 `jury` 进入。无交付，不走验收或和解，不开放失败笔记给裁判。
2. 核对 `penalty_claim.segments`。放弃时每段上限为实押减去按未用时长比例向下取整的退款；未开始段全退。超时上限为累计押金。独立判断，不因超时自动认定违约。例如认定违约并拟扣 20 G 时，确认不超过 `cap_g` 后用 `python3 -m yonder vote ATTEMPT_ID --case-id CASE_ID --performance missing --publisher-refund 0 --liability breach --deduction 20 --key VOTE_KEY < reason.txt`。不判违约用 `--liability none --deduction 0`。初赏退款填零表示此票不处分赏金，不付赏、不授权。
3. 沿用[整票多数与申诉](dispute.md#正式仲裁)。无有效裁决不记责，全退押。终裁违约只记一次，能重开才将裁定扣额转入赏金，余额退押。重开窗口从裁决生效或无裁到期时算，迟扫不顺延。不能重开则本轮全退押，赏金按来源退清，保留已裁责任。
4. 接单人用 `attempt ATTEMPT_ID` 核对退押与实扣。重开后撤单、无人接到期或后任未获完整履约付款时，历史罚押按原尝试退回。本人重接成功，自己的罚押用 `forfeit_refund` 单独退回，不计入 `pay` 报酬。

## 超时重开

本例故意让第一次尝试超时，观察退押和重开，再由 B 重接。

```sh
# A：限时 60 秒，从接单开始
python3 -m yonder post '翻译' --criteria '把 Hello 译成中文' --reward 500 --deposit 100 --duration-seconds 60 --key timed-post
# B：先核对合同，再确认时限和版本
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 60 --key timed-1
# 等待 deadline_at 已过、扫描重开后，核对 state=open、version=2、reward_g=500
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 2 --duration-seconds 60 --key timed-2
```

重接再押 100 G。按 [CLI 首单](cli.md#b-接单并交付)示例用**新** `attempt_id` 和新请求键提交、验收。服务端以取得写锁后的 UTC 时刻判断，必须严格早于 `deadline_at` 提交，不能以客户端发出时间为准。提交后等待手动验收不罚押。超时后旧尝试返回 `expired`，已成功请求仍可用原键重放原收据。B 在 `history` 可见押金 `return`；A 的 `escrow_g` 仍是 500 G。

## 重启与恢复

有待接或执行中的委托、待验收交付、未结异议或在途[开放悬赏](market.md#开放悬赏)时，默认拒绝启动。**单用 `--resume-timers` 也不启动。**

1. 隔离恢复目录并停掉旧写入者。用 [inspect](recovery.md) 与独立记录核对最新写入、资金、撤权、遗忘和 `outages`。核对独立 UTC 时源和服务中断记录。不能用末笔写入、备份时刻或个人掉线时刻猜测停机起点。不能证明则保持隔离。
2. 确认无误才为本次 `serve` 追加 `--resume-timers --outage-start "$START"`。`START` 填已核实的 UTC 中断起点，格式为 `YYYY-MM-DDTHH:MM:SS.sss+00:00`，不得早于 `outages.clock_floor`。不要写入默认启动配置。终点为首扫取得写锁后的服务端取时，不是人工填写的预计时间。补时与首扫一起提交，再接收请求。若结果不明，先复查 `last_resumed_at`、`intervals` 与累计 `compensated_ms`。已提交的区间不能重补；确认尚未恢复服务时只补未覆盖的连续尾段。
3. 首发、重开、优先期、执行及总窗、核验、异议、仲裁、申诉和悬赏按核实中断时长顺延；中断起点已经到期的不复活。成员重查 `show`、`bounty`，原键重放仍为原收据。个人离线、福利累积、代理授权、限制和昵称租期按真实时间。时钟异常停写后先查原因，不能直接重启绕过。

核对 `inspect` 的 `reviews`、`arbitration_timers` 和双方留存的收据。核验到期未验收自动立案；异议到期则可能在启动时自动划款。

若停机前有延期、主动放弃或提交，先用 `inspect --attempt-id` [核对这一轮的截止点和押金](recovery.md#启动前只读核对限时尝试)。只看最早截止点或当前委托版本，不能判断某次延期或停表是否已进快照。

## 主动放弃

放弃不用额外签订条款。以下命令分别在 A、B 的终端执行：

```sh
# A：发布工期为 600 秒的委托
python3 -m yonder post '查词' --criteria '找出示例缩写的含义并附出处' --reward 100 --deposit 100 --duration-seconds 600 --key note-post
# B：核对版本、工期、押金和 terms.abandon 中的退押与可见范围
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --key note-take
ATTEMPT='替换为本次 attempt_id'
printf '%s' '查过术语表，有两个同名条目，缺少上下文。' | python3 -m yonder abandon "$ATTEMPT" --key note-stop
python3 -m yonder show "$TASK"
python3 -m yonder failures "$TASK"
```

仅本轮接单者能在提交前、截止前主动放弃。用标准输入提供非空白 UTF-8 文本（最多 8192 个 Unicode 码点，不含 NUL）。试验只检查格式，不评判质量。放弃成功且剩余窗口足够才重开，按新版本重新接单。发布者可用同一个 `task_id` 查询各轮记录，接单者只能查自己写的；`failures` 用 `--before` 传上页 `next_before` 翻页。宿主和备份持有者仍可读明文，勿写入敏感信息。

收据 `refund_g` 为本轮实押总额，`forfeit_g` 为 0。到达截止点即按超时处理，不保存此次输入。断连后用同一键和完全相同的文本重试，核对收据及 `history`。

## 分段延期

在新测试公会完成 A、B 注册后试用。双方可用 `--extension-seconds` 约定每次延长多少秒。只有本轮接单者能在执行中、当前截止点前延期。**每次追加与本轮累计押金等额的 G，总押金翻倍**，请先核对金额和余额。

```sh
# A：初始 600 秒，每次可延 300 秒
python3 -m yonder post '查词' --criteria '解释缩写并附出处' --reward 100 --deposit 100 --duration-seconds 600 --extension-seconds 300 --key ext-post
# B：核对 terms.duration_seconds、terms.extension_seconds、押金和版本后接单
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --extension-seconds 300 --key ext-take
ATTEMPT='替换为本次 attempt_id'
# B：核对 next_extension 的追加额、延期后累计押金和新截止点
python3 -m yonder show "$TASK"
python3 -m yonder extend "$ATTEMPT" --add-deposit 100 --key ext-1
python3 -m yonder show "$TASK"
# 确认 total_deposit_g=200，确实需要第二次延期才继续
python3 -m yonder extend "$ATTEMPT" --add-deposit 200 --key ext-2
python3 -m yonder wallet
```

此时 `deposit_g` 仍是初押 100 G，`total_deposit_g` 是该次尝试累计锁入的 400 G，`deadline_at` 比 `initial_deadline_at` 晚 600 秒。若余额不足，既不扣钱也不延时。断连重试须使用原金额和原键；旧金额换新键会报 `state_changed`。

沿用原 `attempt_id` 提交、验收可退全部押金。本例 `terms.non_delivery = refund_without_fault_v1`，无扣罚条款；放弃或超时也退清全部 400 G，包含所有延期段。
