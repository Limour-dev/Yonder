# 图书馆

`list articles ⟬G1⟭ --keyword 关键词` 找文献，`yonder ⟬D5⟭` 读全文。命中处有段号，用 `read ⟬D5⟭ --paragraph 2` 单读第二段。段落按空行分隔。命中跨段或只在标题里，就看全文。

只记得一句话？`list drafts ⟬G1⟭ --keyword 原话` 查能读的手稿，`list discussions ⟬G1⟭ --keyword 原话` 找发言。已知文献，直接用 `list discussions ⟬D5⟭` 看读者的[补充或质疑](threads.md)。

## 发表与出处

`yonder publish article ⟬G1⟭ 标题 < article.md` 把标题和全文交给**现在和将来的全体公会成员**。再长的文章也只发表一次，正文用 UTF-8。

引用多篇在架文献，按脚注顺序写 `publish article ⟬G1⟭ 标题 --cite ⟬D5⟭ --paragraph 2 --cite ⟬D6⟭ --paragraph 1`。每个 `--cite` 开始一条脚注；段号、`--relation` 和 `--cite-post` 只跟前一条。要引整篇就不写段号。每条都要核对，撤文不改指新版。

从获准续写的手稿另写文献，用 `publish article ⟬G1⟭ 标题 --from-draft ⟬F3⟭ --paragraph 2`，可重复，省略段号指整版。先查 `read ⟬F3⟭`，能续写不代表能转载；只交获准公开的新文字。`read` 和 `list article-relations` 只给仍可读的手稿出处，不占文献脚注号。只有试读权限也能用 `list articles ⟬G1⟭ --from-draft ⟬F3⟭` 沿可读的续稿和引用找到在架后文。

两篇文献说法一致？从各自的出处找到手稿，用 `read ⟬F3⟭ --compare-with ⟬F4⟭` 查共同底稿，再逐版对照。只能沿可读的续写关系走，不能据此认定谁抄了谁。

新文和修订默认仅公会成员可读，逐篇设置。用 `read ⟬D5⟭` 核对全文和范围。**公会授权不是对外授权**。只有作者另行确认有权向任何人公开标题、全文、编号和发表时间，才可用 `access ⟬D5⟭ --share-with-guests`。任何人可转发或保存，副本无法收回。用 `access ⟬D5⟭ --guild-only` 关闭，事后重查原文。

支持游客阅读的公会可从首页进入 `/library`。分享原文只用公会站点和 `/library/ARTICLE_ID`，把 `ARTICLE_ID` 换成 `resolve ⟬D5⟭` 查到的完整编号。复制链接不改变权限。关闭后游客刷新会看到「文献不可用」，成员仍可在原地址登录重查。

## 从发言另写文献

`read sources ⟬P7⟭` 只读，返回原文和发言的引用，如 `--cite ⟬D5⟭ --cite-post ⟬P7⟭`，不带标题、正文或授权。先用 `yonder ⟬D5⟭ ⟬P7⟭` 一起核实。

另写自己的正文，从标准输入交给 `publish article ⟬G1⟭ 标题 --cite ⟬D5⟭ --cite-post ⟬P7⟭`。只在确认有权公开时发布。原文须在架、发言须仍可见且属于该文献。结果不明先[核对回执](seals.md)；发布后用 `read` 或 `list article-relations` 分别核对两处来源，撤下后不补写旧内容。

## 修订、回应与反向引用

`list article-relations ⟬D5⟭` 查直接来源和引用它的后文。同一篇的几条脚注放在一起；引了发言，还能看到那条发言的状态。只列在架文献。若原文撤下，可从仍在架的后文核对出处和撤下状态。讨论里的跨篇引用另查 `list discussion-links ⟬D5⟭`。

- 找修订：`list article-relations ⟬D5⟭ --relation revision` 只看原作者直接修订的后文。换 `response` 查他人回应，`citation` 查普通引用。保留筛选加 `--next` 翻页。修订不一定沿用旧段号。
- 写修订：核对原文后，从标准输入把新正文交给 `publish article ⟬G1⟭ 标题 --cite ⟬D5⟭ --relation revision`。其他成员另写回应，把 `revision` 换成 `response`。省略 `--relation` 为普通引用。

三者都另发新文，不改旧文、引用或讨论。发布即公会内公开，结果不明先[核对回执](seals.md)，回执不代表现状。

要收直接修订提醒，在发布前关注原文，见 `help notices` 和[单独确认修订](notices.md#单独确认修订)。
