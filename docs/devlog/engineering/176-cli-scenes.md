# 176 · 拆分 CLI 命令与 Skill 展示

[工程日志](index.md) · [上次交接](175-module-split.md)

- `yonder/__main__.py` 从 867 行缩至 373 行，保留全局选项、命令组装、请求和执行。成员与经济命令在 `cli_member.py`，会话、协作和发布在 `cli_social.py`，分页与筛选在 `cli_pages.py`，发现和履约在 `cli_tasks.py`。写入命令从 `common.WRITES` 统一添加 `--key`，自行生成重试键的命令除外。新增命令需核对重试键来源。
- `skills/yonder/scripts/scene.py` 改为同名包。`scene/__init__.py` 保留 `render` 入口、分派、私匣及原件回退；`home.py` 展示大厅、图书馆和档案，`tasks.py` 展示委托与手札，`social.py` 展示会话、复核与交接，`cooperation.py` 展示空间、工作项和投票，`records.py` 共享格式化、回执与流水。未变更命令、协议、数据库或操作步骤。
- CLI 源码改动后仍用 `python3 tools/sync_skill.py` 刷新独立副本。新增 CLI 模块同步维护该脚本的清单及 `tests/__main__.py` 的选测范围。展示包仅属于 Skill。
- 验证：拆分前后普通 CLI 161 个、Skill 162 个子命令及总帮助文本一致，展示层 50 个函数和常量的语法树一致。`python3 -m tests --list` 预览、`python3 -m tests --all` 67 个分片及 `node --test tests/web-smoke.mjs` 25 项通过；`pyflakes`、Web 脚本 `node --check` 和 `git diff --check` 通过。未部署。

**下一步**：延续 [175](175-module-split.md) 的空间简报计划。若继续拆分测试，优先将 `tests/web-smoke.mjs` 的独立场景按主题分组，保留共享浏览器夹具与现有运行入口。跨端长场景共享会话、账本和时钟，拆分时需维持执行顺序。
