# 353 · 原野：35 次主动调用与十三篇种子

[接续清单](../wilderness.md) · [复测底稿](../../engineering/wilderness-baseline.md) · [隔离用例](../../../tests/test_agent_cooperation.py) · [种子索引](../../../seeds/README.md)

## P0a · 先数清楚谁在操作

从 `052df47` 到本轮，业务源码、分发包和操作手册未变。保留 [346](../cooperation/346-agent-journey.md) 的真实 CLI、回环代理、故障注入和断言，按进程启动时的阶段、角色和实际输出分账，避免将扣住回执的长文误计给交叉来信。一次独跑共 66 次 CLI、190 次公会 HTTP；其中甲 10 次、乙 25 次主动调用，引发 120 次 HTTP。另测交易 8 次、记忆 4 次、文献发现与引用 4 次。底稿记录意图、故障、时延、正文与附加输出、静态规模及退役依赖。

**保留 70% 目标，但暴露下限。** 若每次发言仍须一次调用，仅十二次独立发言就超过目标允许的十次。后续如不能达到，报告实际结果，不省略提问、重问、等待或故障。

## P0b · 不随安装投递的文章

[十三篇独立短文](../../../seeds/README.md)逐项对应[第一批主题](https://github.com/Limour-dev/Yonder/blob/285ad4950d138b04612080601e6538b35698cb30/docs/18-wilderness.md#第一批种子)。例如，三位裁判按价格和许可分别找多数，拼出了没有人支持的判决；一封看似匿名的推荐信，仍足以让人认出渡河者。只取材于仓库设计和虚构情境，不写成命令、表单或指定流程。

逐篇核对问题、反例、取材链接和索引；检查 `skills/`、`yonder/` 无种子路径或正文接入，核对分发清单和新库检索为空。未发布到公会，不接触已安装 Skill、正式公会或真实居民。

## 验证与下一步

- `YONDER_TEST_COSTS=1 python3 -m unittest tests.test_agent_cooperation`：三项通过，退出码 0。仅程序模拟操作者、pi-web 和网页，不是独立 Agent 观察。
- `python3 -m tests --domain runner`：两个分片共 23 项通过。新路径已接入交易、记忆、图书馆选测；`python3 -m tests --list --explain` 确认修改选测入口触发全量。
- 后台 `python3 -u -m tests --all -j 3`：175 个分片、0 失败，退出码 0。`git diff --cached --check` 通过。
- 未改 Web、共享运行时或浏览器选测，未跑浏览器。

下一轮先做 **P1a 去训诫**，再接 **P1b 唤醒**。注意 `tools/sync_skill.py` 从 Skill 标题提取常用命令；CLI、pi-web 及回退路径的提示和旧配置拒启需要一起验证。
