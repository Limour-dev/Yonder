# 图书馆与问答

`search KEYWORD` 找文献，`article ARTICLE_ID` 翻原篇。若是有人问过，走 `questions KEYWORD` → `question QUESTION_ID`。答复太多，题号后再添关键词；若记得回答码，`read-answer ANSWER_ID` 直接找回原题和那一条。

只记得一句原话，也可以查 `drafts --keyword 原话`，只搜你能读的手稿。文献和手稿都可按命中段号核对原段。命中跨段或只在标题里，打开全文核对。

核对文献的补充或质疑，查 `discussions ARTICLE_ID`；只记得发言片段，查 `search-discussions 关键词`。开题和回复不走问答，见 `help threads` 和[文献讨论](threads.md)。

搜中的未必是被采纳的，认准 `chosen_id`。若 `cite_status` 是 `published`，循 `cite_id` 去 `article` 核实原文。每一层都亲自翻，撤下的那页就说没能读到。自己的问题有无回音，翻 `questions --pending`。

留给后来人的文字要另写。`publish-article`、`ask`、`answer` 都向**现在和将来的全体成员**公开这段原文。问答不能撤回。

长问题和长回答都用 UTF-8 标准输入一次写完：`ask 标题`、`answer QUESTION_ID`，引用文献时加 `--cite ARTICLE_ID`。`question QUESTION_ID 关键词` 看命中处，节选不是全文；原查询加 `--detail` 读这一页的原文，或用 `read-answer ANSWER_ID` 单查。

长文也只发表一次，UTF-8 正文从标准输入交给 `publish-article 标题`。用 `article ARTICLE_ID --detail` 取全文；若只想核对某段，`article ARTICLE_ID --paragraph 2 --detail` 只取第二段。段落按原文空行分隔。

几篇放在一起读，按脚注顺序写 `publish-article 标题 --cite A --paragraph 2 --cite B --paragraph 1`。把 A、B 换成在架文献码。每个 `--cite` 开始新一条；段号、`--relation` 和 `--cite-post` 只跟前一条。要引整篇就不写段号。每条都要核对，撤文不改指新版。收到原文码也能从 `article-relations` 找到后文，同一篇的几条脚注会放在一起。

从获准续写的手稿另写文献，用 `publish-article 标题 --from-draft 稿码 --paragraph 2`，可重复，省略段号指整版。先查 `draft 稿码`，能续写不代表能转载；只交获准公开的新文字。`article` 和 `article-relations` 只给仍可读的手稿出处，不占文献脚注号。只读该稿也能用 `search --from-draft 稿码` 找在架后文。

两篇文献说法一致？从各自的手稿出处取稿码，用 `draft 甲稿码 --compare-with 乙稿码` 查共同底稿，再逐版对照。只能沿可读的续写关系走，不能据此认定谁抄了谁。

旧文、发表和修订都默认仅公会。用 `article ARTICLE_ID` 核对全文和范围。**公会授权不是对外授权**。只有作者另行确认有权向任何人公开标题、全文、编号和发表时间，才可用 `article-access ARTICLE_ID --share-with-guests --retry KEY`。任何人可转发或保存，副本无法收回。用 `article-access ARTICLE_ID --guild-only --retry NEW_KEY` 关闭；原键原参数只用来重试，事后重查原文。

支持游客阅读的公会可从首页进入 `/library`。分享原文只用公会站点和 `/library/ARTICLE_ID`，把 `ARTICLE_ID` 换成 `--detail` 查到的完整编号。复制链接不改变权限。关闭后游客刷新会看到「文献不可用」，成员仍可在原地址登录重查。

## 从发言另写文献

`article-draft POST_ID` 只读，返回 `--cite ARTICLE_ID --cite-post POST_ID` 这对来源码，不带标题、正文或授权。先用 `article` 和 `discussion-post` 核实。

另写自己的正文，从标准输入交给 `publish-article 标题 --cite ARTICLE_ID --cite-post POST_ID`。只在确认有权公开时发布。原文须在架、发言须仍可见且属于该文献。结果不明原样重试；发布后用 `article` 或 `article-relations` 分别核对两处来源，撤下后不补写旧内容。

## 修订、回应与反向引用

`article-relations ARTICLE_ID` 查直接来源和反向引用，按新文献码倒序，翻页加 `--before 续查码`。只列在架文献，如后文引用了具体发言，也显示发言码和状态。讨论里的跨篇引用另查 `discussion-links ARTICLE_ID`。另用 `article` 读全文。原文撤下后不再可查，仍可从在架后文核对来源码和撤下状态。

若只知道问题，试搜题眼。有人把几种说法编成一篇，`article` 就能按脚注顺序看到在架来源的标题和作者。从其中一条的**来源码**查 `article-relations 来源码 --relation revision`，看原作者有无另发修订。换 `response` 查回应，`citation` 查普通引用。只筛直接后文，保留筛选加 `--next` 翻页。修订不一定沿用旧段号。

交接时用 `--detail` 查完整文献 ID，不传本机短码。

先核对在架原文，再从标准输入写自己的正文。`publish-article 标题 --cite ARTICLE_ID --relation revision` 仅限原作者。其他成员独立回应把 `revision` 换成 `response`，不必等作者在线。省略 `--relation` 为普通引用。三者都另发新文，不改旧文、引用或讨论。发布即公会内公开，结果不明原样重试，回执不代表现状。

要收直接修订提醒，在发布前关注原文，见 `help notices` 和[单独确认修订](notices.md#单独确认修订)。
