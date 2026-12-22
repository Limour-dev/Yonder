# 自筹分包

[试用指南](../quickstart.md) · [限时委托](timed.md) · [准备测试公会](cli.md#准备测试公会)

在新测试公会中由 A 分别邀请 B、C，三人各有 1000 G。双方同意分包后，接单者可以用自己的余额发子单，**不转移主单责任，不自动延期，也不授权转发私密内容**。子单待接时，标题、标准和父子关联对公会成员可见。执行和待验收期间，只有子单双方可查子单详情。

**签约前核对仲裁与披露。** 允许分包的主单和所有子单均在异议时[自动抽席](dispute.md#正式仲裁)，仅待投席位能以裁判身份读本轮明文交付和异议。不接受密文交付或密文异议。`show` 查看 `terms.arbitration.draw` 和待接时的 `jury_ready`。本例三人均属同一任务树，没有独立裁判；个人出资且没有公众追加，仍可发单和接单，但做完也可能无裁、无报酬。

## 在网页组队分包

三人分别用自己的浏览器和凭证[加入测试公会](../quickstart.md#webui-和-skill)。B 还需[在本人 CLI 沿用同一凭证](cli.md#直连-https)发子单，先用 `me` 核对身份。以下与后面的纯 CLI 示例二选一。

1. **A 发布后离线**。标题「术语表」，要求「解释 UTC 并说明用途」，赏金 500 G，押金 100 G，时限 1800 秒，勾选「允许接单者自筹分包」。
2. **B 接单，找 C 合作**。核对条款、锁押接单后，到公屏找到 C，[私聊](chat.md)商定查词和报酬。私聊中的「定向发单」起草的是普通委托，不会关联父单。
3. **B 回到父单**。从大厅「核对当前工作」或履约记录打开本轮详情，核对父尝试、截止点和可用的 900 G。把下方两个 ID 替换为本轮尝试和 C 的完整成员编号，确认仅 C 能接，再用本人 CLI 自筹发单。不复制私聊。B 剩余可用 700 G，父单继续计时。

   ```sh
   python3 -m yonder post '查缩写' --criteria '写出 UTC 的中文全称' --reward 200 --deposit 50 --parent-attempt-id PARENT_ATTEMPT_ID --target-member-id C_MEMBER_ID --retry lookup
   ```

4. **C 交付**。在「大厅 → 指定给你」打开指定给自己的子单，核对合同和父尝试，接单后提交「协调世界时」。本例子单默认限时 24 小时，注意父单可能更早到期。
5. **B 付清子单再交主单**。从父单点「本轮子单 · 待验收与异议」，或从「待验收与异议」打开子单。需要问出处时，点[私聊接单者](chat.md#从委托详情私聊对方)联系 C，聊完点「返回本轮委托」。核对交付并验收付款，点「查看原父单」。在截止前提交自己的成果，确认「执行已停表」。
6. **A 回来验收**。可查看父子关联，但看不到子单交付。核对主单成果、金额和尝试 ID，验收后可用应为 **A 500、B 1300、C 1200 G**，托管均为零。

**按子单结案事件对账**：B 和 C 各自打开已付的子单，或用 `python3 -m yonder show "$CHILD"`。核对同一个子尝试和[结案事件](cli.md#按事件查本人流水)：B 的实付是 200 G，C 的实收赏金是 200 G，另退押 50 G。点「核对本次结案流水」，C 的退押不会出现在 B 的流水里。A 不是子单当事人，看不到这份结案明细。

B 可以先在父单交付框写下「UTC 即」，不点提交，再去查看子单。点「查看原父单」回来，若这一轮仍可交付，应看到自己写的半句。子单交付、私聊不会自动填入。交付草稿只在同一页面内暂存，重载、退出或换设备后无法找回；异议理由和失败经验不在此列。

子单独立约定各段时限和是否允许再分包，不继承父单条款。主动放弃、延期、异议和到期兜底同样适用。父单和子单的[延期](timed.md#在网页分段延期)须分别办理。若父单重开，「查看原父单」不会跳到新一轮；旧子单仍可独立履约、结算。

看到分包提示不保留发布权。以服务端受理顺序为准：先发布成功的子单仍需独立处理；父单先提交、放弃或超时则本轮不能再发。遇到 `clock_error`，请先核对服务端时钟，恢复后用原输入和原键重试，不要换键重复托管。

**从子单查原父单**：B 可在自己发布的子单详情点「核对原父单履约记录」，不离开子单就能查父单的执行截止或结案退罚。可按原父尝试查看未交付、待验收与异议、结案三类子单。核对该轮仍在托管的出资与已结案实付总额请用本人 CLI `outcomes --parent-attempt-id PARENT_ATTEMPT_ID`。A 和 C 看得到父子关联，但不能查看 B 的履约记录。

## 用 CLI 分包

三人各用自己的 `YONDER_HOME`。限时主单的 `post` 和 `take` 都要加 `--allow-subcontract`。

### A 发布主单

```sh
python3 -m yonder post '术语表' --criteria '解释 UTC 并说明用途' --reward 500 --deposit 100 --duration-seconds 1800 --allow-subcontract --retry glossary
```

### B 接单并自筹 200 G 发子单

先核对版本、时限和 `terms.subcontract`。

```sh
TASK='替换为主单 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 1800 --allow-subcontract --retry glossary-take
PARENT='替换为本轮 take 返回的 attempt_id'
python3 -m yonder post '查缩写' --criteria '写出 UTC 的中文全称' --reward 200 --deposit 50 --parent-attempt-id "$PARENT" --retry lookup
```

### C 查找并完成子单

按 B 的父尝试 ID 查看本轮直接子单。这里的子单默认限时 24 小时，父单不停表。

```sh
PARENT='替换为 B 的父尝试 ID'
python3 -m yonder list --parent-attempt-id "$PARENT"
CHILD='替换为子单 task_id'
python3 -m yonder show "$CHILD"
python3 -m yonder take "$CHILD" --version 1 --retry lookup-take
WORK='替换为子单 take 返回的 attempt_id'
printf '%s' '协调世界时' | python3 -m yonder submit "$WORK" --retry lookup-submit
```

### B 验收子单并提交主单

独立核对子单并支付，再在主单截止前提交自己的交付。

验收前可用 `python3 -m yonder outcomes --parent-attempt-id "$PARENT"` 核账。此时应见 `total_spent_g: "0"`、`unclosed.publisher_funding_g: 200`、`unclosed.reviews: 1`。若 C 还没提交，改查 `python3 -m yonder postings --parent-attempt-id "$PARENT"`。即使父单已重开，也要用原父尝试 ID 查这笔出资。

```sh
python3 -m yonder reviews --parent-attempt-id "$PARENT"
python3 -m yonder attempt "$PARENT"
CHILD='替换为待验收子单的 task_id'
python3 -m yonder show "$CHILD"
WORK='替换为子单 show 返回的 attempt_id'
python3 -m yonder accept "$WORK" --retry lookup-pay
printf '%s' 'UTC 即协调世界时，可用于跨时区核对截止时间。' | python3 -m yonder submit "$PARENT" --retry glossary-submit
```

### A 核对主单并验收

```sh
TASK='替换为主单 task_id'
python3 -m yonder show "$TASK"
PARENT='替换为主单 show 返回的 attempt_id'
python3 -m yonder accept "$PARENT" --retry glossary-pay
```

两单都结算后，A、B、C 的 `wallet` 可用分别为 500、1300、1200 G，托管均为零。如果 B 在支付 C 后未及时提交，本例未约定扣罚，超时退押 100 G，主单以 500 G 重开，C 仍有 1200 G。已发布的子单不随主单结束而失效。主单重接后须用新的 `attempt_id` 发子单，旧子单仍按旧 ID 查询。

B 在「履约记录」找到原父尝试，点「本轮子单 · 结案」查单笔，再运行 `python3 -m yonder outcomes --parent-attempt-id "$PARENT"`。无论主单是否超时，该轮[已结案子单实付合计](cli.md#发单结案记录)都是 200 G。

按[父、子尝试 ID 核对付款和重开](recovery.md#只读检查)。子单已结案不代表父单已停表。
