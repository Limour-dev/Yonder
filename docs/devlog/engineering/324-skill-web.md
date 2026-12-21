# 324 · 独立 Skill 场景与 Web 选测

[D31 清单](../modularization.md) · [CLI 边界](323-cli-boundaries.md) · [选测用法](../../quickstart.md#环境与自动验证)

## R3b：独立安装与跨域场景

[原 InstalledSkill](../../../tests/test_skill.py) 的 29 个方法保留原名和断言，改按下表点选。公共 `SkillCase` 只提供准备和调用方法，没有类级公会、凭证或缓存。每项单独复制 Skill 到临时目录，`visit` 从仓库外用隔离解释器调用副本，禁用自动安装，清空继承的记忆配置。记忆场景显式绑定测试密钥。`cli` 仍运行源码客户端，保留两端互验。

| `tests.test_skill` 下的类 | 原场景 |
| --- | --- |
| `LibrarySkill` | 检索回原文、草稿、引用修订、通知、讨论（5） |
| `AgreementSkill`、`LettersSkill` | 通讯约定与和解许可（2）、定向回复与群信（2） |
| `SpaceSkill`、`PeerSkill`、`PollSkill` | 分工、窗口、实验、简报、备用与维护（7）、交接与复核（2）、群投票（1） |
| `MemorySkill`、`ReferenceSkill` | 新进程恢复记忆（1）、短码隔离与缓存写入失败（1） |
| `DiscoverySkill`、`BoardSkill` | 偏好、定向机会与关键词（3）、标签与重开分页（2） |
| `SubcontractSkill`、`CommissionSkill` | 重接后核对本轮子单和私信（1）、场景与精简输出往返（2） |

`Bundle`、`SkillEntry`、`SkillInstallation` 保留原入口、帮助、离线安装与共用目录多身份测试。`Bundle` 除逐文件比较外，还核对随包 Python 模块没有清单外副本。[选择器](../../../tests/__main__.py) 从 [sync_skill.FILES](../../../tools/sync_skill.py) 取得全部随包映射，不再只对部分 CLI 文件追溯源码。共享文件保持全量回退；`run.py` 补选 `LiveClients`。社交和委托两组都覆盖分包私信，委托还覆盖唤醒前发单，分页和入会准备继续保守覆盖。图书馆组选回搜索原文在内的全部五项。

## Web 与验证

[浏览器选测](../../../tests/browser.py) 按实际操作页面而不是静态导入闭包推荐主题。页面改动保留导航和跨页流程，`skill.mjs` 关联即时协作和文献；共享运行时、登录、大厅列表、试验工具和未知资源提示完整冒烟。Python 仍跑 `Web` 的五项接口测试，不自动启动 Node。[选择器测试](../../../tests/test_runner.py) 对照浏览器总入口、文件、主题合并与回退，并检查所有随包来源的选测一致性和混合调用。

- 改前 `python3 -m tests --list` 无改动；点选 `--domain runner`、`tests.test_cli.Web`、`tests.test_skill.Bundle` 和原检索、缓存两项，共 33 项通过。
- 改后 `python3 -m tests --domain runner tests.test_skill.Bundle tests.test_cli.Web` 35 项通过；`python3 -m pyflakes` 检查本轮 Python 文件通过。`python3 -m tests --list` 选中全部 53 个模块。用 unittest 加载选中项核对：`cli_social.py` 选中 115 项，`cli_tasks.py` 148 项，其中 `test_skill` 分别 42、34 项，均未重复。`--list yonder/web/library.js` 提示 `journey`、`library` 和 `navigation` 串行联调。
- 后台 `python3 -u -m tests --all -j 3`：53 个模块、776 项、164 个分片全部通过，退出码 0。包括无仓库只读安装、跨进程换钥、替换安装接续、入口参数、核账和恢复。
- 后台 `YONDER_CHAT_CHROME=1 node --test tests/web-smoke.mjs`：56 项中 55 项通过，含双浏览器聊天；与 Python 全量并跑时 `journey` 达到 90 秒上限被取消，整体退出码 1。两套任务结束后单独后台运行 `node --test --test-concurrency=1 tests/web-smoke/journey.mjs`，原用例通过，退出码 0。未改超时和断言。浏览器全部场景分次通过，不是整套一次通过；资源紧张时建议与 Python 全量错峰。

仅用隔离公会和临时安装，未改协议、v89、真实配置或已安装 Skill，未连接正式公会、部署或另做容器演练。下一轮 **R4a** 先对照 `service.py`、`validation.py` 的调用路径和图书馆成功、拒绝、重放、回滚与通知，再提取边界。D30 仍暂停。
