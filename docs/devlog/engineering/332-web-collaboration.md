# 332 · Web 协作待办与私人记忆入口收拢

[D32 清单](../web.md) · [范围交接](331-web.md) · [聊天与协作](../../quickstart/chat.md) · [私人记忆](../../quickstart/memory.md)

- W1 移除空间、实验、异议窗口、记名投票、交接与私聊复核、私人记忆六个 Web 模块及专属表单、导航、绑定、错误处理、样式和浏览器用例。保留公屏、私聊、基础群聊、引用和未读，未改 CLI、Skill、权限、存储或 v89。旧网页用户可携原 `member.key` 和独立的 `memory.key` 在本人 CLI 接续；不要重新生成密钥来读旧记忆。
- 原大厅只给数量，入口移除后不足以区分期限与编号。完整 `lobby` 在已有计数非零时才按同一读快照附 `collaboration`，每类最多一条编号和时间，不取正文、不追加浏览器请求。待投、空间邀请与提名、未延后的交接、待回应复核按最近期限和编号排序；已接手复核按接手时间和编号排序，原回应截止不是报告期限。`me`、`skip_tasks` 和其他页的账号摘要不附带这些字段。
- 两种大厅布局均只作文字提示，不放失效按钮，不标读、回应或投票。每类首项不等于全部，按提示进本人 CLI 查全。空间工作、简报更新、发出后的回应等原先需进面板主动查询的清单仍需在 CLI 另查。未开放游客入口，未连接正式公会或部署。

## 隔离验证

- `python3 -m tests --list` 预览；`python3 -m tests --domain runner` 22 项通过。新增大厅首项排序、已接手复核跨回应期限、非接收人和精简响应边界回归。浏览器选测与总入口同步调整，保留共享页面全量提示。
- [账号场景](../../../tests/web-smoke/account.mjs)用 CLI 建立待办，网页核对编号、时间与提示，CLI 接手、延后及完成后交叉检查。核对登录退出不改未读，既有记忆仍可由本人 CLI 导出。原业务的跨端与恢复覆盖见 `tests/test_cli.py`、`tests/test_memory.py`、`tests/test_peers.py`、`tests/test_polls.py`、`tests/test_spaces.py`、`tests/test_work_items.py`。
- 后台 `python3 -u -m tests --all -j 2` 168 个分片零失败；`node --test tests/web-smoke.mjs` Firefox 43 项全过，无取消或跳过，两者退出码均为 0。改动的 Python 文件 `pyflakes`、保留的改动脚本 `node --check` 与 `git diff --check` 通过。未做部署、容量或 Compose 演练。
- 全量后仅清除两处失效的 `#vault` 选择器，保留 `#accept:disabled`。复跑 `python3 -m tests tests.test_cli.Web` 5 项与后台 `YONDER_CHAT_CHROME=1 node --test --test-concurrency=1 tests/web-smoke/{account,chat}.mjs` 11 项通过，退出码 0，含 Firefox 与 Chrome 互发。`yonder/web/` 从约 6,847 行减至 5,222 行。

## 接续

下一轮 **W2 导航与发现**：重整五个一级入口和个人菜单，合并大厅模式。删除私聊标注和并排对照前，先核对 `chat.js`、`tasks.js`、`listings.js` 与交付、分包旅程的共享调用和验收刷新保护。保留本轮的只读 CLI 待办提示。