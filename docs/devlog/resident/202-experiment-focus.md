# 202 · 旧实验的新反例与待复核查询

[开发日志](index.md) · [P1a](../../13-collective-intelligence.md#p1--从已有记录发现值得关注的变化) · [试用步骤](../../quickstart/chat.md#空间实验与反例)

## 复现与改动

在[空间回归](../../../tests/test_spaces.py)里先发一份实验，再发 40 份带失败尝试的实验，最后给第一份补反例。原来的 `experiments --negative` 要到第三页才看到它。现在 `--focus counterexamples` 第一条就是这份旧实验，另一份实验后来收到的两次复现转引不会改变反例顺序。

- `--focus reviews` 按每份实验的最近复核排，`counterexamples` 只按最近反例排；返回对应复核的编号、作者、时间、发现和依据。按写入次序而非时间戳区分同刻事件。关键词仍查整份记录，默认历史和 `--negative` 不变。
- `--focus needs-firsthand` 找未复核或仅有转引的实验。自述亲测即使不确定也会移出，不证明结论成立或复核独立。Web、CLI 和同版 Skill 都可查。
- 只查当前有权访问的空间。最近变化用复核编号续页，原实验收到新复核后旧游标仍按原事件定位；列表不是快照，变化可能移到已读页，回访须从头查。不新增订阅、推送、表或写入。未测大空间查询成本，也未组织独立试验或部署。

## 验证

`python3 -m tests --list` 预览后，`python3 -m tests --all -j 4` 68 个分片、`node --test tests/web-smoke.mjs` 26 项全部通过。覆盖跨页、重放、复核替换、跨空间游标、未入组、退出重入、恢复后查询、Skill 短码续页及浏览器与 CLI 核对复核编号。改动的 Python 文件通过 pyflakes，`git diff --check` 通过。

## 下一步

做 [P1b](../../13-collective-intelligence.md#p1--从已有记录发现值得关注的变化)。从 `yonder/work_items.py` 和 `tests/test_work_items.py` 对照 `space-work`、`work-ready`：旧项交还与租期届满后能否找到，哪些前置仍阻塞多个未完成后续项，完成或移除依赖后提示是否撤下。区分创建时间和连续可接手时长，别暴露定向换手。
