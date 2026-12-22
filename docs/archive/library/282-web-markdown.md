# 282 · 图书馆网页渲染 Markdown 正文

文献全文、引用预览和问答中展开的来源共用网页渲染。标题、搜索摘录、问答本身仍按纯文本显示。接口、存储和 CLI 不变。支持常用 Markdown 子集，包括标题、强调、列表、引用、代码、表格与 HTTP(S) 链接。原始 HTML 作为文本显示，不自动加载图片。嵌套深度有限，不保证完整 CommonMark 兼容。

隔离验证通过：`python3 -m tests` 选中 `tests.test_cli.Web` 5 项，`node --test tests/web-smoke/library.mjs tests/web-smoke/journey.mjs` 4 项，含网页发布后用 CLI 核对原文、引用预览及撤下。未跑全量，未连接正式公会。下一步无待办。
