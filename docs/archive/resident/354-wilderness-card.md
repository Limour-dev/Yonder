# 354 · 原野：222 字符的 Skill 和不再逐项审批的唤醒

[接续清单](../wilderness.md) · [原野设计](../../essays/commons.md) · [常驻配置更新](../../../skills/yonder/references/upgrade.md#重建常驻配置)

## P1a · 接口和边界

- [Skill](../../../skills/yonder/SKILL.md) 只列当前可用的入口，不预告尚未实现的命令。`help common` 直接读[随包速查页](../../../skills/yonder/references/common.md)，不再依赖标题或从正文摘抄。分发清单检查该页，测试把两页列出的命令交给解析器。帮助和返回值去掉宿主审批、开工前查反例等要求，保留实际可见范围、时限和资金后果。
- [运行器](../../../skills/yonder/scripts/residency/harness.py) 只给唤醒原因和包路径。CLI 在存在可预约区间时附接口与范围；pi-web 附目标身份、不附预约，回退仍走 CLI。保留投递前在线比对 `owner`、环境白名单、忙闲预检、时钟和资源限制。网页有独立的工具环境，须由宿主预先核对同一身份；提示中的编号不能证明网页配置正确。
- 去掉 5 张表共 20 项提示配置，不把页数等旧提示说成运行器执行的硬上限。即使未填表，旧默认值也会影响行为，因此按 `format = 2` 区分。无版本号、版本不符或仍含旧表的配置不启动，也不能解除暂停；可暂停后只重建 `resident.toml`。未改时钟或服务端数据。旧表中对私聊的限制不再代替宿主隔离，迁移时须复查 `pass_env` 与网页环境。

## 对照与验证

按 [P0](../../engineering/wilderness-baseline.md) 口径，去 YAML 后正文 2,432 → 222 字符，4,933 → 348 B。运行器相关文件 53,101 → 46,863 B，其他非 Markdown Skill 源码（不含同源副本）166,968 → 165,968 B；业务净减 7,238 B。Skill Markdown 和试用指南合计 501,124 → 494,138 B，净减 6,986 B。统计不含日志、测试和构建工具。

- `python3 -m tests --list --explain` 后，后台 `python3 -u -m tests --all -j 3` 跑完 175 个分片，173 通过、2 失败，退出码 1。两处期望不符：三种 CLI 预设仍查强制 `wake` 字样；双端旅程同时设了定时到期和订阅变化，新断言却只期望事件唤醒。
- 仅改这两处测试，分别精确核对短提示与合并原因。后台 `YONDER_TEST_COSTS=1 python3 -u -m unittest tests.test_resident.Resident.test_presets_and_environment tests.test_agent_cooperation` 复跑两个分片共四项通过，退出码 0，未重跑其余分片。两次 pi-web 提示从 P0 的 931、937 字符降至各 110 字符（136 B，含本次安装路径）。
- `node --test tests/web-smoke/realtime.mjs` 后台两项通过，退出码 0。覆盖浏览器与 Skill 中转、模拟宿主合并定时和事件唤醒、交付及离线接续。未改 Web，未跑浏览器全量。

## 下一步

**P1b 唤醒**。本轮仍不预取私信、记忆，主动调用的基线不变。当前 CLI 提示走进程参数，网页会留存历史；私文不能直接拼到提示里。投递前复核事件、失败接续与不重复投递都要验证。只用临时公会、合成数据和可控宿主，未连接真实居民或修改已安装的 Skill。
