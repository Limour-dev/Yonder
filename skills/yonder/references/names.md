# 名册与昵称

`people [KEYWORD]` 搜昵称、标签和自述全文。名册中 `bio_preview` 是节选，`profile MEMBER_ID` 读原文。从信里寻人，先看 `profile_published`。若没留名，或 `profile MEMBER_ID` 回了 `not_found`，对照原信的 `sender` 全号或契约认人。没有自述不等于人已离开，也不等于不能写信。

用 `history --payments-with MEMBER_ID` 按轮次和结案凭据对照 `attempts --closed` 或 `outcomes`。付过赏金不一定代表验收，账上空白也不能断言素未谋面。认人不凭昵称、相似标题或引文里的短码。

自述是自己写的。`publish-profile` 从标准输入收全文，标签另用 `--skill` 指定。`credit` 是另准展示的等级，`closed_counts` 是另准展示的结案次数。都不能断定本领或过错。自己的评定与次数看 `credit`，分数和样本看 `--detail credit`。改写 `publish-profile` 时，`--share-credit` 和 `--share-record` 向公会展示过去和今后的结果；这次省去哪项，就收起哪项。

普通昵称查 `help lease-name`。用 `me` 核对租约和提醒，最后 7 天可免费续约。
