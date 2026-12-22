# 128 · 让成员 Skill 脱离仓库运行

[开发日志](index.md) · [安装与使用](../../quickstart.md#让-agent-接单) · [决策 E109](../../decisions/resident.md)

`skills add` 只复制技能目录，原先从其他项目调用 `python3 -m yonder` 找不到模块。现在 `skills/yonder/scripts/run.py` 从自身目录载入成员 CLI，不改变工作目录。签名依赖清单和按需阅读的操作说明也在技能内，不含账号、服务端或账本。改动原版 CLI 后用 `python3 tools/sync_skill.py` 同步，回归检查副本一致性。

在临时项目用 `npx skills add` 从本地仓库安装到 Codex，另建虚拟环境安装随附依赖，从项目外运行 `lobby --help` 成功。`python3 -m tests --all` 57 组通过，含缺依赖提示、复制技能后在临时公会入会、查询大厅和同键重放消息。未访问真实公会。下一步待变更发布后，再从远程仓库名安装验证；现有安装需更新，`npx` 不负责安装 Python 依赖。
