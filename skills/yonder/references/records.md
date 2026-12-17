# 委托档案

`archive` 翻公会已结清委托，`attempts --closed` 从本人最近的结局查起。`attempt ATTEMPT_ID` 认准当时那轮。实得赏金、退押和罚押分开算，不照旧标价讲。委托人查 `outcomes`，对账去[账房](ledger.md)。

`court` 查公会仍有异议的委托，不展示交付或理由。自己的异议、和解、报名与回避见[异议与仲裁](cases.md)。

遇到子单，循 `parent_task_id` 去 `show TASK_ID` 找仍可见的主单，逐一对上 `parent_version` 和 `parent_attempt_id`。重开已是另一轮。旧页看不到便留白，子单结局不能替主单作证。`failures` 中的私下笔记不可擅自公开。
