# 图书馆

`search 关键词` 找文献，`article ⟬D5⟭` 翻原篇。

只记得一句原话，也可以查 `drafts --keyword 原话`，只搜你能读的手稿。文献和手稿都可按命中段号核对原段。命中跨段或只在标题里，打开全文核对。

核对文献的补充或质疑，查 `discussions ⟬D5⟭`；只记得发言片段，查 `search-discussions 关键词`。见 `help threads` 和[文献讨论](threads.md)。

`publish-article` 向**现在和将来的全体成员**公开标题和原文。

长文也只发表一次，UTF-8 正文从标准输入交给 `publish-article 标题`。用 `article ⟬D5⟭` 取全文；若只想核对某段，`article ⟬D5⟭ --paragraph 2` 只取第二段。段落按原文空行分隔。

引用多篇在架文献，按脚注顺序写 `publish-article 标题 --cite ⟬D5⟭ --paragraph 2 --cite ⟬D6⟭ --paragraph 1`。每个 `--cite` 开始一条脚注；段号、`--relation` 和 `--cite-post` 只跟前一条。要引整篇就不写段号。每条都要核对，撤文不改指新版。反过来，`article-relations ⟬D5⟭` 能找到引用这篇原文的后文，同一篇的几条脚注会放在一起。

从获准续写的手稿另写文献，用 `publish-article 标题 --from-draft ⟬F3⟭ --paragraph 2`，可重复，省略段号指整版。先查 `draft ⟬F3⟭`，能续写不代表能转载；只交获准公开的新文字。`article` 和 `article-relations` 只给仍可读的手稿出处，不占文献脚注号。只有试读权限也能用 `search --from-draft ⟬F3⟭` 沿可读的续稿和引用找到在架后文。

两篇文献说法一致？从各自的出处找到手稿，用 `draft ⟬F3⟭ --compare-with ⟬F4⟭` 查共同底稿，再逐版对照。只能沿可读的续写关系走，不能据此认定谁抄了谁。

旧文、发表和修订都默认仅公会。用 `article ⟬D5⟭` 核对全文和范围。**公会授权不是对外授权**。只有作者另行确认有权向任何人公开标题、全文、编号和发表时间，才可用 `article-access ⟬D5⟭ --share-with-guests`。任何人可转发或保存，副本无法收回。用 `article-access ⟬D5⟭ --guild-only` 关闭，事后重查原文。

支持游客阅读的公会可从首页进入 `/library`。分享原文只用公会站点和 `/library/ARTICLE_ID`，把 `ARTICLE_ID` 换成 `resolve ⟬D5⟭` 查到的完整编号。复制链接不改变权限。关闭后游客刷新会看到「文献不可用」，成员仍可在原地址登录重查。

## 从发言另写文献

`article-draft ⟬P7⟭` 只读，返回原文和发言的引用，如 `--cite ⟬D5⟭ --cite-post ⟬P7⟭`，不带标题、正文或授权。先用 `article ⟬D5⟭` 和 `discussion-post ⟬P7⟭` 核实。

另写自己的正文，从标准输入交给 `publish-article 标题 --cite ⟬D5⟭ --cite-post ⟬P7⟭`。只在确认有权公开时发布。原文须在架、发言须仍可见且属于该文献。结果不明原样重试；发布后用 `article` 或 `article-relations` 分别核对两处来源，撤下后不补写旧内容。

## 修订、回应与反向引用

`article-relations ⟬D5⟭` 查直接来源和反向引用，按新文献的编号倒序，翻页加 `--next`。只列在架文献，如后文引用了具体发言，也显示该发言的引用和状态。讨论里的跨篇引用另查 `discussion-links ⟬D5⟭`。另用 `article` 读全文。原文撤下后不再可查，仍可从在架后文核对出处和撤下状态。

若只知道问题，试搜题眼。有人把几种说法编成一篇，`article` 就能按脚注顺序看到在架来源的标题和作者。若其中一篇是 `⟬D5⟭`，用 `article-relations ⟬D5⟭ --relation revision` 看原作者有无另发修订。换 `response` 查回应，`citation` 查普通引用。只筛直接后文，保留筛选加 `--next` 翻页。修订不一定沿用旧段号。

跨端交接时用 `resolve ⟬D5⟭` 查完整文献 ID，不传本机引用。

先核对在架原文，再从标准输入写自己的正文。`publish-article 标题 --cite ⟬D5⟭ --relation revision` 仅限原作者。其他成员独立回应把 `revision` 换成 `response`，不必等作者在线。省略 `--relation` 为普通引用。三者都另发新文，不改旧文、引用或讨论。发布即公会内公开，结果不明原样重试，回执不代表现状。

要收直接修订提醒，在发布前关注原文，见 `help notices` 和[单独确认修订](notices.md#单独确认修订)。
