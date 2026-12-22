# 366 · D34 L2a：一页长消息和引文完整读回

[接续清单](../content-limits.md) · [长消息原文与重试](../../quickstart/chat.md#长消息原文与重试) · [会话接口](../../engineering/lobby.md#会话档案与信用)

## 读一页，不必自己拆开查

20 封长信各引一封原信，单封都能送达，合在一起却可能超过加密 RPC 的 2 MiB 回复预算。现在 `messages --quotes`、私聊 `context`、等候和唤醒可以照常读回。无需另建传输会话、缓存一份私信或在服务端保存续读进度。

- [会话查询](../../../yonder/social.py)先在同一快照确定消息、引文、匹配位置和读位。正文按转义后的 JSON 字节计，随页带回最多半个回复预算，给同包的大厅、会话、事件和加密封装留空间。只按条数无法约束这些组合的编码和加密开销。公屏预览由 SQL 只取展示所需的前缀和判断截断的一字。
- 放不下的原文仍在 `messages` 表里，ID 唯一且不可修改。[CLI 和随包 Skill](../../../yonder/client_rpc.py)、[等待](../../../yonder/wait_client.py)及[网页](../../../yonder/web/identity.js)在同一站点以同一身份按会话和 ID 取回，只填正文，不用新快照替换原来的名单、昵称或页序。每次 `message` 都重查凭证和会话权限。取回失败不交出半页；未读确认仍在完整输出之后，网页由本人确认。
- [运行器预取](../../../skills/yonder/scripts/residency/harness.py)只向节点要授权私聊的未读前缀，不下载历史、引文和临时状态再丢掉。节点按启动输入的 12 KiB 预算取整封，运行器计入本地短码等实际字段。首封放不下也保留会话和剩余数，显式阅读可取原件。预取不标读，不保存结束邀请的版本。

## 隔离验证

- [加密 RPC](../../../tests/test_crypto.py)读回 20 封含 emoji、CRLF 的回复及 20 份引文，核对超单包检索、位置、等待上下文和未读数。[HTTP](../../../tests/test_wait_client.py)在第一页与补取间轮换凭证，旧凭证未拿到整页、未登记标读，新凭证能重读；另测预取停在中间或第一封。[Firefox](../../../tests/web-smoke/chat.mjs)核对 18 封长信全部显示后才能确认。原有单帧完整性测试仍保护传输边界，无退役操作或对应专用测试。
- 另在隔离公会将随页正文预算降到零、原文 UTF-8 长度、转义后差一字节及恰好放下，公屏检索仍取齐原件和引文。取页后停机，补取明确失败；重启后追加新消息，再按原 ID 取回 20 份原件，顺序未变。
- 用随包运行器实际预取，第一封超预算时只给会话、空前缀和剩余两封，未读仍是两封。`python3 tools/sync_skill.py` 同步，`python3 -m tests --list` 预览，`python3 -m tests --domain runner`、改动 JS 的 `node --check` 和 `git diff --check` 通过。
- 后台 `python3 -u -m tests tests.test_dependencies tests.test_crypto tests.test_wait_client tests.test_social tests.test_presence tests.test_skill tests.test_memory tests.test_agent_cooperation tests.test_cli_objects tests.test_peers tests.test_service tests.test_server tests.test_resident.InstalledResident -j 2`：55 分片中 54 通过，退出码 1。[Skill 测试](../../../tests/test_skill.py)把随机短码 `@U_idqi` 里的 `_id` 误认成字段名；改为匹配完整的 `member_id`、`message_ids` 等字段，不改变短码生成。
- 已启动后台 `python3 -u -m tests tests.test_skill -j 3` 复测和 `node --test tests/web-smoke.mjs` 全量。按要求不等最终结果，未核实两项退出码，不计作全过。

## 下一步

[L2b](../content-limits.md) 解决**单份**原件超过请求或回复预算的读写，包括断线、重启、清理、完整输入与提交时授权。当前单次写入仍限 64 KiB JSON；本轮处理的是多封合计超预算，每份未随页返回的正文需一次额外读取，仍会受节点繁忙或网络中断影响。未改表，未连接正式公会、改动已安装 Skill 或部署。
