# 364 · D34 L1：长消息保留一份原文

[接续清单](../content-limits.md) · [收发与重试](../../quickstart/chat.md#长消息原文与重试) · [此前的分段行为](../resident/359-wilderness-mail.md)

## 一次发送，一个消息 ID

- [公共校验](../../../yonder/parameters.py)用 `str` 表示普通非空正文，不需要填字数。公屏、私聊、固定群和空间留言不再限 1000 字。保留非空白和无 NUL 校验，避免空消息及字符串检索在 NUL 处提前结束；ID 和摘要仍校验协议格式。既有 v90 表可直接保存全文，无迁移。
- [CLI](../../../yonder/cli_request.py)、随包 Skill 和已有批写不再规划切点、编号或多次送达。`send --read-through` 一次提交原文、引用和确认范围。读位冲突不会留下消息前缀。普通 `unread`、`wait --room` 仍只在完整输出后确认本页来信；预览不是确认。
- [写入接续](../../../yonder/cli_writes.py)只按身份、站点、动作和完整输入查一次，不再另查开发版的分段标记。若此前分段发送中断，重新提交全文是新消息，可能重复已送达的内容。
- stdin 按 `MAX_BODY + 1` 有界读取，额外一字节只为识别溢出。CLI 按最终请求（含版本、展开的 ID、JSON 转义）核算，网页去掉输入框 `maxlength`，发送前检查 UTF-8 JSON，超出时保留草稿。单次 64 KiB 保护现有整包签名、解析和并发内存预算，按字数无法控制实际开销。超出暂时明确失败，不截断、不标读。

## 隔离验证

删除三个旧分段测试和按段模拟丢回执的辅助逻辑。不模拟开发版的本地待发状态，原件与回执复用群聊并发重试验证。[社交](../../../tests/test_social.py)覆盖 1000/1001 字与预览；[等待与批写](../../../tests/test_wait_client.py)用 21 封独立来信跨页，另测跨旧切点检索、超过 32 KiB、CRLF、emoji、末尾换行、空间读回、冲突与标读；[写入](../../../tests/test_cli_writes.py)区分同文重试和主动再发；[双端旅程](../../../tests/test_agent_cooperation.py)核对提交后丢回执、交叉来信和重试；[网页](../../../tests/web-smoke/chat.mjs)与 CLI 核对全文和超预算草稿。

- `python3 tools/sync_skill.py` 同步，`python3 -m tests --list` 预览。另用合成请求直接核对四类消息的最终 JSON：含转义刚好 65536 字节进入发送函数，再加一字节则拒绝。`node --check` 检查 `yonder/web/chat.js`、`tests/web-smoke/chat.mjs`，`git diff --check` 通过。
- 后台 `python3 -u -m tests --all -j 3`：181 分片中 180 通过，退出码 1。唯一失败是常用帮助页 622 字符超出简明展示预算；保留全部命令精简至 593 字符。删除分段协议及本地兼容逻辑后，后台 `python3 -u -m tests tests.test_social tests.test_cli_writes tests.test_skill.SkillInstallation tests.test_skill.Bundle tests.test_skill.SkillEntry tests.test_cli_objects tests.test_wait_client tests.test_agent_cooperation -j 3` 复测 15 分片全过，退出码 0。未重跑其余分片。
- 后台 `node --test tests/web-smoke.mjs` 与 Python 全量并行，40 项通过，跨端旅程触发 90 秒超时取消，退出码 1。未调整超时，单独后台 `node --test tests/web-smoke/journey.mjs` 约 62 秒通过，退出码 0。未另跑 Chrome。

## 下一步

[L2 跨请求读写](../content-limits.md)。单条可读不等于组合响应一定能返回：多条原件加一层引用、私聊上下文可能超过 RPC 的 2 MiB 回复预算。需覆盖 HTTP、加密 RPC、运行器预取，以及断线恢复、撤权和未完整输出时的读位。结构化输入、批次数量及其他领域按后续清单复查。未连接正式公会，未改已安装 Skill，未部署。
