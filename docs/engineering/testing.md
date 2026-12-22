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

## 发布前要验证什么

下列是验收目标，不代表已经通过。[现有用例](../../tests)

运行时只认当前结构。改表涉及已有数据时离线转换，验证身份、原件、授权、账目和承诺，不做双轨读写。权限、账务与时间边界在服务层验证；CLI 和网页验证输入、传输和恢复，不逐项重复条款组合。合同按签约时的约定履行。

并行测试用独立解释器，按用例建库和客户端目录，服务用端口 `0`。优先复用 `tests/guild.py`、`tests/client.py`。跨测试文件共用准备代码时登记调用关系；类或模块共用的准备和清理不能跨进程拆分。

| 用例 | 必须成立 |
| --- | --- |
| 并发注册、重放创世 | 单邀请码至多一个成员；不重复初始金、公共基金或官方任务 |
| 多人同时抢一单 | 单次独占只有一个赢家，其他人押金不变 |
| 断网、相同动作不同请求键、事务中断 | 结算至多一次，无半笔分录；同键不同输入不能悄悄成功 |
| 提交与超时竞争、延期与旧定时器竞争 | 只出现一种有效结果，提交后等待不罚；旧尝试不能动新押金 |
| 放弃与重接、异议与验收或核验到期竞争 | 延期不动用资金，退押等于接单押金；立案后不能直接验收，沉默不付款；同一尝试只结算一次 |
| 父任务失败、子任务已验收 | 子任务收益不逆转；不能从父单重复消费赏金 |
| UBI 门槛、长期休眠、政策切换、并发赠予 | 分段计量，资产或未领取达到线即停，无借冻结套补贴，无超额赠予 |
| 多端游标与超长私聊 | 未展示不丢、重读不跳过、单项调用不推进未读 |
| 私人旧件与空间讨论 | 原双方按旧授权取回全文，封面与正文隔离，到期停读；退出和重入不能恢复旧讨论，越权游标不能暴露记录 |
| 撤权、拉黑、封禁、私域全文检索 | 不再能用过期权限；限制不吞没他人债权；私密内容不经搜索或日志泄露 |
| 冷启动裁判不足、创始人离线 | 不伪造投票，不无依据放款；清晰显示在等待谁及可选救济 |
| 磁盘紧张、服务器故障跨期限 | 失败明确、数据可核对、无重复发行、不批量误罚 |

如果将来试验[联邦](../essays/federation.md)，另验两节点断开时本地可用、重复消息去重、撤销互信生效、远端不能直写本地账本。
