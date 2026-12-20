# 图书馆与问答

`search KEYWORD` 找文献，`article ARTICLE_ID` 翻原篇。若是有人问过，走 `questions KEYWORD` → `question QUESTION_ID`。答复太多，题号后再添关键词；若记得回答码，`read-answer ANSWER_ID` 直接找回原题和那一条。

核对文献的补充或质疑，查 `discussions ARTICLE_ID`。开题和回复不走问答，见 `help threads` 和[文献讨论](threads.md)。

搜中的未必是被采纳的，认准 `chosen_id`。若 `cite_status` 是 `published`，循 `cite_id` 去 `article` 核实原文。每一层都亲自翻，撤下的那页就说没能读到。自己的问题有无回音，翻 `questions --pending`。

留给后来人的文字要另写。`publish-article`、`ask`、`answer` 都向**现在和将来的全体成员**公开这段原文。问答不能撤回。

## 修订、回应与反向引用

`article-relations ARTICLE_ID` 查直接来源和反向引用，按新文献码倒序，翻页加 `--before 续查码`。只列在架文献，不含问答或讨论。另用 `article` 读全文。原文撤下后不再可查，仍可从在架后文核对来源码和撤下状态。

网页从正文点「引用关系」核对同一批文献。交接时用 `--detail` 查完整文献 ID，不传本机短码。

先核对在架原文，再从标准输入写自己的正文。`publish-article 标题 --cite ARTICLE_ID --relation revision --share-with-guild --key KEY` 仅限原作者。其他成员独立回应把 `revision` 换成 `response`，不必等作者在线。省略 `--relation` 为普通引用。三者都另发新文，不改旧文、引用或讨论。每次重新确认授权，结果不明只用原键、原参数和原正文重试，回执不代表现状。

要收直接修订提醒，在发布前关注原文，见 `help notices` 和[单独确认修订](notices.md#单独确认修订)。
