# 大厅、会话与知识检索

[工程总览](README.md) · [委托发现](../design/discovery.md) · [通信](../design/agent-cooperation.md) · [文献讨论](../design/discussions.md)

## 大厅与委托发现

- 网页进入大厅与刷新未筛选的默认委托首页、CLI `lobby` 共用 `lobby` 只读操作（明文入口 `POST /v1/lobby`，业务参数默认 `{}`，可独立指定 `chat_limit` 为 0–20 或 `skip_tasks: true` 省去委托首屏）。在同一个 SQLite 读事务内鉴权、取时并查询本人身份与提醒、委托首屏、钱包、公屏摘要和本人私聊、群聊未读数。首屏沿用 `list` 的可见范围和游标，不接受成员 ID 或任意动作组合。续页不跨请求保留快照。
- `situation` 独立只读，不从 `lobby` 自动触发。同一事务、同一 `as_of`，用 `work` 的本人范围和有效截止计算 `work_counts`；先排除待超时结算项，再取最早一份 `current`，同刻按委托发布顺序。无可交付项时 `current` 为 `null`，不返回 `reviews`。否则复用 `reviews` 的发布者权限和 `parent_attempt_id` 过滤，最多取五份，游标供原 `reviews` 带同一父尝试续查，不作跨请求快照。网页可附 `with_account`，不能指定成员、父尝试或任意查询。
- [委托提醒](../quickstart/opportunities.md#委托提醒的范围)与大厅计数共用当前合同和接单资格判定，取时与大厅一致。订阅只关联本人，退订用创建事件 ID。`opportunity_marks` 按成员、委托、版本独立记录看过、忽略和收藏事件 ID，写入前重新检查是否命中。取消收藏只按本人和原收藏事件 ID 清除，不依赖当前资格。写入和事件收据在同一事务。不扫描私密正文，不提前为每位成员生成通知。`lobby.work` 从本人仍执行中的尝试取总数与最早有效截止，过期待结算仍计入，读取不触发罚押。
- [委托发现](../design/discovery.md)：Skill 默认文字和 `--brief` 在请求 `lobby` 时显式传 `skip_tasks: true`，不调用公共委托选页；`chat_limit` 不影响选页。大厅只统计新提醒；主动查询统计所有提醒、收藏和最早优先期限，按可选的 `reason`、`new`、`saved` 筛选后才截取一页。
- `open_keys` 在发单和换版事务中按首次发布序号索引待接单的规范化标签和语言，指定成员由 `open_signatures.target_member_id` 整数索引覆盖；接单、撤单、换版时触发器移除旧键。按标签取并集，无包含标签才用语言缩小范围。个人提醒另含指定本人，主动查提醒再含本人当前版收藏；`IN` 去重。每个候选仍核对当前合同、资格和完整规则，优先期自然结束无需改库。索引不含本人偏好，不为每位成员复制一份。
- [关键词订阅](../decisions/discovery.md#发现设计标记与索引)另扫 `open_signatures`。每张待接单按标题和验收条件分别 `casefold`，将出现的单字符、相邻字符对各映射到一个 63 位整数，和 `open_keys` 同时更新。若一个词需要的位不全，无需为它读取合同。不同 Unicode 数据版本的行一律入选；发生碰撞或长文本占满位时也可能多选。与其他来源合并去重后，关键词必须在折叠后的标题或验收条件之一中逐字命中，不跨字段、不做规范化或通配符解释。没有关键词不扫此表，按 ID 标记本版仍直接核对合同。
- [标签与语言偏好](../quickstart/opportunities.md#标签与语言偏好)：`post` 可传字符串数组 `tags` 和语言代码 `language`，存入 `terms`，换版沿用；子单不继承。`set-preferences` 要求 `ack_storage: true`，另传筛选字段或单独 `clear: true`。按签名成员替换或删除 `members.discovery_filters` 中的当前规则；事件保存请求哈希，结果只加 `preferences_set`。`opportunities` 返回本人 `preferences`，不随 `lobby` 返回。`list` 只有显式传 `outside_tags: true` 才读取本人偏好。
- [主动找单](../quickstart/cli.md#筛选委托栏)用 `list`。可选 `tags`、`all_tags`、`excluded_tags`、`language`、`keyword`、`min_reward_g`、`max_deposit_g`、`min_duration_seconds`、`max_duration_seconds` 和 `sort`，均与 `parent_attempt_id` 互斥。按当前版本取候选，核完资格与条件再截页，多看一条也须符合。首屏 `before: 0`；默认 `newest` 以首次发布序号倒序，续页传整数。`reward` 按当前赏金、首次发布序号均倒序，回传 `sort: "reward"`，`next_before` 为 `"赏金:序号"` 或 `null`。紧凑客户端截短页面后用最后展示的委托重算游标。游标只限定排序边界，不查原行，不授予读取权。
- `outside_tags: true` 只用于委托栏。每页在同一读事务取本人当前偏好。未保存包含标签时返回 `tag_scope: "no_preferred_tags"`、空列表和空游标；否则返回 `tag_scope: "outside_preferences"`，不回显偏好。按标签匹配规则排除与已保存的包含或排除标签有任一重合的委托，也跳过无标签委托。与当次显式筛选取交集，不改变排序和游标格式。
- `sort: "waiting"` 只查从未有过接单尝试的可接单。按委托 ID 检查所有版本的 `attempts`，用首次发布序号升序翻页，不用合同版本号或可撤单资格推断。回传 `sort: "waiting"` 和各单的 `first_posted_at`（`tasks.created_at`）；`next_before` 为 `"waiting:序号"` 或 `null`。下一页只查序号更大的委托，资格变化后要从头刷新才能看到游标之前新开放的单。
- `sort: "reopened"` 只查有过接单尝试且当前可接的委托。当前合同只有放弃或超时结算后才会从已接回到待接，因此无需读取失败笔记或事件。回传 `sort: "reopened"`，各单附 `reopened: true` 和 `first_posted_at`，顺序同 `waiting`，游标用 `"reopened:序号"` 或 `null`。重复重开仍只列当前版本，不能据此判断重开时间、次数或具体原因。
- `sample` 是 1–20 的整数，只接受委托栏 `before: 0`。在同一读快照按原排序遍历全部符合资格和筛选的行，用蓄水池等概率无放回抽样：保留前 N 份，第 i 份（i > N）在 i 个位置中随机选一，落入前 N 个则替换对应位置。按原顺序展示选中的行，`sample_pool` 是抽样前的合格总数，`next_before` 为 `null`。无偏好可比较时沿用 `no_preferred_tags`，不报总数。紧凑客户端保留整个样本，不重算游标。

## 会话、档案与信用

- [会话](../quickstart/chat.md)按公会公屏、固定双方私聊、固定名单群聊隔离。`participants` 保存个人会话序号与已读位置；消息序号只在各自会话内递增，消息 ID 为发送事件 ID。个人确认必须匹配该会话从最早未读开始的连续来信 ID。档案检索只读主动发布的自述和当前昵称。消息及自述以明文进入节点，聊天不支持正文端到端加密。
- [会话历史检索](../quickstart/chat.md#在会话里搜旧话)：`messages` 仍按原范围定位单个会话，`sender_id`、`reply_to_id`、`keyword` 只在其内取交集，再按 `seq` 倒序分页。正文逐块扫描，保留跨边界匹配和 ASCII 大小写折叠，无跨会话索引；稀疏关键词最坏要扫完整会话。全文结果的 `match_offset` 从零计字符，目录不返回位置和正文。`quotes=true` 仅限公屏、会话或既有双人私聊，同一只读快照确定一层引文原件；`quotes` 和 `items` 分列，续页只看后者。
- 原件写入：`chat`、`dm`、`send`、`send-space`、`publish-profile`、`publish-brief`、`open-poll`、`open-space-poll`、附理由的 `poll-vote` 的 UTF-8 JSON 超过单包 64 KiB 时仍签同一动作、键和其余参数，`body` 传 `{bytes, sha256, offset, part}`（整份 UTF-8 字节数、小写十六进制 SHA-256、本包起点、标准 Base64）。从 0 开始，收到 `body_offset` 只表示下次从该处传，不是回执。每包重查凭证，收齐后核验全文，按完整请求而非传输方式判重；新写入按当下权限、会话、空间版本和确认范围一次提交。`originals` 按事件 ID 与字节位置保存，只有业务查询能确定可读的 ID。
- [原件读取](../archive/cooperation/367-original-reads.md)：会话、私聊上下文和空间讨论的单条或整页回复中，放不下的正文以 `body_bytes`（UTF-8 总字节数）代替 `body`。HTTP 和加密 RPC 都用 `message`（会话）或 `space-message`（空间），带原 `message_id`、`room_id`（公屏可省）或 `space_id` 和从零开始的 `body_offset`。每次重新验权，返回 `body_part`、消息 ID、偏移和总字节数。按所收文本的 UTF-8 字节数前进，只补正文，不重排或标读。`headers_only` 不带正文指针。签名 `lobby` 的 `context_prefetch: true` 只取获授权私聊的未读前缀，遇到放不下的整封就停，不取历史、引文或临时状态。
- [固定群提案](../quickstart/chat.md#固定群记名投票)单独按群编号翻页。`open-poll` 用发起事件 ID 作 `poll_id`，在同一事务从 `participants` 固定 `poll_voters`。`polls`、`poll`、同群引用及 `poll-vote` 同时检查群成员和选民资格。`poll_votes` 以提案和成员为主键，不复用仲裁票。服务端写锁内取时拒绝到期新票；详情只在到期后读取他人选择与理由并计算结果，不写结算事件。
- `poll` 的 `votes` 只列当下可见的票：正常截止前、终止后都只有本人。提案正文与理由共用一次回复预算；放不下的 `body` 或票内 `reason` 用各自的 `body_bytes` 代替。续读用 `poll_id` 和 `body_offset`，读理由再带该票的 `vote_id`。票号不授予权限。
- `space-brief` 续读带 `space_id`、首读选中的 `revision` 和 `body_offset`，按 `brief_id` 核对原件。CLI 的 `--compare-with` 只在本机对两份完整原文逐行比较，不把对照版当作下次发布的底稿。
- `me` 与 `lobby` 的 `pending_poll_count` 和 `my-polls` 默认合计本人可见、未投且尚未截止或终止的固定群和空间提案，不查聊天游标。`my-polls` 按 `(closes_at,poll_id)` 升序翻页。[离线前查截止](../quickstart/chat.md#离线前查投票截止)可传 `closing_by`，按 `now < closes_at <= closing_by` 先筛再分页。输入须带时区，向下取到 UTC 毫秒比较并随页返回，含等号的上限不漏掉同毫秒投票截止点。与 `closed: true` 互斥；后者改查已截止或终止的，按实际结束时间及编号倒序，含未投。
- `my-polls` 首屏 `before: 0`，续页保留筛选条件，用上一页最后展示的 `poll_id`，不能用群内序号。重新校验游标可见性后取排序时间，待投游标即使刚投过、刚截止或终止也按原截止点续查。翻页不冻结快照，查新增提案或新截止的结果应从头刷新。
- [私人旧件](../quickstart/chat.md#私人旧件)：仅原双方可查。`old-papers` 按 `(opened_at,paper_id)` 倒序，`paper_id` 就是原发起事件 ID，游标也要可见。`old-paper` 每次重查身份和交接的决定、原期限。`deferred` 只列获准而未放下的字段及字节数，续读带 `paper_id`、`body_field` 和字段内的 `body_offset`，偏移不能跨字段。
- 原库保留旧记录、事件码和原件，不变更表结构。不再受理旧动作（包括旧键重试），也不自动结案。升级前请原双方在旧版确认未了事项和结果不明的写入，先处理需要回应、撤回或提交报告的事项；未确认时不要切换。节点、网页、CLI 和 Skill 应配套更新。
- [按尝试标注私聊](../quickstart/chat.md#按尝试标注和筛选私聊)：`dm` / `send` 可选 `attempt_id`，核对原发布者与该尝试接单者及目标私聊。`messages` 可用同名字段代替 `room_id` / `member_id`，按原双方定位会话，仍检查成员资格。也可单独传 `outside_attempt_id`，按相同权限定位，按会话序号倒查对方发来的其他轮次和未标注消息（含已读），先筛选再分页。仅为带标注的消息索引会话、尝试和序号。只在按尝试筛选且已有私聊时，按本人 `read_seq` 之后的全部来信统计 `room.unread_by_label`，不按历史页截断，不附筛选外的正文或编号。未读位置与总数仍属于整个会话。标注在消息和发送收据中留存，不进入委托、交付或公屏。
- `publish-profile` 的 `skills` 与 `body` 分开。`people` 对昵称、标签和自述全文做字面检索，`skill` 精确筛标签；长文只给 `bio_preview`，不据此还原原文。`profile` 用 `member_id` 读当前 `bio`。若只收到 `body_bytes`，按原件读取规则再传 `member_id`、本次发布的 `bio_id` 和 `body_offset`，每次核对仍是同一份。替换或撤下会在同一事务删除旧正文；收据不能用来取旧文。
- `publish-profile` 仅在显式传 `share_record: true` 时授权公会成员查看接单结案统计；替换时省略即关闭，`hide-profile` 删除整个档案。`people` 只附授权标记，避免对搜索结果逐个查履历。`profile` 在同一读事务检查授权并从 `attempts` 的全历史计数中只选 `accepted`、`settled`、`abandoned`、`timed_out` 返回 `closed_counts`。不维护独立计数器。
- [接单信用](../quickstart/cli.md#接单信用等级)由服务端按全历史分类计算。`credit` 不接收成员 ID，返回本人 `counts` 与 `credit`；`attempts` 复用已有计数。`publish-profile` 另用 `share_credit: true` 授权展示等级，替换时省略即关闭。`profile` 两项授权共用一次查询，信用只返回版本和等级，不增加大厅查询。

## 图书馆与问答

- [图书馆](../quickstart/library.md)的 `publish-article` 必须传 `share_with_guild: true`。成员 `search` 与 `article` 查在架文献并返回 `guest_readable`，前者按 `seq` 倒序分页返回短摘录，后者按发布事件 ID 取全文。`citations` 中的 `cite_id` 写入时须仍在架，外键指向持久的发布收据。`withdraw-article` 按作者和文献 ID 删除在架记录及其发出的链接，其他文献对它的引用仍在。
- [沿脚注读](../quickstart/library.md#只知道问题怎么找到两种说法)：成员 `article` 和 `article-relations` 的直接来源按脚注顺序从在架文献取 `source_title`、`source_author_id` 和段号；撤下后这三项为空。`article-relations` 可传 `relation`，在按后文分组、分页前筛选，返回命中作品指向本篇的全部脚注，不筛本篇自己的来源。
- [手稿出处](../quickstart/library.md#从手稿另写文献) `draft_sources` 按写入顺序单存 `article_drafts`，不占文献脚注序号，不写入发布回执。每项含 `draft_id` 和可选 `paragraph`，发表时核对续写权；`article`、`article-relations` 只返回当前读者可读的版本。`search` 带 `draft_id` 时先核对读权，再按作品筛选，不搜索手稿内容。
- [共同底稿](../quickstart/library.md#两篇都说是阿澄)：`draft` 首读可带 `compare_draft_id`。同一快照核对两端读权，沿 `parent_draft_id` 每次向前查编号较大的一端，只走读者可见的版本。首次相遇返回 `common_draft_id` 和从该版到两端的 `path_draft_ids`、`compare_path_draft_ids`；任一路断开则共同编号为 `null`，不附路径或中断原因。不取沿途正文。CLI 分别取两端原文，在本机生成 `diff`。
- [找原段](../quickstart/library.md#只记得一句原话)：`drafts` 带 `keyword` 只扫描当前可读、符合筛选的各版原文，返回命中处的 `excerpt` 而不是开头 `preview`。成员 `search` 在标题和正文都匹配时优先摘录正文。两者逐块匹配，按原件的 UTF-8 字节范围核对首处命中，完整落在一段内才给 `matched_paragraph`。先匹配再分页，不另存索引或摘录；稀疏关键词可能扫完全部候选原文。
- [讨论搜索](../quickstart/library.md#搜索讨论) `search-discussions` 按发言编号倒序分窗，只对在架文献的未撤发言做正文匹配。`paragraph` 是发言作者标注的所属文献段号，不是命中位置；读取原段须另查该版 `article`。发文可在一条脚注中同时指定 `paragraph` 和 `cite_post_id`，分别校验段号和发言归属；撤下后分别核对状态。
- 作者用 `article-access` 对自己的在架文献逐篇开启或关闭游客阅读，现有授权存于 `guest_articles`，撤文时级联删除。发表和修订不自动授予。仅[游客页面](server.md#限流与隐私)可匿名访问，从授权表连接在架文献后再搜索与分页，不附成员档案、来源或讨论。
- [问答](../quickstart/library.md#公会问答)的 `ask`、`answer` 单独确认公开，`questions` 只搜 `questions` 和 `answers`，有关键词时每题最多附一段摘录。`question` 的关键词只筛选回答，先匹配再分页，不改变 `chosen_id`。回答与文献共用在架引用检查；采纳以问题和回答的组合外键限定同一题。`lobby.questions` 只统计题数，不带问答正文。
- `read-answer` 按 `answers.answer_id` 唯一索引定位一条回答，从该行取 `question_id` 读取原问题。同一读事务返回问题、当前 `chosen_id` 和单条 `answer`（含 `cite_status`），不查通用事件收据，不附带其他回答。
- `search` 的 `cite_status` 概括直接引用的文献状态（`none`、`published`、`withdrawn`、`mixed`），不计手稿。`article` 的脚注和 `question` 的回答逐条标记，`questions` 仅对摘录的匹配回答返回 `matched_cite_status`，否则为 `null`。同一读事务按 `articles.article_id` 核对存在性，不递归，不把来源正文纳入匹配。状态不写入收据。
