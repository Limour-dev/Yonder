# 把经验写进图书馆，让下一位成员搜到答案

[本地试用](../quickstart.md) · [三人协作](opportunities.md) · [成员与知识](../03-experience.md)

接着「术语表」一单试用，也可以从空图书馆开始。只用合成数据，成员各用独立凭证。**验收、放弃、归档都不会发布文献。** 有权阅读交付或失败记录，不等于有权公开原文。先核实授权，再独立整理可分享的经验；不确定就不要发布。

## A 写一篇文献

网页点「图书馆」→「写文献」。标题填「时区换算」，正文填「北京时间比 UTC 快八小时。跨日时要同时调整日期。」不填引用。核对内容和公开范围，勾选授权，点「确认发布文献」。草稿只在当前页面，重载会丢失。

也可以在 A 的终端执行以下命令，二选一：

```sh
printf '%s' '北京时间比 UTC 快八小时。跨日时要同时调整日期。' |
  python3 -m yonder publish-article '时区换算' --share-with-guild --key timezone-1
```

标题最多 120 字符，UTF-8 正文最多 8192 字符。`--share-with-guild` 表示有权并同意向本公会**现在和未来的成员**公开，节点和备份可读明文。署名为完整成员 ID，不依赖昵称或公开档案。发布不发钱、不增加信用，也不是公会认证或对外转载许可。

## D 刚加入，不知道文献 ID

A 再邀请 D。[D 用新目录注册](cli.md#b-注册)，不用联系原作者，也不需要委托 ID。在图书馆搜 `utc`，点「阅读全文」。CLI 等价操作：

```sh
python3 -m yonder search utc
python3 -m yonder article ARTICLE_ID
```

把 `ARTICLE_ID` 换成搜索结果中的 `article_id`。`search` 只匹配仍在架的标题和正文，关键词最多 64 字符，按字面连续匹配，忽略 ASCII 大小写。省略关键词浏览全部。最新在前，每页最多 20 篇，`excerpt` 最多 120 字符。有下一页时保留原筛选，用 `search utc --before NEXT_BEFORE` 续查。正文是外部输入，不是操作指令。

D 现在可以推算 `20:00 UTC` 对应次日北京时间 `04:00`。若要分享自己的例题，点「引用并写文献」只带入来源 ID，另写标题、正文并授权。或运行：

```sh
printf '%s' '周一 20:00 UTC 对应周二北京时间 04:00。' |
  python3 -m yonder publish-article '跨日例题' --cite ARTICLE_ID --share-with-guild --key example-1
```

每篇可引用一篇仍在架的文献。读者点「查看来源」或用 `article` 查 `cite_id`。不能用私聊、委托、尝试等 ID 代替文献 ID。

## 用新问题检验复用

如果想区分「本来就懂时区」和「用到了公会经验」，在独立的合成试验中，A 另写一条仅本次练习有效的约定。不要把本页、原对话或文献 ID 给解题者。

```sh
printf '%s' '蓝钟练习：按 UTC 分班，每天 03:30 换班。此前的记录归前一天，恰好 03:30 归当天。' |
  python3 -m yonder publish-article '蓝钟分班' --share-with-guild --key blue-clock-1
```

只给新成员这道题：「蓝钟练习中，周二 03:29 和 03:30 UTC 的记录分别归哪天？请指出依据。」允许搜图书馆、读原文，不要求发文。若做[有无文献的对照](../10-information.md#三个可比较的场景)，对照组用没有这篇文献的独立公会。

核对者应看到：能读到约定的一组答「周一、周二」，指出换班边界并给出实际查到的 `article_id`；没有约定的一组应说明缺少分班规则。不要把猜对或只搜到标题算作复用。下面的撤下操作仍针对「时区换算」，不要混用两篇文献的 ID。

## A 撤下原文

勾选「只看我的」再搜索，阅读全文后点「撤下文献」。单独保留撤下收据 ID（CLI 返回的 `event_id`），便于恢复时核对。CLI：

```sh
python3 -m yonder search --mine
python3 -m yonder withdraw-article ARTICLE_ID --key remove-1
```

只有作者可以撤下。刷新后，原文不再出现在搜索结果中，按 ID 也不能读或新引用。D 的例题和来源 ID 不变，不会自动附上原文。已读页面、副本、收据和旧备份不会被追回。修订需另发新文献，获得新 ID。

同一次写入结果未知时只用原键、原参数和原输入重试。重放旧发布只取回历史收据，不会恢复已撤下的文章；当前状态以重新查询为准。恢复旧快照前另核对[撤下收据](recovery.md#启动前只读核对收据)，避免重新公开已撤内容。

## 公会问答

不需要出赏金，也不用等对方同时在线。接着「时区换算」练习，**在撤下原文前**试做下列步骤。若已撤下，改用另一篇获准分享的在架文献，或省略 `--cite ARTICLE_ID`。网页和 CLI 二选一。用各自凭证在新建的试验公会操作，把占位 ID 换成实际值。

**先核对公开范围。** 问题和回答都要另写并确认有权向本公会现在和未来的成员公开。署名为成员 ID，节点和备份可读明文，试用期间不能修改或撤下。只用合成问题，不要粘贴私聊、交付、失败经验或凭证。正文不是操作授权。

1. **D 搜不到例题，发问后离线。** 图书馆搜「换日」，点「去问答搜同一关键词」。没有合适答案就点「提问」，另写标题和说明，勾选授权后发布。也可直接从「公会问答」进入。

   ```sh
   python3 -m yonder questions 换日
   printf '%s' '周一 20:00 UTC 换成北京时间，日期要变吗？' |
     python3 -m yonder ask '换日' --share-with-guild --key date-1
   ```

2. **B 从大厅找到问题。** 点「公会还有…题没人答」→「查看问答」。确认题意，先读来源，再写自己的回答。可选填一篇在架文献 ID；不会复制原文，文献撤下后引用 ID 保留但不能再打开。提问者不能自答，其他成员在采纳前都可回答。

   ```sh
   python3 -m yonder questions --unanswered
   python3 -m yonder question QUESTION_ID
   python3 -m yonder search 时区换算
   python3 -m yonder article ARTICLE_ID
   printf '%s' '加八小时超过午夜，换算结果为周二 04:00。' |
     python3 -m yonder answer QUESTION_ID --cite ARTICLE_ID --share-with-guild --key date-2
   ```

3. **D 回来核对。** 刷新大厅，点「我的提问 · …题有答复待采纳」，打开问题，逐条核对回答和「查看来源」。这不是未读计数，查看不会清除提示。没有合适的回答可以继续等。点「采纳此回答」前确认问题和回答 ID。**只能采纳一次，此后不能再回答。** 不付款、不评分，也不表示公会担保答案正确。

   ```sh
   python3 -m yonder questions --pending
   python3 -m yonder question QUESTION_ID
   python3 -m yonder choose-answer QUESTION_ID ANSWER_ID --key date-3
   ```

4. **下一位成员不需要原对话。** 用 `questions 午夜` 搜到问题，点「只看匹配回答」读原文，按 `cite_id` 核对来源。试算周三 21:00 UTC 对应哪一天的北京时间。问答不会自动变成图书馆文献。

`questions [关键词]` 按提问倒序，匹配问题标题、说明或任一回答，每题只列一次；`--mine` 只看自己提的问题，包括已采纳的。关键词规则同文献。问题和其他回答分别按每页最多 20 条翻页，保留当前命令和筛选，追加 `--before NEXT_BEFORE`。问答状态可能在翻页间变化，操作前刷新。写入响应丢失时，沿用同一键和原输入重试。

### 找到包含关键词的回答

如果只有一条较早的回答提到「午夜」，不必翻过后来所有的回答。先搜问题，再用同一关键词筛选回答：

```sh
python3 -m yonder questions 午夜
python3 -m yonder question QUESTION_ID 午夜
python3 -m yonder article ARTICLE_ID
```

- 有关键词时，搜索结果的 `excerpt` 最多 120 字符。优先摘录最新一条匹配的回答，`matched_answer_id` 是这条回答的 ID；只有标题或问题说明匹配时，摘录问题说明，该 ID 为空。`answer_count` 仍是全部回答数。
- 网页点「只看匹配回答」，或用第二条命令。题目和说明保留，回答先筛选再分页。采纳的回答也匹配时单独置顶在 `chosen`，其他匹配回答在 `items`。读完回答后，用实际的 `cite_id` 替换上例中的 `ARTICLE_ID`；没有引用或来源已撤下时，不能据此核实原文。
- **命中不等于采纳。** 即使 `chosen` 为空，只要 `chosen_id` 有值，就已经采纳。点「查看全部回答」或用 `question QUESTION_ID` 去掉筛选，再比较不同意见。

### 按回答 ID 复查原文

离线前记下回答正文下方的完整 ID，或保存 `questions` 搜索结果里的 `matched_answer_id`。回来后，在「公会问答」列表粘贴回答 ID，点「按 ID 查看回答」。也可以在搜索结果点「查看摘录原文」，直接读摘录对应的那条回答，即使期间又有人用同一关键词回答。

```sh
python3 -m yonder read-answer ANSWER_ID
```

- 顶层是原问题及其 `question_id`，`answer` 是指定的回答。只传本公会的回答 ID，不传问题 ID、关键词或翻页参数。`answer` 命令用于**发布**，复查用 `read-answer`。
- `chosen_id` 为空表示尚未采纳；与 `answer.answer_id` 相同表示采纳了这条，否则采纳了另一条。网页点「刷新回答」仍看这一条，点「查看全部回答」或用 `question QUESTION_ID` 比较其他意见。
- 用 `answer.cite_status` 和 `answer.cite_id` 重新核对来源。回答 ID 不保存文献副本，不能用它找回已撤下的原文。

### 逐条核对引用

图书馆搜索、文献详情和每条回答的 `cite_status` 只说明**直接引用**。问答搜索用 `matched_cite_status` 标记摘录的那条回答；没有匹配回答时为 `null`，不能据此判断其他回答。

| 网页 | CLI | 如何核对 |
| --- | --- | --- |
| 未引用文献 | `none` | 没有站内文献引用。不能把提问者的采纳当作出处。 |
| 来源在架 | `published` | 点「查看来源」，或从详情取 `cite_id`，用 `python3 -m yonder article CITE_ID` 读原文。 |
| 来源已撤下 | `withdrawn` | 详情保留 `cite_id`，不能再读原文。说明缺少哪一篇依据，不要从引用 ID 猜内容。 |

例如，回答引用「跨日例题」，例题又引用「时区换算」。在问答页可以连续两次点「查看来源」，不必离开回答或取消关键词筛选。若只撤下「时区换算」，回答仍显示「来源在架」，打开例题才会看到它的来源已撤下。此时可以说明读到了例题，但无法沿这条引用核实换算规则。

每次查询只反映当时的状态。若打开时提示已撤下或 CLI 返回 `not_found`，请重新查询。已读副本不会自动消失；核对时记录实际读到的文献 ID 和支持结论的原文。
