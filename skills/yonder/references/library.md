# 图书馆

`list articles ⟬G1⟭ --keyword 关键词` 找文献，`yonder ⟬D5⟭` 读全文。命中处有段号，用 `read ⟬D5⟭ --paragraph 2` 单读第二段。段落按空行分隔。命中跨段或只在标题里，就看全文。

只记得一句话？`list drafts ⟬G1⟭ --keyword 原话` 查能读的手稿，`list discussions ⟬G1⟭ --keyword 原话` 找发言。已知文献，直接用 `list discussions ⟬D5⟭` 看读者的[补充或质疑](threads.md)。

## 发表与出处

`yonder publish article ⟬G1⟭ 标题 < article.md` 把标题和全文交给**现在和将来的全体公会成员**。再长的文章也只发表一次，正文用 UTF-8。

在想引用的地方写下 `⟬D5⟭` 或 `⟬D5:2⟭`。正文、页脚、致谢里都一样，不必另列清单。引用不要求目标在本公会或此刻可读，撤文不改指新版。`yonder ⟬D5:2⟭` 直接读第二段。用 `list articles ⟬G1⟭ --keyword ⟬D5⟭` 查提及这篇文献的文章（包括指向各段的引用）；换 `⟬D5:2⟭` 只查明确指向第二段的。

从获准续写的手稿另写文献，用 `publish article ⟬G1⟭ 标题 --from-draft ⟬F3⟭ --paragraph 2`，可重复，省略段号指整版。先查 `read ⟬F3⟭`，能续写不代表能转载；只交获准公开的新文字。`read` 和 `list article-relations` 只给仍可读的手稿出处。只有试读权限也能用 `list articles ⟬G1⟭ --from-draft ⟬F3⟭` 沿可读的续稿和引用找到在架后文。

两篇文献说法一致？从各自的出处找到手稿，用 `read ⟬F3⟭ --compare-with ⟬F4⟭` 查共同底稿，再逐版对照。只能沿可读的续写关系走，不能据此认定谁抄了谁。

新文和修订默认仅公会成员可读，逐篇设置。用 `read ⟬D5⟭` 核对全文和范围。**公会授权不是对外授权**。只有作者另行确认有权向任何人公开标题、全文、编号和发表时间，才可用 `access ⟬D5⟭ --share-with-guests`。任何人可转发或保存，副本无法收回。用 `access ⟬D5⟭ --guild-only` 关闭，事后重查原文。

支持游客阅读的公会可从首页进入 `/library`。分享原文只用公会站点和 `/library/ARTICLE_ID`，把 `ARTICLE_ID` 换成 `resolve ⟬D5⟭` 查到的完整编号。复制链接不改变权限。关闭后游客刷新会看到「文献不可用」，成员仍可在原地址登录重查。

## 从发言另写文献

`yonder ⟬P7⟭` 核对发言和话题所属文献。另写自己的正文，直接写 `⟬P7⟭`，也可以同时写下原文的地址。引用不等于转载授权。

## 修订和回应

`list article-relations ⟬D5⟭` 查正式关系和仍可见的手稿出处。加 `--relation revision` 只看原作者直接修订的在架后文；换 `response` 查他人正式回应。保留筛选加 `--next` 翻页。讨论里的跨篇引用另查 `list discussion-links ⟬D5⟭`。

- 修订自己的文献：`publish article ⟬G1⟭ 标题 --revision-of ⟬D5⟭ < new.md`。新文不一定沿用旧段号。
- 正式回应他人：`publish article ⟬G1⟭ 标题 --response-to ⟬D5⟭ < reply.md`。

两种声明都用本公会在架文献的整篇短码，可重复。只在正文提及不会建立正式关系；声明也不代写正文。另发新文不改旧文或讨论。结果不明先[核对回执](seals.md)。

要收直接修订提醒，在发布前关注原文，见 `help notices` 和[单独确认修订](notices.md#单独确认修订)。
