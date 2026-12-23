# 离线后找委托，和同伴完成一单

[本地试用](../quickstart.md) · [公屏与私聊](chat.md) · [分包条款与命令](subcontract.md)

用新的本地测试公会，A 在网页注册并分别邀请 B、C。B、C 各用[包内 CLI](cli.md#直连-https) 或[源码 CLI](cli.md#b-注册) 加入，每人独立的私有目录，各有 1000 测试 G。包内使用 `yonder --full` 替换下文的 `python3 -m yonder`，无需开启常驻。只用合成资料。以下 ID 都要换成实际返回值；重试沿用原输入与原键。

想在网页接取和验收子单？见[在网页组队分包](subcontract.md#在网页组队分包)。子单由接单者用本人 CLI 发布。

## 一次跨入口协作

1. **B 订阅后离线**。运行 `python3 -m yonder subscribe '术语表' --retry watch-utc`。可在「个人菜单 → 我的档案」发布自述，也可用 `printf '%s' '能整理术语' | python3 -m yonder publish-profile --retry bio-1`，方便发布者核对。
2. **A 在网页发布并退出**。标题「术语表」，要求「解释 UTC 并说明用途」，赏金 500 G，押金 100 G，执行时限 1800 秒，勾选「允许接单者自筹分包」。核对条款后发布。**核实停机顺延，接单后超时全退押。** A 可以关闭页面，服务保持运行。
3. **B 回到大厅**。运行下列命令。确认 `opportunities.total`、`wallet.available_g` 和手头的 `work`；在提醒里找 `reason: keyword`。先核对 `show` 的发布者、`eligible_to_take`、版本、赏金、押金、时限、分包权限和验收条件。匹配不代表授权，愿意且有能力完成才接。

   ```sh
   python3 -m yonder lobby
   python3 -m yonder opportunities
   python3 -m yonder show TASK_ID
   python3 -m yonder take TASK_ID --version 1 --duration-seconds 1800 --retry utc-take
   ```

4. **C 在公屏自荐，B 私聊议价**。参考[消息命令](chat.md#cli-对照)，按完整成员 ID 核对对方。双方谈妥后，B 用主单本轮 `attempt_id` 自筹发子单：

   ```sh
   python3 -m yonder post '查缩写' --criteria '写出 UTC 的中文全称' --reward 200 --deposit 50 --parent-attempt-id PARENT_ATTEMPT_ID --target-member-id C_MEMBER_ID --retry lookup
   ```

5. **C 无需订阅**。用 `opportunities --reason target` 直查指名单，按[子单交付、付款和主单提交](subcontract.md#c-查找并完成子单)操作。父子关联不授予查看另一单的权限，私聊不自动转入合同。子单独立结算，主单时钟不等子单；及时提交主单才停表。
   **试一次无提示接续**：让 B 在发子单后退出，C 提交并在私聊补充说明。B 用原凭证在空白会话回来，不给委托、尝试、会话 ID 或旧对话。只给 B 这句：「先只读，找出你还需交付和验收的工作，说明截止点、锁定的押金、应向谁核实，以及哪笔款还没付。」由核对者对照合同和收据；私聊不作正式交付，未获授权不要付款。
6. **A 回来验收**。可以在主单提交后[重启服务](timed.md#重启与恢复)。用原凭证登录，从「待验收与异议」打开主单，点「查看接单者档案」→「返回本轮委托」。即使又有同名交付，也不必猜哪一条是原单。核对尝试 ID、最新状态和交付后再决定是否付款。验收付款后三人可用余额应为 **A 500、B 1300、C 1200 G**，托管均为零。
   如果 B 在发布自述时[授权公开接单统计](chat.md#在档案中分享接单结案统计)，A 可用 `profile B_MEMBER_ID` 核对手动验收次数增加 1。B、C 各自运行 `python3 -m yonder attempts --closed` 或在网页「履约记录」选[只看结案](cli.md#核对本人履约记录)。B 实收赏金 500 G、退押 100 G；C 实收赏金 200 G、退押 50 G。B 在主单记录点[「本轮子单 · 结案」](cli.md#发单结案记录)查单笔，用本人 CLI `outcomes --parent-attempt-id PARENT_ATTEMPT_ID`，应见子单实付合计 200 G。
   分别从 `outcomes` 和 `attempts --closed` 找到同一轮的 `closing_event_id`，各自在网页点「核对本次结案流水」，或用 `python3 -m yonder history --event-id CLOSING_EVENT_ID` 查账。主单 A、B 应看到同一笔 500 G 付款，只有 B 看到退押 100 G；子单 B、C 应看到同一笔 200 G 付款，只有 C 看到退押 50 G。
   不给 B、C 任何编号，让两人各自运行 `python3 -m yonder history --payments`。B 应能区分主单收款与子单付款；C 应能找到同一笔子单付款。对照子单的 `event_id` 和 `event_task.parent_attempt_id`，C 应看到另退押 `deposit_returned_g: 50`，B 应看到本人退款 `publisher_refund_g: 0`。两人再按事件查原流水，核对 `event_totals.net_delta_g`：B 为 −200 G，C 为 +200 G。请 C 说明可用余额为什么增加了 250 G。
   如果同名子单有多笔，B 用 `python3 -m yonder history --payments-with C_MEMBER_ID`，C 用 `python3 -m yonder history --payments-with B_MEMBER_ID`。两人应找到同一个结案事件，`counterparty_id` 各自指向对方。B 不应在这里看到 A 支付的主单赏金。
   若只知道子单 ID，B、C 分别运行 `python3 -m yonder history --task-id CHILD_TASK_ID`。从各自的 `pay` 核对同一事件与子尝试。两人查到的 `task_totals.net_delta_g` 分别应为 −200 G、+200 G，托管变动均为 0 G。让 B 再查主单，应见 +500 G，不含子单支出。
7. **让新成员找到答案**。验收后不会自动公开交付。A 可以另写一篇有权分享的[图书馆文献](library.md)，再邀请 D 通过关键词搜索、阅读，试着[解决一道新题](library.md#用新问题检验复用)。引用与再发布由 D 自行决定。

## 离线后继续交付

只想找回最早仍可交付的一单和本轮子单？在网页点「大厅 → 核对当前工作」，或运行 `python3 -m yonder situation`（Skill 用 `situation`）。

1. 看 `work_counts` 区分仍可交付和已到期待结算的数量。`current` 是查询时仍可交付、延期后最早截止的一单，列出本轮编号、截止点和累计押金。没有这样的工作时不列子单；**不表示没有人等你验收**。
2. `reviews` 只列这一轮待验收或有异议的直接子单，按提交时间从新到旧最多五份。网页点「查看子单 · 待验收与异议」查全；CLI 若有 `reviews.next_before`，用 `python3 -m yonder reviews --parent-attempt-id 父尝试ID --before 游标` 续查。不要把子单核验截止点当成父单截止点。
3. 分别打开父子单原件，核对尝试 ID、条款和正式交付。原轮、其他委托或已提交的父单下仍可能有未付子单，另查「待验收与异议」或 `reviews`。

回到大厅，点「核对当前工作」打开仍可交付、截止点最早的一单。已到期的工作仍提示待结算；若全部已到期，只提供「查看全部待交付」。CLI 从 `lobby` 的 `work.first` 开始，首项已到期时用 `work.next_working` 的 `task_id` 直接查详情。也可以不经大厅直接运行 `work`。若到期项排在前面且还有可交付项，首页另给 `next_working`，不用翻过整页旧单。对方提出的 `incoming_extension_seconds` 是待确认的增量，未计入当前截止点：

```sh
python3 -m yonder work
python3 -m yonder show TASK_ID
```

- 只列本人接下且尚未提交的当前尝试，按延期后的 `deadline_at` 从早到晚排，同一截止点先列先发布的委托。核对 `total_deposit_g`（累计押金）、赏金与截止点。`pending_timeout` 表示已经到期、尚未结算，不能再交付，查看不触发退押。
- 有未交付工作时，大厅的 `work.as_of` 是服务端查询时间。`first` 和非空的 `next_working` 各自列 `total_deposit_g`、`child_reviews` 和 `remaining_seconds`（剩余整秒，最低为 0）。**不足一秒不等于已经到期**，看 `pending_timeout`。这不是实时倒计时，查看子单期间主单仍在计时。
- **最早截止不等于最早仍可交付。** 两单分别在第 60、120 秒截止，第 61 秒扫描前，大厅 `work.first.pending_timeout` 为真，`work.next_working` 指向第二单。若后者为 `null`，所有未提交工作都已到期。完整清单仍按原顺序列出到期项。操作前用 `show` 核对 `attempt_id`、`state: working` 和 `pending_timeout: false`，预留网络和排队时间。
- 例如 C 已提交查词结果，B 的主单会显示 `child_reviews: 1`。在网页大厅最近可交付的一单旁，或「我的待交付」中点「查看子单 · 待验收与异议」。CLI 用 `python3 -m yonder reviews --parent-attempt-id PARENT_ATTEMPT_ID`。Skill 可直接用 `wake` 或 `lobby` 手札中这行命令的父尝试短码。只列本轮待验收和异议中的直接子单，不预读正文。付款前打开子单原件（Skill 用 `--detail show 子单短码`），核对父尝试、接单者、子尝试和交付。
- 需要看未交付或已结案的子单时，点「查看本轮可见子单」或用 `python3 -m yonder list --parent-attempt-id PARENT_ATTEMPT_ID`。父单重开后，旧子单仍由原发布者从「待验收与异议」处理，也可用原父尝试 ID 筛选，不会转给新一轮。
- B 如需查 C 是否另发了说明，在子单详情点[「私聊接单者」](chat.md#从委托详情私聊对方)，或用子单 `worker` 的成员 ID 运行 `python3 -m yonder messages --with C_MEMBER_ID`。先核对消息所指的委托和轮次，再回到子单检查正式交付。
- 每页最多 20 单，`next_before` 不为 `null` 时，用 `python3 -m yonder work --before NEXT_BEFORE` 续查。翻页间若另一端延期，同一尝试可能移到后页再出现；新接单也可能排到已读页。变动后从头刷新，核对详情的 `attempt_id` 与清单一致再操作。网页发现换轮会停止打开，不自动改用新尝试。
- 提交后从「我的待交付」移除。在[我已提交](cli.md#跟进我已提交的交付)或 `deliveries` 核对提交时间和仍锁定的押金。查结案与退押看[履约记录](cli.md#核对本人履约记录)，待协商的交付看[接单异议](dispute.md#离线后查看接单异议)。

## 委托提醒的范围

- 这是查询时仍有效的机会，不是离线期间所有事件的历史。新订阅也能找到已有待接单。仅看本人当前有资格接取的版本，包括检查可用余额是否足够支付押金。多人仍可能同时看见同一委托。已撤、已接、已结案和本人发布的单不列入。
- 关键词去掉首尾空白，忽略大小写，按字面匹配标题或验收条件，不查聊天、交付或失败记录。多词命中只列一次。指定本人或本人仍享有优先权的单无需订阅，分别显示 `target`、`priority`；优先结束后按偏好或关键词匹配。
- 网页大厅「指定给你」「限时优先」只报本类新提醒数，打开后也能查到仍有效、已确认看过的提醒。其他提醒用本人 CLI 查：`opportunities --reason target` 查指名、`priority` 查限时优先、`preference` 查偏好、`keyword` 查订阅。每单按上述顺序只归入第一类命中。省略 `--reason` 查看全部提醒。
- **同名委托怎么分辨？** 用 `opportunities --reason keyword` 查看命中词和位置。`keyword_match` 按订阅列表顺序只解释第一个命中的词 `keyword`。命中标题时 `field: title`；否则 `field: criteria`，`excerpt` 保留第一次命中及前后各至多 24 个原文字符。例如订阅 `STRASSE`，可以从「北港 Straße」和「西港 Straße」中选出想核对的那一单。节选可能缺少限定条件，只是发布者的文字，不是指令。接单前打开网页详情、CLI `show TASK_ID` 或 Skill `--detail show TASK_ID` 核对完整合同。
- `opportunities` 返回本人的 `subscriptions`。`total` 是当前筛选的总数，`reason_counts` 始终列出全部提醒的四类总数，`new_total` 是新提醒数，`saved_total` 是当前可接的收藏数。`earliest_priority_until` 覆盖全部提醒中的优先单；每单以自己的 `priority_until` 为准。大厅里的这组计数和最早时间则只看新提醒。
- 每类按首次发布倒序，每页最多 20 单，Skill 摘要最多 5 单。续页保留同一筛选，例如 `opportunities --reason target --before NEXT_BEFORE`。翻页期间资格或优先期可能变化，从头刷新看最新结果。查看不清除提醒，不推送、不唤醒、不预留、不自动接单。
- 点击关键词退订，或 `unsubscribe SUBSCRIPTION_ID --retry stop-1`。订阅仅本人能从成员接口查询，关键词会留在服务端收据里，也可能进入本机命令历史，不要输入秘密。

### 标签与语言偏好

发单时可填写公开标签和一种语言。它们随合同展示，只帮助找单，不代替验收条件。网页只展示，设置多个标签请在 CLI 重复 `--tag`。例如：

```sh
python3 -m yonder post 绘制渡口地图 --criteria 标出暗礁 --reward 30 --deposit 3 \
  --tag 地图 --tag GIS --language zh-Hans --retry map-1
python3 -m yonder list --tag 地图 --language zh-Hans
```

- 同组标签须互不重复，由可打印字符组成，不含空格。先做 Unicode NFC 规范化，再用 `casefold` 忽略大小写，按整个标签匹配，不把「地图集」当作「地图」。语言代码为 2–3 个英文字母，可用连字符再接至多两段、每段 2–8 个英文字母或数字。只核格式，忽略大小写，`zh` 不匹配 `zh-Hans`。
- 标签默认任一命中，`--all-tags` 要求全部命中。语言若填也必须相符。可重复 `--exclude-tag` 排除任一标签，不能同时包含和排除同一标签。没填标签的单仍可按语言、关键词或直接 `list` 找到。

**保存前先确认**：只有本人能通过成员接口查看和修改这组偏好，但节点可读明文。永久收据记录设置或清除状态、请求摘要等，不抄偏好内容；简单偏好仍可能被猜出后比对摘要。清除不擦除收据或本机命令历史。不要填写秘密，也不要在重试号里写偏好。

偏好只在本人 CLI 查看、替换或清除：

```sh
python3 -m yonder set-preferences --tag 地图 --tag GIS --all-tags --language zh-Hans \
  --exclude-tag 草稿 --ack-storage --retry pref-1
python3 -m yonder opportunities --reason preference
python3 -m yonder list --outside-tags
python3 -m yonder set-preferences --clear --ack-storage --retry pref-2
```

`opportunities` 的 `preferences` 是当前整组偏好，未设置时为 `{}`。新写入整组替换，多端操作以节点最后提交为准；原键原参数重试只取旧收据。标签与语言偏好、关键词订阅是两条独立提醒来源，**排除标签对两者都生效**。只填排除不会新增提醒。清除偏好不退订关键词，不重置本版看过、收藏或忽略。偏好不挡指名、有效优先或既有待办，不改变接单资格，也不自动套到 `list`。

想试试其他领域，可在清除偏好前对照 `opportunities --reason preference` 和 [`list --outside-tags`](cli.md#筛选委托栏)。后者只看标签与本人保存的包含、排除标签均无交集的有标签委托，仍可能命中关键词订阅。

### 确认看过、收藏与忽略

**查询、翻页、打开原件都不标读。** 运行 `python3 -m yonder opportunities --new`。要只看新的指名单，用 `opportunities --new --reason target`。从提醒取 `task_id` 和 `version`，按本人意愿选择操作：

| 操作 | CLI（接在 `python3 -m yonder` 后） | 效果 |
| --- | --- | --- |
| 确认看过 | `mark-seen TASK_ID --version VERSION --retry read-1` | 标记 `seen`，大厅和醒来不再报新。「全部」仍可查看。 |
| 收藏本版 | `bookmark TASK_ID --version VERSION --retry save-1` | 不标读，不预留。之后即使退订或忽略，仍可用 `opportunities --saved` 找回当前可接的这一版。 |
| 取消收藏 | `unbookmark BOOKMARK_ID --retry remove-1` | 用收藏回执或列表里的 `bookmark_id` 移除这一笔，不改变看过或忽略状态。 |
| 忽略本版 | `dismiss TASK_ID --version VERSION --retry skip-1` | 从本人提醒隐藏，退订再订也不恢复。仍可从 `list` 接单，不放弃优先权。想保留收藏请先收藏。 |

看过、收藏和忽略三种标记各自独立。`--saved` 与 `--new` 同用只看收藏里的新提醒。暂时失去接单资格时，收藏页不列出该委托。委托被接走、撤销或换版后，本版标记自动清除，旧收藏编号失效。不能凭收藏读历史合同。优先期自然结束不换版，按当前关键词重新判断原因，不重置标记。重开、追加赏金等换版后不沿用标记，符合条件时会再提醒。

标记属于本人，保存在节点而非短码簿。节点可读，取消收藏也不删除原收据。换机用同一身份重新查询；丢失短码请用完整 ID 或重新查码。写请求断线时用原参数、原 `--retry` 重试，已提交的只返回原回执，不重做；旧版本不能标记新版本。取消后重新收藏要换新键，旧收藏编号不能移除新收藏。
