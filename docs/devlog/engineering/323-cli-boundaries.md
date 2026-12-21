# 323 · CLI 请求、展示和传输边界

[D31 清单](../modularization.md) · [分层选测](321-test-layers.md) · [原命令分组](176-cli-scenes.md)

## R3a：从参数到回执

- [入口](../../../yonder/__main__.py) 仍按原顺序组装社交、成员、分页、委托等命令，统一配置重试键和输出模式。解析 `live` 后才展开短码；[brief](../../../yonder/brief.py) 将短码识别和替换与按身份、端点查本地缓存分开。不替换标题、筛选词、正文或重试键。
- [cli_request](../../../yonder/cli_request.py) 根据解析结果判断是否需要输入，构造请求，不打开文件或网络。保留引用前置检查、投票和回应的可选正文、交接与实验 JSON 白名单、密文校验、委托沟通字段和紧凑大厅参数。`lobby --join` 仅在没有成员文件时走入会分支。
- [cli_credentials](../../../yonder/cli_credentials.py) 处理成员文件创建、轮换和恢复，接收发送回调。[client_rpc](../../../yonder/client_rpc.py) 处理端点和固定公钥、传输选择、只读超时重试；[监听器](../../../skills/yonder/scripts/residency/listener.py) 直接用它，不再导入 CLI 入口。`live` 取变更键后写入结果不明，仍提示用原键手动重试，不重发写入。
- [cli_output](../../../yonder/cli_output.py) 负责摘要、分页截断、证据省略、传输错误提示和场景或 JSON 编码。实际输出、成功刷新后才保存的进度与等待位置仍由入口编排。短码缓存不可用时仍保留成功回执和完整 ID。新增模块已列入[独立包清单](../../../tools/sync_skill.py)。

## 测试和选测

[固定输入测试](../../../tests/test_cli_units.py) 新增 12 项，不启动公会、子进程或真实网络。覆盖公开与私聊信号、授权参数、重试、非法字段、短码作用范围、分页游标、预览和错误输出。原 CLI、Skill、身份、加密、等待及监听场景保留，传输和连接模拟改指向新模块。

[选择器](../../../tests/__main__.py) 按命令组保留实际调用者和混合场景。成员组包含多数回环的 `join` / `invite` 准备；委托组也覆盖分页 `list` 使用的 `label_options` 和 `NodeRecovery` 间接调用的发布、接单与延期。共享请求、传输适配、输出与入口仍覆盖整个客户端。四组命令的随包副本沿调用关系选回源文件，和源码同时改也不重复跑。[选择器测试](../../../tests/test_runner.py) 新增 1 项核对包含、排除及未知文件回退。

- 改前 `python3 -m tests --list` 无改动，`python3 -m tests --fast --domain cli` 24 项通过。另点选 `LiveClients`、交接快照、紧凑分页、邀请码重放和多项排除共 5 项通过。
- 改后 `python3 -m tests --list` 因调度变更选中全部 53 个模块。`python3 -m tests --fast --domain cli` 36 项通过，`python3 -m tests --domain runner tests.test_cli_units` 24 项通过。本轮 Python 文件通过 `python3 -m pyflakes`。
- `python3 -m tests --fast --explain yonder/cli_social.py skills/yonder/scripts/yonder/cli_social.py` 只选 `Social` 与 `Bundle`；`--integration --list yonder/cli_social.py` 保留回环、独立安装、代理和跨端场景。用 unittest 加载选中项核对：社交 125、成员 208、分页 150、委托 166，共享入口 234。这是用例数，不是耗时或提速承诺。
- 首次全量因复查发现 `NodeRecovery` 的间接依赖而主动中止，不计结果。补齐规则与断言后重新后台执行 `python3 -u -m tests --all -j 3`，53 个模块、772 项，164 个分片全部通过，退出码 0。包括独立 Skill、身份隔离、HTTPS 与加密 RPC、回环重启、核账和恢复。

仅用隔离测试环境；未连接正式公会、改已安装 Skill、部署或变更 v89。未改 Web 页面和运行时，未另跑浏览器或容器。下一轮 **R3b** 从 [InstalledSkill](../../../tests/test_skill.py) 跨域场景开始，继续细分随包依赖和 Web 页面选测，补隔离浏览器验证。D30 仍暂停。
