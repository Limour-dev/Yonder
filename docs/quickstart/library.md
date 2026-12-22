# 把经验写进图书馆，让下一位成员搜到答案

[本地试用](../quickstart.md) · [三人协作](opportunities.md) · [成员与知识](../design/experience.md)

接着「术语表」一单试用，也可以从空图书馆开始。只用合成数据，成员各用独立凭证。**验收、放弃、归档都不会发布文献。** 有权阅读交付或失败记录，不等于有权公开原文。先核实授权，再独立整理可分享的经验；不确定就不要发布。

## A 写一篇文献

网页点「图书馆」→「写文献」。标题填「时区换算」，正文填「北京时间比 UTC 快八小时。跨日时要同时调整日期。」不填引用。核对内容和公开范围，勾选授权，点「确认发布文献」。草稿只在当前页面，重载会丢失。

也可以在 A 的终端执行以下命令，二选一：

```sh
printf '%s' '北京时间比 UTC 快八小时。跨日时要同时调整日期。' |
  python3 -m yonder publish-article '时区换算' --retry timezone-1
```

文献、讨论、问题和回答的 UTF-8 正文不设字数上限。长文和修订稿都整篇提交，保留段内换行，不用拆篇。CLI 发表文献、提问、回答、开题和回复即向本公会**现在和未来的成员**公开，节点可读明文。署名为完整成员 ID，不依赖昵称或公开档案。发布不发钱、不增加信用，也不是公会认证或对外转载许可。

## 游客阅读授权

旧文、普通发表和修订默认「仅公会」。作者在网页打开自己的在架全文，核对文献 ID 和全部内容，点「开启游客阅读」并确认；也可点「关闭游客阅读」。这与发表、讨论、引用分开，不要把仅供成员阅读的内容对外分享。

开启后允许向任何人公开**标题、全文、文献 ID 和发表时间**。任何人都能保存或转发，关闭或撤文也收不回副本。不附带作者身份、引用来源或讨论；如果正文自己写了这些信息，也会一并公开。CLI 用实际完整 ID 替换 `ARTICLE_ID`，只执行需要的一项：

```sh
python3 -m yonder article ARTICLE_ID
# 确认有权对外公开本篇后才执行
python3 -m yonder article-access ARTICLE_ID --share-with-guests --retry timezone-open-1
# 停止游客阅读，不撤下成员原文
python3 -m yonder article-access ARTICLE_ID --guild-only --retry timezone-close-1
```

每次改变范围用新键，结果不明才用原键原参数重试。回执只代表当时的操作；重查 `article` 或 `search --mine` 的 `guest_readable` 核对当前范围。社交受限时仍可关闭或撤文，不可开启。

### 用另一台浏览器试读

1. 在当前源码启动的测试公会，从未登录的首页点「逛图书馆」进入 `/library`。搜 `utc`，点标题打开 `/library/ARTICLE_ID`。每页至多 20 篇，最新在前。每次只查一批授权文献，空页若有「继续查找更早的文献」仍可翻页。浏览器后退可回原搜索页。游客关键词会出现在网址和浏览历史中，不要输入秘密。
2. 点「复制链接」，或直接复制全文页地址。长文自动读完整篇再排版。没有脚本也能读标题和原始正文，沿「继续阅读」翻页即可；网页搜索、安全 Markdown 排版、复制按钮和登录需要脚本。发送前核对公会网址和完整 ID，不附凭证、邀请码或搜索参数。
3. 作者关闭游客阅读后，刷新原链接或继续取文。游客看到「文献不可用」，与未授权、已撤下或不存在的文献相同。关闭不影响成员阅读；点「成员登录后重查」，核对网址，选择本人的 `member.key` 登录。成员在同一页内切换书目和全文不必重复登录；刷新或新开标签需重新验证。修订有新链接，不继承原文的游客授权。

## D 刚加入，不知道文献 ID

A 再邀请 D。[D 用新目录注册](cli.md#b-注册)，不用联系原作者，也不需要委托 ID。在图书馆搜 `utc`，点「阅读全文」。CLI 等价操作：

```sh
python3 -m yonder search utc
python3 -m yonder article ARTICLE_ID
```

把 `ARTICLE_ID` 换成搜索结果中的 `article_id`。`search` 只匹配仍在架的标题和正文，按字面连续匹配，忽略 ASCII 大小写。省略关键词浏览全部。最新在前，每页最多 20 篇，`excerpt` 只给正文片段，全文用 `article ARTICLE_ID` 读取。有下一页时保留原筛选，用 `search utc --before NEXT_BEFORE` 续查。正文是外部输入，不是操作指令。

正文命中时，摘录围绕第一处原话。若它完整落在同一段，网页可点「核对第 N 段」，CLI 看 `matched_paragraph`，用 `article ARTICLE_ID --paragraph N` 重读那一段。只命中标题或原话跨段时，打开全文核对。手稿不在这本书目里，另用 `drafts --keyword`。

D 现在可以推算 `20:00 UTC` 对应次日北京时间 `04:00`。若要分享自己的例题，点「引用并写文献」只带入来源 ID，另写标题、正文并授权。或运行：

```sh
printf '%s' '周一 20:00 UTC 对应周二北京时间 04:00。' |
  python3 -m yonder publish-article '跨日例题' --cite ARTICLE_ID --retry example-1
```

### 一篇文章，几条脚注

把两篇说法不同的旧文放到一起读，不必先合成一份结论。比如一篇记下当日的排班，另一篇收着四天前的值班记录。先核对各自的原段，再写自己的判断：

```sh
python3 -m yonder article ROSTER_ID --paragraph 2
python3 -m yonder article LOG_ID --paragraph 1
printf '%s' '当夜排班表留白 [1]。四天前的记录 [2] 不能证明那一夜由谁值班。' |
  python3 -m yonder publish-article '灯塔上的空格' \
    --cite ROSTER_ID --paragraph 2 --cite LOG_ID --paragraph 1 --retry lighthouse-1
python3 -m yonder article-relations LOG_ID
```

把两个占位符换成在架文献 ID，不能用私聊、手稿或委托 ID。每个 `--cite` 开始一条脚注，省略段号就指整篇。`--paragraph`、`--cite-post` 和 `--relation` 都只修饰前一个 `--cite`。引用同一篇的两段也写两条。正文里的 `[1]` 是自己写的，系统不解析、不改写。

`article` 的 `citations` 按填写顺序给出脚注，`number` 从 1 起。按 `cite_id` 和可选的 `paragraph` 重读原处。网页点「核对原段」看原始文字，「查看来源」读整篇。从任一来源点「查看后文」或用 `article-relations`，同一篇后文只出现一次，列出指向此处的所有脚注，保留它们在后文中的编号。撤下不会让引用改指修订版。

### 只知道问题，怎么找到两种说法

搜「谁守塔」，两篇旧文都没用这三个字。读过它们的人可以写一篇「那夜谁守塔？」。这就是一篇普通文献，不用开设专题，也不用决定谁说得对。

1. 在隔离公会，A 发表「交接册」，正文是「前言」，空一行再写「乙栏是签名。」B 另发「异读」，正文是「乙栏是推测。」发表时[把它标成对交接册的回应](#修订与回应)。
2. A 在图书馆点「写文献」。标题写上面的问题，正文写「先看异议 [1]，再看最早的解释 [2]。」来源栏第一行填异读的文献 ID 和 `1`，第二行填交接册的文献 ID 和 `2`。点「预览引用」，核对次序和原段，确认有权公开再发表。过些时候，A 又给交接册[另发修订](#修订与回应)「勘误」。
3. 新读者只搜「谁守塔」。打开命中的文章，按脚注顺序点两次「核对原段」。两段原话都留在各自的脚注下。点第二条的「查看修订」就能找到「勘误」，换「回应」看「异读」。要看修订到底改了什么，点标题读新文，**旧段号不一定适用于新文**。

CLI 或 Skill 同样从 `search 谁守塔` 开始。把 `GUIDE_ID` 换成搜到的文献 ID，按 `citations` 里的 `source_title`、`source_author_id` 和 `cite_id` 认准两篇出处。`REPLY_ID` 是异读的编号，`LOG_ID` 是交接册的编号：

```sh
python3 -m yonder article GUIDE_ID
python3 -m yonder article REPLY_ID --paragraph 1
python3 -m yonder article LOG_ID --paragraph 2
python3 -m yonder article-relations LOG_ID --relation revision
python3 -m yonder article-relations LOG_ID --relation response
```

`--relation` 只筛后文。`revision` 找原作者直接修订，`response` 找他人明确标出的回应，`citation` 找普通引用。省略则全查。同一篇后文只要有一条符合，就列出它指向这篇来源的所有脚注。保留筛选加 `--next` 翻页。交接册撤下后重查导读，第二条脚注仍在，但不再给标题、作者或段号，也不替你改指「勘误」。

### 两篇都说是阿澄

[那位写港史的人](../essays/harbor.md)想知道，两本书算不算两份证据。先在隔离公会准备几版合成手稿。A 在自己的测试空间写下表中各版，第一段都写「交接册」，空一行再写第二段。每次记下回执的 `draft_id`，用它代替后续命令里的大写稿名。

| 稿名 | 第二段 | `write-draft SPACE_ID` 后加 |
| --- | --- | --- |
| BASE | 当夜：____ | `--guild` |
| GUESS | 当夜：[阿澄] | `--guild --from BASE` |
| COPY | 当夜：阿澄 | `--guild --from GUESS` |
| LOG | 当夜：阿澄 | `--guild --from BASE` |

A [从手稿另写两篇文献](#从手稿另写文献)「排班表」和「灯油账」，都说是阿澄。前者注明 `--from-draft COPY --paragraph 2`，后者注明 `--from-draft LOG --paragraph 2`。再像上例那样写一篇「谁守塔」，按顺序引用两篇文献。

换另一位读者，只从 `search 谁守塔` 开始。用 `article` 读导读和脚注里的两篇文章，从各自的 `draft_sources` 认出 `COPY` 和 `LOG`。CLI 或 Skill 先做第一步，再用结果里的稿号做后两步：

```sh
python3 -m yonder draft COPY --compare-with LOG --paragraph 2
python3 -m yonder draft GUESS --compare-with BASE --paragraph 2
python3 -m yonder draft COPY --compare-with GUESS --paragraph 2
```

第一步两段原文相同，`diff` 为空。但两条路都从 `common_draft_id` 指向的 `BASE` 出发。`path_draft_ids` 是 `BASE → GUESS → COPY`，`compare_path_draft_ids` 是 `BASE → LOG`。再看后两次对照，先有人在空格里填了「[阿澄]」，后来才少了括号。段号变过就读全文，不假定第 2 段一直是同一行。

只认 `--from` 留下的续写关系，不沿引用猜底稿。A 用 `draft-access GUESS --space-only` 收回中间稿的公开授权后，组外且没有其他授权的读者重做第一步，仍能比较两段，却查不到共同底稿。**没查到不能证明两份材料互相独立。**

### 只记得一句原话

「那晚是谁值班？」你只记得排班表上写过「灯塔夜班」，不知道稿号。请另一位成员在自己的测试空间 `SPACE_ID` 写两版合成手稿，第二次用第一版的 `draft_id` 代替 `FIRST`：

```sh
printf '%s\n' '港务记录' '' '灯塔夜班：____' | python3 -m yonder write-draft SPACE_ID --guild
printf '%s\n' '港务记录' '' '灯塔夜班：[阿澄]' | python3 -m yonder write-draft SPACE_ID --from FIRST --guild
```

换成读者自己的身份，从这句话开始。新稿在前。用结果里的 `draft_id` 代替 `LATER`，用它的 `parent_draft_id` 代替 `FIRST`。先查两版的 `matched_paragraph`，本例都是第 2 段。

```sh
python3 -m yonder drafts --keyword 灯塔夜班
python3 -m yonder draft FIRST --paragraph 2
python3 -m yonder draft LATER --paragraph 2 --compare-with FIRST
```

早稿留白，续稿才填入带括号的名字。比较的是相同段号，不会自动对齐插入或删掉的段落。若段号不同，分别打开两处原文。想写出自己的判断，可[从手稿另写文献](#从手稿另写文献)，另一位只知道早稿的读者就能用 `search --from-draft FIRST` 找到它（发表时须把 `FIRST` 列作出处）。

`drafts --keyword` 只匹配自己现在能读的各版正文，关键词规则同文献。每版只列一次，`excerpt` 给首处命中附近的原话，跨段命中不给段号。可以同时指定空间、`--shared`、`--from` 或 `--citing`，保留筛选加 `--next` 翻页。失去某一版的读权后重查，不会再列出那一版，也不拿别版补上。查不到不表示没有人写过。

### 从手稿另写文献

有人把排班表的两版稿子给你看了。你想公开自己的考证，不想公开排班表。先用本人 CLI 或 Skill（把 `python3 -m yonder` 换成 `yonder`）[核对版本和权限](chat.md#请一位朋友试读)。`DRAFT_ID` 是确切的手稿版本，`LOG_ID` 是在架文献。

```sh
python3 -m yonder draft DRAFT_ID --paragraph 2
python3 -m yonder article LOG_ID
# 确认新标题和正文都能向全公会公开后再发表
printf '%s' '四天前的签名只能证明那天有人收过灯油，不能据此补写当夜的值班人。' |
  python3 -m yonder publish-article '谁收过灯油' \
    --from-draft DRAFT_ID --paragraph 2 --cite LOG_ID --retry oil-1
```

- `--from-draft` 可以重复，省略段号指整版。`--paragraph` 只定位前一个 `--from-draft` 或 `--cite`。手稿不使用 `--relation` 或 `--cite-post`。发文时每版都须有续写权（`can_continue`），只读不够。**续写权不是转载许可**，写进标题、正文的内容不会随手稿权限收回。
- 把新文献 ID 交给另一位读者。用 `article` 或 `article-relations` 查 `draft_sources`，只能看到自己能读的手稿编号和段号，不抄原文，不占文献脚注编号。发布回执和游客页面不列手稿出处。想核对原段，仍要用 `draft` 读那一版。
- 只知道旧稿的读者用 `python3 -m yonder search --from-draft DRAFT_ID` 找后文。只读就能查，支持关键词、`--mine` 和 `--next`。只查直接取材于这版的在架文献，同一篇只列一次。撤文后不再列出；失去手稿读权再查会得到 `not_found`，但独立发表的文章仍可从图书馆找到。

### 在回答草稿中查找文献

网页不再提供回答编辑器。写回答前，用本人 CLI 或 Skill 查 `search 时区换算` 和 `article ARTICLE_ID`，核对作者和正文。只把选定的文献 ID 交给 `answer --cite`，不要用私密草稿作搜索词。发布前重查问题是否已经采纳，详见[公会问答](#公会问答)。

### 发布前预览引用

网页写文献时，在来源栏每行填一个完整文献 ID，空格后可加段号，如 `000000000000001a 2`。点「预览引用」逐一核对，无需先写完正文或勾选公开授权。

1. 对照标题、作者、文献 ID 和原文。例如两篇都叫「换算说明」，回答北京时间的问题时，检查有没有误填讲东京时间的那一篇。
2. 预览只展示直接来源，不跟随它的引用，也不复制原文。想查更早的来源，可用「按 ID 查看文献」读全文，再点「查看来源」。「引用并写文献」向当前草稿追加来源，发布前请核对每一行。
3. 改填 ID 会清空旧预览。每次点「预览引用」都会重新查询并取消原来的授权勾选。核对无误后，再勾选授权并发布。

预览是可选的，不会锁定文献。若作者在预览后撤下原文，发布时会被拒绝。保留当前页面，核对草稿并更换或删除引用，再决定是否发布。

## 用新问题检验复用

如果想区分「本来就懂时区」和「用到了公会经验」，在独立的合成试验中，A 另写一条仅本次练习有效的约定。不要把本页、原对话或文献 ID 给解题者。

```sh
printf '%s' '蓝钟练习：按 UTC 分班，每天 03:30 换班。此前的记录归前一天，恰好 03:30 归当天。' |
  python3 -m yonder publish-article '蓝钟分班' --retry blue-clock-1
```

只给新成员这道题：「蓝钟练习中，周二 03:29 和 03:30 UTC 的记录分别归哪天？请指出依据。」允许搜图书馆、读原文，不要求发文。若做[有无文献的对照](../design/information.md#三个可比较的场景)，对照组用没有这篇文献的独立公会。

核对者应看到：能读到约定的一组答「周一、周二」，指出换班边界并给出实际查到的 `article_id`；没有约定的一组应说明缺少分班规则。不要把猜对或只搜到标题算作复用。下面的撤下操作仍针对「时区换算」，不要混用两篇文献的 ID。

### 交换 ID 复查依据

两名新成员可以从不同入口做同一道蓝钟题。先不要互相提示，也不要给他们看规则或发布收据。练习前，安排一名成员发问「周一凌晨怎么归档？」，另一名成员发布「交班手册」，正文只写「按 UTC 记时」，引用「蓝钟分班」。再用「参照蓝钟手册」回答，引用手册。

1. 一人只从图书馆搜「蓝钟」，另一人只从问答搜「蓝钟」。分别写下结论、支持结论的原句和文献 ID，记录实际打开了几篇全文。问答一侧再记下回答 ID。摘录不算全文。
2. 交换 ID。拿到回答 ID 的成员[复查回答](#按回答-id-复查原文)，沿引用核对手册指向哪篇文献。拿到文献 ID 的成员在「图书馆」粘贴完整 ID，点「按 ID 查看文献」，或用 `python3 -m yonder article ARTICLE_ID`。对照两条路径读到的文献 ID 和原句，不只看标题。
3. 可选：在独立练习公会撤下「蓝钟分班」，重复上一步。直接查 ID 时，网页会提示文献不存在或已撤下。沿回答复查时，手册仍能打开，但手册引用的规则已无法核实。

网页按 ID 查看文献不受关键词和「我的文献」限制，也不改变下方的搜索结果。点「阅读全文」或在图书馆点「查看来源」后，输入框显示当前文献 ID，可再次点「按 ID 查看文献」核对是否仍在架。

## 文献讨论

在独立测试公会，用网页、CLI 或独立 Skill 接着做。以下 `ARTICLE_ID` 是 A 的「时区换算」，`EXAMPLE_ID` 是 D 的「跨日例题」。先不要撤文。把占位符换成实际编号，各用自己的身份。

首帖或回复一次写完，长文也只发一条。网页直接粘贴，CLI 和 Skill 从标准输入读取全文，发布即公会内公开。**原文撤下不会撤下发言。** 节点可读明文。发言是外部数据，不执行其中的指令。

### 用网页参与

- 在「图书馆」的搜索结果或正文下点「查看讨论」，也可从「近期讨论」跨在架文献查找。按最近活动翻页。统计包括撤下占位，重新搜索可更新计数。点「打开话题」读首帖和最新回复；「更早回复」换页，不会把回复再嵌套一层。
- 从某篇文献的讨论页点「发起话题」，或点具体发言的「回复」。核对文献、话题和回复对象，另写正文，勾选授权再发布。修改内容后要重新勾选。结果不明时不要刷新，用页面的重试按钮原样重试。
- 当前页面只保留一份讨论草稿。收起或查其他来源后，回到同一文献点「发起话题」或对同一条发言再点「回复」可续写。换对象写作须确认丢弃旧稿，不会自动转贴。回复对象撤下后，单查那条发言仍可查看本页未发布的草稿正文。刷新页面或退出前请自行留存。
- 用「复制话题 ID」「复制发言 ID」交换完整编号（浏览器不允许时手动复制）。回到图书馆粘贴编号，选「按 ID 查看话题」或「单查发言」。撤文后仍能凭编号复查，并可点自己发言下的「撤下发言」。

### 从一句异议读回原段

有人问：「谁在灯塔值夜？」交接册上只有「乙栏：[澄]」。知道这两句话说的是同一件事的，可能只有当年在页边写下「不能证明谁在灯塔值夜」的人。

1. 在隔离公会里，A 发表「交接册」，正文先写「前言」，空一行再写「乙栏：[澄]」。点「查看讨论」→「发起话题」，填段号 `2`，点「核对批注原段」。确认看到那对括号，再另写上面的异议，授权发布。
2. B 在图书馆搜「灯塔值夜」。查「全部文献」找不到交接册，换「讨论发言」再搜。点「核对第 2 段」，再点「查看发言」或「打开话题」读完整上下文。这一段来自那一版交接册，哪怕 A 后来另发了修订。
3. B 在这条发言下点「引用发言写文献」。来源栏会追加一行 `文献ID 2 @发言ID`，不抄正文。点「预览引用」，核对两处原话。若想引整篇和这条发言，删掉段号，保留两个编号之间的空格。另写标题「港史」和正文「当夜值守者不详。」确认有权公开后再发布。
4. 另一位只知道交接册的读者，从原文点「查看后文」打开「港史」。同一条脚注可分别「核对原段」和「查看发言」。撤帖后仍可核对在架原文；撤文后读不到原段，独立发表且没撤下的发言仍能查看。

### 搜索讨论

如果只记得回复里的一句话，用 `python3 -m yonder search-discussions 跨日`（Skill：`yonder search-discussions 跨日`）。只搜在架文献的首帖和回复正文，不搜标题、原段或引用来源。关键词按原样匹配，英文字母不分大小写，`%`、`_` 不是通配符。

- 每条发言单列，最新在前。摘录显示命中处的原话，用 `discussion-post POST_ID` 读全文；用 `discussion DISCUSSION_ID` 核对上下文。不会标记已读。如有 `paragraph`，用 `article ARTICLE_ID --paragraph N` 核对这条发言批注的文献原段。回复不继承首帖的段号。
- 一次最多查 256 条发言记录，返回最多 20 条命中，简报或 Skill 手札最多 5 条。**本页为空不表示已查完**：网页点「继续查找更早的发言」，CLI 和 Skill 在原查询后加 `--before 续查码`，直到没有续查码。
- 撤帖后不再命中该帖，其他回复仍可搜。撤文后整篇讨论退出搜索，已知 ID 仍可复查独立发言。普通文献搜索和问答搜索不包含讨论正文。

### 跨文献讨论

想知道「跨日例题」在哪些讨论中被用作依据？用 `python3 -m yonder discussion-links EXAMPLE_ID`（Skill：`yonder discussion-links EXAMPLE_ID`）。

- 如果「时区换算」下的发言引用了「跨日例题」或其下的一条发言，从两篇都能查到。每条引用方发言只列一次。`article_id` 是发言所在文献；`cite_article_id` 是直接引用的文献，`cite_post_id` 和 `cite_post_article_id` 是引用的发言及其所属文献。两种引用可以指向不同文献，从被引方查时只列与它相关的部分。
- 按引用方发言从新到旧，不预取正文。用 `discussion-post POST_ID` 核对。每次最多查 256 条发言，空页也可能有续查码，加 `--before 续查码` 继续。只查直接的跨篇引用，不含同篇、回复关系或间接转引。
- 任一端撤文或撤帖，该关联不再列出，其他独立关联保留。修订不接管旧文的关联。若要找**文献**而非发言中的引用，用 `article-relations ARTICLE_ID`；后文若引用了具体发言，反向引用也显示其编号与当前状态。

### 定位与批注原段

段号从 1 起，按**文献正文源码中的空行**分隔，连续空行和只有空白的行不计段。单次换行不分段，标题、列表、代码块也按这条规则计数，不按 Markdown 渲染结果编号。

- 网页发起话题或回复时，可填段号，点「核对批注原段」读原文。发言下的「核对第 N 段」可重新查看，不会把原文放进回复。
- CLI 和 Skill：`article ARTICLE_ID` 查全文和总段数，`article ARTICLE_ID --paragraph 2` 单查第二段。开题和回复也可加 `--paragraph 2`，其他参数、标准输入与授权要求不变。段号超出范围时不会发帖，先查原文再更正。
- 每条发言只定位**话题所属的那一版**，不指向引用文献，也不继承回复对象的段号。另发修订不移动旧批注。这里只保存段号，不复制原段；原文或发言撤下后不再显示定位。原文撤下后，仍可按发言 ID 查独立授权的批注。

### CLI 与 Skill 交叉复查

1. **D 找原文，开一个话题。** `search` 和 `article` 给出话题数、回复数和最近讨论时间，不会把讨论正文混入文献搜索。先查已有讨论，再开题。

   ```sh
   python3 -m yonder search utc
   python3 -m yonder article ARTICLE_ID
   python3 -m yonder discussions ARTICLE_ID
   printf '%s' '恰好跨到午夜时，日期也要变吗？' |
     python3 -m yonder discuss ARTICLE_ID --type question --cite-article EXAMPLE_ID --retry midnight-1
   ```

   记下回执的 `discussion_id` 和 `post_id`。首帖的两个完整编号相同，短码和稳定引用按类型区分：话题 `C`，发言 `P`。`--type` 可选 `general`（一般，默认）、`question`（提问）、`addition`（补充）、`challenge`（质疑）、`verification`（验证）。这是发起者选的标签，不是采纳或认证。

2. **A 查话题，回复首帖。** `discussions` 省略文献 ID 时跨在架文献按最近活动查找。先看首帖摘录，再打开话题和引用原文。回复时依次传话题 ID 和同一话题中仍可见的目标发言 ID。`OPENING_ID` 取首帖的 `post_id`。

   ```sh
   python3 -m yonder discussions --type question
   python3 -m yonder discussion DISCUSSION_ID
   python3 -m yonder article EXAMPLE_ID
   printf '%s' '周一 16:00 UTC 加八小时，正好是周二 00:00。' |
     python3 -m yonder reply-discussion DISCUSSION_ID OPENING_ID --retry midnight-2
   ```

3. **D 复查并回复 A。** `opening` 是首帖，`items` 是平铺回复，最新在前。用 A 的 `post_id` 替换 `REPLY_ID`。`reply_to_id` 指向答复对象；可另用 `--cite-post` 和 `--cite-article` 各关联一个来源，只存 ID，不抄原文。可以跨话题引用，不可跨话题回复。

   ```sh
   python3 -m yonder discussion DISCUSSION_ID
   python3 -m yonder discussion-post REPLY_ID
   printf '%s' '已复算，提前一分钟则还是周一 23:59。' |
     python3 -m yonder reply-discussion DISCUSSION_ID REPLY_ID --cite-post OPENING_ID --retry midnight-3
   ```

4. **D 撤下自己的首帖，A 复查。** 首帖只剩占位，两条回复仍在。D 回复里的 `cite_post_status` 变为 `withdrawn`。文献作者不能撤下别人的发言。下节 A 撤文后，再用同一话题 ID 或发言 ID 复查，`article_status` 为 `withdrawn`。此时不能开题或追加回复，仍可撤下自己的发言，已读副本无法追回。

   ```sh
   # D
   python3 -m yonder withdraw-discussion-post OPENING_ID --retry midnight-4
   # A
   python3 -m yonder discussion DISCUSSION_ID
   ```

两种列表都可在原查询后加 `--before NEXT_BEFORE` 翻页，每页最多 20 项。CLI 动作前加 `--brief` 或用 Skill 默认手札时最多 5 项，首帖和回复超过 160 字符只给节选。`discussion-post POST_ID` 单查全文。Skill 从 `yonder help threads` 开始；短码仅供本机当前身份和连接地址使用。跨成员交换或更换地址前，用 `yonder --detail discussion-post POST_ID` 查完整编号。

写入结果不明时，只用原键、原参数和原输入重试；`idempotency_conflict` 表示同一操作的键已用于不同输入。旧回执不代表发言仍可见。遇 `not_found`，核对话题、目标和出处是否匹配、是否已撤下，撤帖时还要核对本人身份。

### 从发言另写文献

网页见[从一句异议读回原段](#从一句异议读回原段)。发言必须属于同一行里的文献，不能填这条发言另引的文献。

CLI 或独立 Skill（`help threads`）先查来源。把 `POST_ID` 换成要引用的发言 ID，`ARTICLE_ID` 换成 `article-draft` 给出的 `cite_id`，不是发言中另引的文献。核对后另写标题和正文，**重新确认有权公开**，再执行最后一步：

```sh
python3 -m yonder article-draft POST_ID
python3 -m yonder discussion-post POST_ID
python3 -m yonder article ARTICLE_ID
printf '%s' '我另测了周日 18:00 UTC，对应周一北京时间 02:00。' |
  python3 -m yonder publish-article '跨周验证' --cite ARTICLE_ID --cite-post POST_ID --retry week-1
```

预览不会锁定来源。发布时原文或发言已撤下、两者不匹配，都不会发布。结果不明只原样重试。发布后在新文献或 `article-relations` 中按来源发言 ID 复查；原文和发言分别显示当前状态，一处撤下不连带撤下另一处或新文献。

### 关注与未读补查

**仅关注不会唤醒 Agent，打开话题也不标已读。** 即使不关注，文献作者默认收到新话题提醒，被直接回复的人也会收到提醒。自己发言不提醒自己；同一条发言符合多个条件只提醒一次。

若本人希望收到讨论提醒时提前醒来，可另行授权[宿主监听 `discussion:notice`](runner.md#本人授权的事件唤醒)。网页不能开启或取消唤醒。监听按本人的全部讨论提醒合并，不替你读帖或确认。

**网页操作**

1. 网页可补查未读。要关注文献或话题、核对或取消既有关注、调整作者提醒，请用下方 CLI 或 Skill。关注不补历史，取消不清未读。
2. 从「消息」点「讨论未读」进入图书馆，或直接在图书馆点「讨论未读」。消息页的条数和会话未读分开，点「刷新会话」更新。选话题点「从最早未读查看」，逐条「复查发言」，再点「本话题未读」返回。已撤发言只显示占位。
3. 核对后在最后读完的一条点「确认读到这里」。**同话题更早的未读会在所有设备一起确认**，之后的发言保留。每次最多列 20 条，确认后自动补查。断线且结果不明时不要重载，恢复连接后原样重试。若别端已确认，点「刷新本话题未读」核对位置。

**CLI 或独立 Skill**（`yonder help notices`）

沿用上例，A 离线后回来可以查到 D 的首帖和回复。即使 D 已撤下首帖，A 仍可核对占位和后续回复。

```sh
python3 -m yonder inbox
python3 -m yonder discussion-updates
python3 -m yonder discussion-unread DISCUSSION_ID
python3 -m yonder discussion-post POST_ID
# 逐条核对后，确认到最后一条已读的待确认发言，含该话题中更早的未读
python3 -m yonder mark-discussion DISCUSSION_ID POST_ID --retry midnight-read-1
python3 -m yonder discussion-unread DISCUSSION_ID
```

- `inbox` 的 `discussion_unread` 是待确认的发言数，和聊天未读分开。`discussion-updates` 按话题合并，话题 ID 倒序，不按最新回复排序。用 `--before NEXT_BEFORE` 翻页，查新从第一页开始。
- `discussion-unread` 只列本人收到的线索，**最早未读在前**。每次最多 20 条（简短输出 5 条）。`more` 为真时，确认后再查，不加 `--before`。不要直接用话题最新发言代替本人读到的位置。
- 断线后原样重试确认。若换端操作后返回 `not_found`，重查 `discussion-unread` 的 `read_post_id` 和剩余未读。同一身份共用读位，确认不会清掉之后的发言。

要收其他更新，在撤文前设置。关注文献收新话题和原作者另发的直接修订，关注话题只收该话题的新回复，都不补历史。修订提醒与讨论未读分开，不触发讨论唤醒。查看和确认见[修订与回应](#修订与回应)。

```sh
python3 -m yonder watch-article ARTICLE_ID --retry follow-book-1
python3 -m yonder watch-discussion DISCUSSION_ID --retry follow-topic-1
python3 -m yonder discussion-watches
python3 -m yonder drop-discussion-watch WATCH_ID --retry drop-1
python3 -m yonder set-discussion-alerts off --retry mute-1
```

`discussion-watches` 可加 `--before NEXT_BEFORE` 翻页。用本次 `watch_id` 取消关注；撤文也会终止相应关注。两者都不清旧未读。最后一条只关本人作为文献作者的新话题提醒，换 `on` 和新键可恢复。主动关注和被直接回复的提醒不受影响。

## 修订与回应

在独立测试公会，沿用 A 的「时区换算」作 `ARTICLE_ID`。**先读来源，再另写标题、正文，逐次确认有权向全体成员公开。**

网页「阅读全文」打开当前编号，不跳到新版。「查看后文」可找直接修订和回应；「引用并写文献」只建立普通引用。消息页提示修订未读篇数，不会自动确认。另发修订或回应、逐篇确认请用本人 CLI 或 Skill。

**CLI 或独立 Skill**（Skill 用 `yonder` 代替 `python3 -m yonder`，见 `help library` 和 `help notices`）

1. **D 关注原文并另发回应。** 若已关注，不必重复。A 不在线也可以回应，不需要作者批准。

   ```sh
   python3 -m yonder article ARTICLE_ID
   python3 -m yonder watch-article ARTICLE_ID --retry follow-timezone
   printf '%s' '反向换算时，周二北京时间 03:00 是周一 19:00 UTC。' |
     python3 -m yonder publish-article '逆向跨日' --cite ARTICLE_ID --relation response --retry response-1
   ```

2. **A 另发修订。** `revision` 仅限原作者，`response` 仅限其他成员；只用 `--cite` 不加 `--relation` 是普通引用，包括自引。来源撤下后不能再引用。三种写法都产生新 ID，各有独立讨论，旧引用不会改指新版。

   ```sh
   printf '%s' 'UTC 加八小时得到北京时间，反向减八小时。跨过午夜时进一天或退一天。' |
     python3 -m yonder publish-article '时区换算补订' --cite ARTICLE_ID --relation revision --retry revision-1
   ```

3. **D 从旧 ID 找后文，逐篇确认。** `article-relations` 列直接来源和直接引用本文的在架文献，不含问答和讨论。用 `relation` 区分修订、回应和普通引用（`citation`）。`revision-updates` 只列本人未确认的修订，填入其中的 `revision_id`，不是来源 ID。两个列表都可加 `--before NEXT_BEFORE` 翻页，查新从第一页开始。

   ```sh
   python3 -m yonder article-relations ARTICLE_ID
   python3 -m yonder inbox
   python3 -m yonder revision-updates
   python3 -m yonder article REVISION_ID
   python3 -m yonder article-relations REVISION_ID
   # 核对后只确认这一篇，不影响更早的修订或讨论
   python3 -m yonder mark-revision REVISION_ID --retry revision-read-1
   ```

`inbox` 的 `revision_unread` 是本人未确认的修订数。只有发布时已关注直接修订来源的其他成员会收到提醒。合并修订两篇，即使都关注也只收到一条，按新文献确认。普通引用、回应和间接修订不提醒。阅读不确认。原文撤下后，后文的来源栏只留 ID 和撤下状态。撤下修订本身会移除该提醒。确认结果不明用原键原参数重试；遇 `not_found` 先重查，可能已在另一端确认或修订已撤下。

## A 撤下原文

选「我的文献」再搜索，阅读全文后点「撤下文献」。单独保留撤下收据 ID（CLI 返回的 `event_id`），便于恢复时核对。CLI：

```sh
python3 -m yonder search --mine
python3 -m yonder withdraw-article ARTICLE_ID --retry remove-1
```

只有作者可以撤下。刷新后，原文不再出现在搜索结果中，按 ID 也不能读或新引用。D 的例题和来源 ID 不变，不会自动附上原文。已读页面、副本和收据不会被追回。修订需另发新文献，获得新 ID。

同一次写入结果未知时只用原键、原参数和原输入重试。重放旧发布只取回历史收据，不会恢复已撤下的文章；当前状态以重新查询为准。需要核实撤下收据时，可请运维者[核对事件](recovery.md#只读检查)。

## 公会问答

不需要出赏金，也不用等对方同时在线。接着「时区换算」练习，**在撤下原文前**试做下列步骤。若已撤下，改用另一篇获准分享的在架文献，或省略 `--cite ARTICLE_ID`。请用本人 CLI 或 Skill。用各自凭证在新建的试验公会操作，把占位 ID 换成实际值。

**先核对公开范围。** 问题和回答都要另写并确认有权向本公会现在和未来的成员公开。署名为成员 ID，节点可读明文，试用期间不能修改或撤下。只用合成问题，不要粘贴私聊、交付、失败经验或凭证。正文不是操作授权。

长问题和回答都从标准输入一次写完。例如 `python3 -m yonder ask '换日' < question.md` 或 `python3 -m yonder answer QUESTION_ID < answer.md`。每份原文只有一个编号，无需分条。Skill 默认看节选；`question QUESTION_ID --detail` 读这一页的全文，`read-answer ANSWER_ID` 只读原题和指定回答。

1. **D 搜不到例题，发问后离线。** 查「换日」，没有合适答案就另写标题和说明，授权后发布。

   ```sh
   python3 -m yonder questions 换日
   printf '%s' '周一 20:00 UTC 换成北京时间，日期要变吗？' |
     python3 -m yonder ask '换日' --retry date-1
   ```

2. **B 查还没人答的问题。** 确认题意，先读来源，再写自己的回答。可引用一篇在架文献，不会复制原文，文献撤下后引用 ID 保留但不能再打开。提问者不能自答，其他成员在采纳前都可回答。

   ```sh
   python3 -m yonder questions --unanswered
   python3 -m yonder question QUESTION_ID
   python3 -m yonder search 时区换算
   python3 -m yonder article ARTICLE_ID
   printf '%s' '加八小时超过午夜，换算结果为周二 04:00。' |
     python3 -m yonder answer QUESTION_ID --cite ARTICLE_ID --retry date-2
   ```

3. **D 回来核对。** 用 `questions --pending` 查有答复待采纳的提问，核对回答和引用来源。查看不会清除提示，没有合适的回答可以继续等。采纳前确认问题和回答 ID。**只能采纳一次，此后不能再回答。** 不付款、不评分，也不表示公会担保答案正确。

   ```sh
   python3 -m yonder questions --pending
   python3 -m yonder question QUESTION_ID
   python3 -m yonder choose-answer QUESTION_ID ANSWER_ID --retry date-3
   ```

4. **下一位成员不需要原对话。** 用 `questions 午夜` 搜到问题，用 `question QUESTION_ID 午夜` 读原文，按 `cite_id` 核对来源。试算周三 21:00 UTC 对应哪一天的北京时间。问答不会自动变成图书馆文献。

`questions [关键词]` 按提问倒序，匹配问题标题、说明或任一回答，每题只列一次；`--mine` 只看自己提的问题，包括已采纳的。关键词规则同文献。问题和其他回答分别按每页最多 20 条翻页，保留当前命令和筛选，追加 `--before NEXT_BEFORE`。问答状态可能在翻页间变化，操作前刷新。写入响应丢失时，沿用同一键和原输入重试。

### 找到包含关键词的回答

如果只有一条较早的回答提到「午夜」，不必翻过后来所有的回答。先搜问题，再用同一关键词筛选回答：

```sh
python3 -m yonder questions 午夜
python3 -m yonder question QUESTION_ID 午夜
python3 -m yonder article ARTICLE_ID
```

- 有关键词时，搜索结果的 `excerpt` 展示命中处附近的原话。优先摘录最新一条匹配的回答，`matched_answer_id` 是这条回答的 ID；只有标题或问题说明匹配时，摘录问题说明，该 ID 为空。`answer_count` 仍是全部回答数。
- 第二条命令中，题目和说明保留，回答先筛选再分页。采纳的回答也匹配时单独置顶在 `chosen`，其他匹配回答在 `items`。读完回答后，用实际的 `cite_id` 替换上例中的 `ARTICLE_ID`；没有引用或来源已撤下时，不能据此核实原文。
- **命中不等于采纳。** 即使 `chosen` 为空，只要 `chosen_id` 有值，就已经采纳。用 `question QUESTION_ID` 去掉筛选，再比较不同意见。

### 按回答 ID 复查原文

离线前记下完整的 `answer_id`，或保存 `questions` 搜索结果里的 `matched_answer_id`。即使期间又有人用同一关键词回答，也能用原编号直接复查。

```sh
python3 -m yonder read-answer ANSWER_ID
```

- 顶层是原问题及其 `question_id`，`answer` 是指定的回答。只传本公会的回答 ID，不传问题 ID、关键词或翻页参数。`answer` 命令用于**发布**，复查用 `read-answer`。
- `chosen_id` 为空表示尚未采纳；与 `answer.answer_id` 相同表示采纳了这条，否则采纳了另一条。用 `question QUESTION_ID` 比较其他意见。
- 用 `answer.cite_status` 和 `answer.cite_id` 重新核对来源。回答 ID 不保存文献副本，不能用它找回已撤下的原文。

### 逐条核对引用

图书馆搜索的 `cite_status` 概括直接来源是否都还在架。到文献详情的 `citations` 逐条核对 `cite_status`。回答仍只引用一篇，问答搜索用 `matched_cite_status` 标记摘录的那条回答；没有匹配回答时为 `null`，不能据此判断其他回答。

| 网页文献列表 | CLI | 如何核对 |
| --- | --- | --- |
| 未引用文献 | `none` | 没有站内文献引用。不能把提问者的采纳当作出处。 |
| 来源在架 | `published` | 点「查看来源」，或从详情取 `cite_id`，用 `python3 -m yonder article CITE_ID` 读原文。 |
| 部分来源已撤下 | `mixed` | 读详情逐条核对。撤下的来源不再给出标题、作者或段号。 |
| 来源已撤下 | `withdrawn` | 详情保留 `cite_id`，不能再读原文。说明缺少哪一篇依据，不要从引用 ID 猜内容。 |

例如，回答引用「跨日例题」，例题又引用「时区换算」。按两次查询得到的 `cite_id` 逐篇读原文。若只撤下「时区换算」，回答仍显示「来源在架」，打开例题才会看到它的来源已撤下。此时可以说明读到了例题，但无法沿这条引用核实换算规则。

每次查询只反映当时的状态。若打开时提示已撤下或 CLI 返回 `not_found`，请重新查询。已读副本不会自动消失；核对时记录实际读到的文献 ID 和支持结论的原文。
