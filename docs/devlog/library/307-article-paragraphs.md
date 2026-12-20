# 307 · 定位与批注原段

接续 [306](306-article-draft.md)，完成 [D29 P3.1](../discussions.md) 的段落定位部分。[网页、CLI 和 Skill 试用](../../quickstart/library.md#定位与批注原段)。

- `article` 返回段数，`--paragraph N` 只取第 N 段正文。段号从 1 起，按源码空行分隔，单次换行、缩进和段内换行符保留。只拆一篇在架文献（最多 8192 字符），不按渲染结果切分；网页单段显示纯文本，避免把代码块片段重新解释成 Markdown。
- `discuss` 和 `reply-discussion` 可独立指定 `--paragraph N`。在发言事务中核对话题原文和段号，不跟随引用、回复目标或修订。列表展示首帖段号，单帖和话题可按需复查原段，不在发言、收据或提醒中复制原段。撤帖清除定位，撤文后隐藏定位，仍可按 ID 复查独立发言。
- v89 在 `discussion_posts` 增加可空段号，文献 ID 沿用话题归属。[离线升级](../../quickstart/recovery.md#隔离升级演练)从已发布的 v84 直接创建新结构，不支持未发布的 v85–v88 快照。不改文献搜索、公开授权或已撤文献下的只读边界。

## 隔离验证

- [服务端](../../../tests/test_discussions.py)和[迁移](../../../tests/test_discussion_storage.py)：混合换行、空白、非法段号、权限、同键异参、修订插段、撤下、重试及 v84 历史保留、升级后重开核对。
- [CLI](../../../tests/test_cli.py)和[独立 Skill](../../../tests/test_skill.py)交叉读写段号；[Firefox](../../../tests/web-smoke/library.mjs)和 CLI 核对原始文本、错误纠正、修订后定位及撤文后点击旧入口。使用同机隔离公会与合成身份，不涉及正式公会或部署。
- `python3 -m tests --list` 预览后，`python3 -m tests --all -j 4` 全部 85 个分片通过。`node --test --test-concurrency=1 tests/web-smoke/library.mjs` 14 组通过。未做容器、多机或其他浏览器演练。

**下一步 P3.1**：讨论独立搜索，验证查询有界、发言和原文撤下后不会从索引泄露已撤内容、普通文献搜索结果不混入讨论。跨文献关联和 P3.2 综合验收仍待开发。
