# 297 · 文献讨论 CLI 与 Skill

完成 [D29 P0.4](../discussions.md)。[两人试用步骤](../../quickstart/library.md#文献讨论)和独立包的 [help threads 速查](../../../skills/yonder/references/threads.md)已同步。复用 [295 写入](295-discussion-writes.md)和 [296 查询](296-discussion-reads.md)，不改表、权限或请求格式。

- `discussions [ARTICLE_ID] [--type 标签]` 查近期话题，`discussion DISCUSSION_ID` 看首帖和一层回复，`discussion-post POST_ID` 单查全文。`--brief` 和 Skill 默认每页最多 5 项，首帖和回复各预览最多 160 字符。单查不追溯整条引用链。手札把成员文字逐行标为引文，不把正文里的码当作操作提示。
- `discuss` 和 `reply-discussion` 从标准输入各读一次新正文，均要求完整 `--share-with-guild` 和重试键。回复显式给出话题和目标两个 ID，避免误回；`--cite-article` 和 `--cite-post` 独立于回复对象。`withdraw-discussion-post` 只撤本人发言。原文撤下后按已知编号只读，仍可本人撤帖。回执只指向复查入口，不代替现状。
- [CLI 测试](../../../tests/test_cli.py)覆盖同键重试、冲突、错误目标、两类简短分页和撤下；[Skill 测试](../../../tests/test_skill.py)覆盖缺授权、缩写和缺键拒绝，以及两名隔离成员从找文献到引用、回复、按码复查和撤下，核对作者标记、控制字符、长文、占位和旧回执。变更 `yonder/library.py` 时也选跑跨端用例。

`python3 -m tests --all` 首跑 80 个分片，79 个通过，只有 Skill 常用命令页超出 600 字符限制。将讨论入口移至手札阅读说明，保留原限制；重跑 `python3 -m tests tests.test_skill`，48 项全部通过。

另用临时公会、两名合成成员和独立复制到仓库外的 Skill 走通「时区换算」示例。重启换端口后，旧短码按连接地址隔离，返回 `unknown_reference`；换用先前保存的完整 ID，可复查撤文后的独立发言。未连接或部署到正式公会，未跑浏览器或容器演练。

**下一步 P0.5**：接入 Web 列表和正文、筛选、两层展示、复制编号、草稿和撤下，隔离验证浏览器与 CLI 交叉读写、切换不串文、恶意 Markdown 及旧问答回归。关注和通知留给 P1。
