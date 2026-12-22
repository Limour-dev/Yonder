# 开发环境与自动验证

[工作室](../../AGENTS.md) · [启动本地公会](../quickstart.md#启动本地服务) · [隔离演练](#隔离演练索引)

在仓库根目录运行：

- 日常开发：`python3 -m tests --list` 预览，`python3 -m tests` 验证相对 `HEAD` 的改动（含暂存、未暂存和未忽略的新文件）。无改动或只改 `docs/` 时不运行；Skill 内的说明文件也会选测。用 `--base HEAD~1` 对比上一提交和工作区。
- 只测本次工作：`python3 -m tests yonder/names.py` 按源文件选测；`python3 -m tests tests/test_identity.py tests.test_cli.Web` 指定测试文件、类或方法。显式传参后不读取 Git 差异。
- 按领域：`python3 -m tests --domain resident --explain` 只预览套件及选择原因，`python3 -m tests --domain library --domain social` 合并两域。可与显式文件或测试名合并去重，不再读 Git；不能和 `--all`、`--base` 混用。域名见 `python3 -m tests -h`。
- 依赖检查：`python3 -m tests tests.test_dependencies` 检查 Python 静态导入方向、循环、跨域接口和代表性调用方的选测。修改服务或 Skill 的 Python 源码时自动选中；`python3 -m tests --domain runner` 同时验证选择器和分片。规则与限制见[工程边界](README.md#模块化单体与分层回归)。
- 分层反馈：`python3 -m tests --fast` 只跑本次影响范围内已核对的单元和直接服务测试，`python3 -m tests --integration` 跑其余部分（含未分类、接口、跨端和恢复）。两者都能搭配 `--list`、`--explain`、`--domain`、路径、`--base` 或 `--all`。例如 `python3 -m tests --domain resident --fast` 不启动回环公会。**快速结果不能替代完整选测**；不指定层才跑整个选中范围。
- Python 全量：`python3 -m tests --all`。默认并发不超过 4，可用 `-j 2` 限制并发或 `-j 1` 串行排查。仍可用 `python3 -m unittest -v` 查看逐项结果。CLI 用临时公会、回环服务和独立进程，可设 `YONDER_TEST_PYTHON=/另一环境/bin/python3` 让 B 使用另一解释器，该环境也须安装 `requirements.txt`。

[选测](../../tests/__main__.py)沿调用关系合并范围，再按[层和分片](../../tests/plan.py)执行。[按影响范围选测](README.md#按影响范围选测)，跨模块本身不要求全量。共享内核、库结构和未知源码默认跑 Python 全量；变更权限、资金、存储或迁移逻辑时须跑 Python 全量。新测试类默认归集成层。浏览器和容器另行运行。

- CLI 帮助：`python3 -m yonder --help`、`python3 -m yonder.server --help`。
- Skill 发布副本：改动 CLI、依赖或手札常用路径后运行 `python3 tools/sync_skill.py`，新增客户端模块时同步更新脚本的文件清单。`python3 -m tests --domain skill` 验证成员端，`python3 -m tests --explain skills/yonder/scripts/yonder/cli_social.py` 查选测原因。
- 无仓库成员端验收（Linux）：`python3 -m tests tests.test_resident.InstalledResident.test_subcontract_across_skill_replacement`。测试端启动临时回环公会，仅用只读 Skill 副本操作三个成员，替换安装目录后接续分包并核账，不调用真实模型或系统定时器。
- 浏览器联调：在 Linux 上准备支持原生 WebSocket 的 Node.js 22.4+ 和近期版 Firefox，运行 `node --test tests/web-smoke.mjs`。单个场景可选 `node --test tests/web-smoke/realtime.mjs`（即时消息）、`node --test tests/web-smoke/child-review.mjs`（子单验收）或 `node --test tests/web-smoke/journey.mjs`（跨端流程与阅读）。测试用临时目录和独立浏览器配置，不安装扩展或 npm 包。正常使用网页不需要 Node.js。
- `python3 -m tests --list yonder/web/library.js` 同时列出 Python 测试和建议单独运行的浏览器命令，不会自动启动浏览器。共享入口和无法确定影响范围的页面改动，跑完整浏览器联调。

## 隔离演练索引

这些验证不连接创世公会。按场景查命令与核对项：

| 场景 | 操作与核对 |
| --- | --- |
| 负载 | [委托发现](../quickstart/docker.md#委托发现隔离演练) · [混合读写与到期](../quickstart/docker.md#混合负载演练) · [长读与 WAL 复用](../quickstart/docker.md#固定写入量与-wal-复用) |
| 故障 | [写连接重建](../quickstart/docker.md#复用写连接的故障演练) · [进程异常退出与 WAL 恢复](../quickstart/docker.md#写进程异常退出后的-wal-恢复) |
| 重启 | [原库只读检查](../quickstart/recovery.md#只读检查) · [停机补时](../quickstart/timed.md#重启与恢复) · [本人流水](../quickstart/cli.md#按事件查本人流水) |
| 成员换机 | [成员与密文](../quickstart/encryption.md#成员换机演练) |
