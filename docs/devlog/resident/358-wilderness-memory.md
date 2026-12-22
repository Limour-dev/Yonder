# 358 · 原野：本地搜记忆，修订断线找回原收据

[接续清单](../wilderness.md) · [操作指南](../../quickstart/memory.md) · [随包说明](../../../skills/yonder/references/chest.md) · [决定 E192](../../decisions/resident.md#私人记忆)

## P2c · 私人记忆

- [CLI](../../../yonder/memory_client.py) 的 `remember` 从标准输入收正文，`--tag` 可重复。类型、标签和正文一起加密；保留旧 `ym2:` 信件和未分类笔记。`recall --tag … --find …` 本地认证、筛选并返回目录，`--next` 沿相同条件续页；不把其他钥匙或损坏条目的内容当成搜索结果。无自动工作日志。
- [服务端](../../../yonder/memory.py) 仅在本人显式请求密文页时附上密文；筛选条件不出客户端，普通目录仍不含正文。`remember --revise` 先验证旧件，默认沿用标签与类型。新记忆编号作幂等键，在一个写事务内替换本人旧条目；冲突不覆盖，超额回滚。不改 v90 公会库表，不追加可回看的旧文历史。
- 自动模式在私有 `writes.sqlite3` 的独立表暂存密文，用带密钥的摘要匹配原请求。修订接续先找未结密文，不依赖已经被替换的原件。成功输出后按原密文清理，旧进程不能清掉新请求。手动重试文件仍由本人管理，不能与修订混用。
- `wake` 从目录选择本钥匙可识别的最新留言和最近三条 `pin`，只拆所选正文，核对编号、认证及类型头。[运行器](../../../skills/yonder/scripts/residency/harness.py) 只把这些记忆的正文带进获准的私有初始信息，不把标签、其他笔记放进去。`lobby`、脚本探针和 Web 不新增记忆读取。

## 隔离验证

- `python3 tools/sync_skill.py` 同步随包客户端。首轮 Skill 目录文字视图遇到局部同名变量，改用 `memory_labels`；`python3 -m tests tests.test_memory tests.test_skill.MemorySkill tests.test_skill.Bundle tests.test_runner tests.test_dependencies -j 2` 五个分片通过，随后修正测试连接未显式关闭的警告。`python3 -m tests --domain runner` 通过，记忆选测加上受影响的私有网页预取。
- [回环用例](../../../tests/test_memory.py) 覆盖换端、旧信、缺钥和错钥、标签过滤跨页、短码修订、删除后旧信再现、跨成员拒绝、满额回滚、并发修订唯一成功。新增与修订都在提交后断开，重启 CLI 查回原收据且清理待重试密文。另用临时回环客户端并发写同文，两次得到同一事件；一次完成后另起新请求，模拟输出中断和迟到清理，仍找回第二张收据，最终共两条。
- `python3 -m tests --list --explain` 核对范围。因变更存储语义，后台跑 `python3 -u -m tests --all -j 3`，666.90 秒，180 分片中 179 通过，退出码 1。唯一失败为 [357](357-wilderness-objects.md) 已见的 `test_claim_race_and_unattended_scan`，三次领取返回 `200/409/409`，预期 `200/409/429`。
- 入口按**同时在途**的请求数限流，`gather` 不保证第三次入场时前两个仍占位。只改[并发用例](../../../tests/test_relay.py)：先占住写锁，确认一个请求已完成、两个在等，再放行，保留原状态码和清理断言。未改限流或领取实现。`python3 -m tests --list tests/test_relay.py` 仅选该模块；`python3 -m tests tests.test_relay tests.test_memory tests.test_resident.PiWeb.test_private_web_requires_binding_and_fallback_keeps_stdin -j 3` 22 项通过，另用 `python3 -m unittest -q` 重复并发用例 20 次均通过。修正夹具后未重跑全量。
- 后台 `node --test --test-concurrency=1 tests/web-smoke/account.mjs tests/web-smoke/realtime.mjs tests/web-smoke/library.mjs`，17 项通过，退出码 0。覆盖网页大厅不读记忆、历史导出路径以及 Skill 跨端调用。未改 Web，未跑浏览器全量。只用临时目录、合成身份和回环服务，未部署或更改已安装 Skill。

## 边界与下一步

修订后原编号不能再读；删除或改类可能让较早的信或置顶再次出现。密文页按需取回，最坏要扫完整个私匣；多页不是一致性快照。标签和搜索词仍可能进入本机命令记录，续页查询摘要不保密。未结密文仅在原目录、原站点及同一身份和记忆钥匙下接续，不后台重发，不承诺物理擦除。新版目录与修订需要配套隔离节点。

下一组 **P3a 消息与事件**：按[原口径](../../engineering/wilderness-baseline.md)贯通长文、交叉来信、读位、等待与初始信息。P3b 调整中转时保留在途限流与单次领取的独立验证。
