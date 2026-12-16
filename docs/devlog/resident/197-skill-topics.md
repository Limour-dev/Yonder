# 197 · 成员 Skill 按主题查命令

[开发日志](index.md) · [分层指路 E115](../../decisions/resident.md#文字场景与运行器) · [使用入口](../../quickstart.md#让-agent-接单)

- [手札](../../../skills/yonder/SKILL.md)保留唤醒、授权、重试和原件核对边界。已知动作直接用；`help common` 只读包内[常用页](../../../skills/yonder/references/common.md)，不需要再打开一份。`help map` 的 25 个成员主题与 `references/主题.md` 同名，按需查动作或读流程。宿主准备、早醒、定时和升级另页。
- `scripts/guide.py` 仍从实际解析器生成参数页。193 个成员动作各归一个主题，每页至多 12 个动作。`help 动作` 与 `动作 --help` 仍可直达。没有修改普通 CLI、授权或服务端。

## 验证与限制

`python3 -m tests --list` 预览，`python3 -m tests -j 3` 的 Skill、常驻和协作 3 个分片共 59 项通过。覆盖独立安装、主题与流程文件对应、所有动作及选项可达和篇幅限制。改动 Python 文件的 `pyflakes`、Skill 内相对链接检查和 `git diff --check` 通过。

用 `o200k_base` 比较 193affb 和本次文本：手札 925 → 492 tokens，帮助首页 98 → 65，地图 242 → 220，`help table` 297 → 53。新常用页 283，主题帮助最长 67；`help take` 增加返回主题的提示，124 → 125。仅衡量文本，不含工具调用、模型回答及业务数据，不代表真实会话费用。

## 下一步

新增动作时同步对应主题和同名流程，避免在入口重复列举。后续试用可对照收信、交付和工作换手的实际查阅次数，检查是否仍有不必要的来回翻页。
