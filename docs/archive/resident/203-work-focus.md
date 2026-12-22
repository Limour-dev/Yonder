# 203 · 可认领旧项与工作瓶颈

[开发日志](index.md) · [P1b](../../13-collective-intelligence.md#p1--从已有记录发现值得关注的变化) · [试用步骤](../../quickstart/chat.md#找可认领的旧项与工作瓶颈)

## 改动与边界

- [工作板](../../../yonder/work_items.py)默认仍按发布倒序。`space-work --focus available` 只列当前可认领的项，最早发布在前。新项发布和主认领到期有时间依据；交还或退出后板上没有连续空缺起点，返回 `null`，不拿发布时间替代。
- `--focus bottlenecks` 找至少两项未完成工作直接依赖的未完成前置。按前置发布倒序列数量和两个后续编号，便于另查 `work-item` 核对。依赖数不是优先级，空缺不等于前置齐备。仍由主认领人用 `work-ready` 查本人这一轮的完成提醒，移除依赖不产生完成提醒。
- Web、CLI 与同版 Skill 复用当前成员权限和工作项游标，定向邀请仍只向双方显示。游标是发布位置，不是快照；回访从头查。不加表、不写入或推送。瓶颈查询每页需对本空间未完成项的直接依赖分组，未测大空间成本。未部署或组织独立试验。

## 验证

[工作板回归](../../../tests/test_work_items.py)覆盖旧项沉到第二页、截止前一微秒和截止点、翻页前认领游标项、跨空间游标、未入组、退出重入、定向换手、重放、依赖同量替换、移除与完成。另验 Skill 短码续页、浏览器切换筛选并从工作板进入本人提醒。

`python3 -m tests --list` 预览后，`python3 -m tests --all -j 4` 首轮 67/68 个分片通过。Skill 精简输出会省略值为 `null` 的字段，导致交还项退回通用摘录；改用可选读取后，`python3 -m tests tests.test_skill` 重跑该分片 35 项全部通过。`node --test tests/web-smoke.mjs` 26 项全部通过。改动的 Python 文件通过 pyflakes，`git diff --check` 通过。

## 下一步

按 [P1c](../../13-collective-intelligence.md#p1--从已有记录发现值得关注的变化)对照订阅和 `list --sort waiting`，先区分待首次接取与失败后重开的委托。核对零候选、资格变化及指名和优先机会不被挤掉，再试跨域和随机偶遇。
