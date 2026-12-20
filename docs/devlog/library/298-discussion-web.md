# 298 · 网页文献讨论与跨端复查

完成 [D29 P0.5](../discussions.md)。[网页试用](../../quickstart/library.md#用网页参与)与 [Skill 速查](../../../skills/yonder/references/threads.md)已同步。复用既有签名 RPC、重试键和安全 Markdown 子集，不改数据库、权限或问答规则。

- [图书馆](../../../yonder/web/library.js)在列表和正文显示统计及讨论入口。另可从「近期讨论」跨在架文献发现新活动，不改文献搜索排序。查询结果反映读取时的状态，重新搜索更新统计。
- [讨论页](../../../yonder/web/discussions.js)可按标签分页、查看首帖与一层回复、复制编号、按话题或发言 ID 复查。正文、讨论共用可取消的阅读区。翻页替换旧页，重查首帖和原文状态；获知撤文后移除对应搜索结果及缓存预览，旧讨论只读，仍可撤下自己的发言。已读副本不能追回。
- 仅在当前页面保留一份草稿，绑定文献和回复对象，修改或重新打开须另行授权。换对象写作前确认丢弃旧稿。目标发言撤下后可按该 ID 找回本页未发布的草稿正文，不自动转贴。

## 验证范围

- `node --test --test-concurrency=1 tests/web-smoke/library.mjs tests/web-smoke/navigation.mjs` 通过 7 组；追加 `node --test --test-name-pattern='Discussion: paging' tests/web-smoke/library.mjs` 通过 1 组。[Firefox 与 CLI 联调](../../../tests/web-smoke/library.mjs)覆盖两名合成成员交叉开题、引用、回复、丢回执重试、撤下、恶意 Markdown、作者标记、同名文献切换、迟到回包、筛选和翻页中撤文。复制核对的是交给模拟剪贴板的完整 ID。旧问答选文、草稿、采纳竞争及导航回归通过。
- `python3 -m tests --list` 预览后跑 `python3 -m tests --all`，80 个分片全部通过。网页收尾另跑 `python3 -m tests tests.test_cli.Web`，5 项通过。

仅用本机隔离环境，未跑 Chrome、容器或浏览器全量，未连接或部署到正式公会。**下一步 P1.1**：文献和话题关注、通知与本人读位，按清单验证离线补查及跨端确认；不接入自动唤醒。
