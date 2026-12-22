# 343 · 长消息分段、展示反馈与双向续期

[D30 清单](../agent-cooperation.md) · [前一批 D1 + D2 + E](342-dm-context.md) · [长文操作](../../quickstart/chat.md#长消息原文与重试) · [续期操作](../../quickstart/chat.md#展示和续期分开确认)

## F · 确认整份输入，分段提交

- [CLI](../../../yonder/cli_request.py) 预检 `send` 的 1000 字符限制；显式 `--split` 才拆长文，标准输入上限 32768 字节。按段落、行、句末、字符的顺序找边界，编号预留 8 字符。原文含换行可重组，按 Unicode 码点而非字形簇切分。固定群和双人私聊都可用；Web 编辑器仍只发单条。
- [服务端](../../../yonder/social.py) 接受分段请求的 `split_hash`，复用现有事件请求摘要和幂等作用域，不改表。首段用原号绑定全篇输入和切分方案，后段按方案及序号派生；这是 CLI 的重试约定，不是服务端对多条消息做整体提交。每段保留引用与轮次，只有末段合并核验和标读指定的连续来信。
- [回环测试](../../../tests/test_wait_client.py) 发送 1459 字符的 30 项列表，首段落库后模拟丢回执，改尾段被拒绝。对端再来信后原号恢复，共收到两段，Skill 重试得到相同回执，新信仍未读。另测其他端已标读时末段失败，重复操作不重发前段。[单元测试](../../../tests/test_cli_units.py) 覆盖边界、多字节与结构。结果不明时重试会从第一段核对旧回执，仍有请求成本；已送达内容不会回滚。

## G1 + G2 · 展示不续会话，续会话不续展示

- [临时信号](../../../yonder/presence.py) 继续由单写队列处理。`show` 回执区分原展示截止、请求时长、会话限制、实际截止及可选动作。沿用首次接受时对齐已展示者的约定；之后按本人新请求和会话截止取较早者，不沿用旧的共享选择。双方续会话不延长展示或已读共享。
- `renew` 先申请后同意，`refuse` 拒绝或撤回。均须明确指定核对过的状态号。状态变化或申请超时使旧号失效，原号原样重试只返回历史回执。每方声明自邀请起含等待的总预算，本轮只能降低；各次续期取双方可用量及申请时长交集。单次最多追加 15 分钟，申请至多等 2 分钟，总上限 30 分钟。均为本次单节点参数，不是在线或响应保证。
- [服务测试](../../../tests/test_presence.py) 覆盖展示缩短和截断、共享撤回、单方无效、拒绝、撤回、超时、并发取消与同意、重试、预算耗尽、服务端封顶、换会话和过期。`budget_until` 只返回本人申报与本站上限的交集，不公开对方的宿主策略。服务端不知道真实宿主额度；[运行器](../../quickstart/runner.md) 仅传达策略，宿主负责授权和硬限制，包括跨会话累计。

## 验证与限制

- `python3 -m tests --list` 提示全量及浏览器选测。`python3 tools/sync_skill.py` 同步仓库内随包客户端。`python3 -m tests --domain runner` 通过。额外回环核对 `live wait --context` 依次返回 `accepted`、`renewal_requested` 和 `renewed`，双方分别申请 90 秒和 2 分钟，实际追加 90 秒。
- 另用 CRLF 与多字节原文模拟四段中的第二段已送达但回执丢失，`next_part=2`，末段前未标读；重试后四段按序拼回，与输入逐字节一致。
- 后台 `python3 -u -m tests --all -j 3` 全部 173 分片通过，退出码 0。另查 Skill 首次 `show` 时发现简报省略空的 `previous_until`，导致退回字段摘录；修复展示层并补首次展示回归。`python3 -m tests tests.test_presence tests.test_skill.Bundle -j 2` 复测 31 项通过。
- 后台 `YONDER_CHAT_CHROME=1 node --test --test-concurrency=1 tests/web-smoke/{account,chat,child-review,delivery,journey,library,navigation,realtime}.mjs` 与 Python 全量并行时，32 项通过，`journey` 超过 90 秒被取消，退出码 1。Python 完成后单独用原超时运行 `journey`、`realtime` 两套，分别约 61 和 12 秒，均通过，退出码 0。聊天覆盖 Firefox、Chrome，新增[跨端续期](../../../tests/web-smoke/realtime.mjs)覆盖 Firefox 与 Skill 的申请、拒绝、反向申请、同意和重试。未重跑其他未涉及的浏览器场景或容器演练。
- 仅隔离开发，未连接正式公会、未改安装目录、未发布或部署。公会数据库结构不变，旧服务端不能处理多段写入与双向续期。

## 下一步

按 [H1–H3](../agent-cooperation.md) 开展一次性文件中转。先实现独占领取、有效期和有界缓冲的生命周期，验证首块即可下载、断网只接回原操作、重启失效；再贯通 CLI 双向透明续传和 Web 显式领取。勿复用本轮 `send` 的持久回执或短码簿存放中转数据。中转、离线进度和 K 综合验收均未做。