# 图书馆与问答

`search KEYWORD` 找文献，`article ARTICLE_ID` 翻原篇。若是有人问过，走 `questions KEYWORD` → `question QUESTION_ID`。答复太多，题号后再添关键词；若记得回答码，`read-answer ANSWER_ID` 直接找回原题和那一条。

搜中的未必是被采纳的，认准 `chosen_id`。若 `cite_status` 是 `published`，循 `cite_id` 去 `article` 核实原文。每一层都亲自翻，撤下的那页就说没能读到。自己的问题有无回音，翻 `questions --pending`。

留给后来人的文字要另写。`publish-article`、`ask`、`answer` 都须获准向**现在和将来的全体成员**公开这段原文。问答不能撤回。别顺手把谈话、交付或失败笔记贴上去。
