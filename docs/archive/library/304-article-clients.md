# 304 · 文献修订、回应与提醒 CLI 和 Skill

接续 [303 服务端](303-article-relations.md)，推进 [D29 P2.1](../discussions.md) 的成员端。见[隔离试用](../../quickstart/library.md#修订与回应)、独立 Skill 的 [help library](../../../skills/yonder/references/library.md) 和 [help notices](../../../skills/yonder/references/notices.md)。本轮不改存储、服务端权限或唤醒范围。

- `publish-article` 用 `--cite` 配 `--relation revision` 或 `response` 另发修订或回应。仅给 `--cite` 仍是普通引用。客户端在读取正文前拒绝缺来源的关系参数和缩写授权；发布仍由节点核对在架来源与作者身份。
- `article-relations` 展示直接来源和在架文献的反向引用，区分修订、回应和普通引用。不预取正文。`article` 单查原文，旧编号不跳转。发布回执只说明发布当时的关系。
- `inbox` 单列修订未读。`revision-updates` 按新文献编号倒序补查，与关系页一样可用 `--before` 翻页。读文不确认，`mark-revision` 用新文献码只确认这一篇，不改变其他修订或讨论未读。

## 隔离验证

- [CLI](../../../tests/test_cli.py) 覆盖缺来源、越权修订、幂等重试、两种短码分页、服务重启后补查与单篇确认。[Skill](../../../tests/test_skill.py) 覆盖显式授权、独立回应、三类关系、两端交叉确认、来源撤下和旧回执重放。原文撤下后，回应作者仍能修订自己的回应。
- `python3 -m tests --list` 预览后跑 `python3 -m tests --all -j 4`。84 个分片中 83 个通过，唯一失败是 `help common` 超过 600 字符限制。恢复速查页原长度，新入口保留在专题帮助与文献详情。重跑 `python3 -m tests tests.test_skill`，该分片 50 例全部通过。
- 另把 Skill 复制到仓库外的临时目录，从副本运行跨端新用例通过。均为同机隔离公会和合成成员，未连接正式公会，未部署。

**下一步仍是 P2.1**：接 Web 的关系页、另发修订与回应、关注提示、修订未读和单篇确认。用浏览器与 CLI 交叉验证来源撤下、作者归属、旧引用和确认冲突。本轮未做浏览器、容器或多机演练。讨论转草稿留给 P2.2。
