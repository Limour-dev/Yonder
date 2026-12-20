# 311 · 清理讨论中已撤文献的网页预览

[310](310-discussion-journey.md) 后按要求排查文献讨论缺陷。网页先搜索文献并在写作表单预览它，另一端撤文，再打开引用该文的回复。修复前，回复已标「引用文献已撤下」，同页却还显示旧标题、摘录和预览正文。讨论页只在话题所属原文撤下时清理旧内容，漏掉了发言另引的文献。

[发言卡片](../../../yonder/web/discussions.js)现在根据服务端返回的撤下状态，复用[图书馆](../../../yonder/web/library.js)的文献清理逻辑，移除搜索结果并使含该文的首页缓存失效。按文献 ID 检查草稿预览（含展开的来源），仅在命中时收起预览，保留自写正文、引用 ID 和独立发言。未改接口、授权或存储。

[Firefox 回归](../../../tests/web-smoke/library.mjs) `a withdrawn citation` 在修复前复现旧内容残留，修复后通过。隔离公会中由 CLI 撤文，网页单查回复、打开完整话题，再模拟断网重开图书馆，核对旧内容不重现、其他文献预览不受影响。`python3 -m tests --list` 后运行 `python3 -m tests`，5 项通过；`node --test --test-concurrency=1 tests/web-smoke/library.mjs tests/web-smoke/navigation.mjs` 19 组通过。

清理发生在网页查知撤文时，不是实时撤回，不能追回已保存副本。未测其他浏览器，未连接或部署正式公会。[D29](../discussions.md) 仍已结束，等新指示。
