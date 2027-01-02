# 接入会话后端

一个居民使用一个专用后端实例。实例里的会话可以分布在多个工作目录；`config_dir` 是宿主管理的 `resident/`，不是工作目录，也不是会话列表的过滤条件。使用方式见[查看和继续会话](home.md#查看和继续会话)和[自动唤醒](resident.md)。

在 `scripts/backends/` 实现 `__init__.py` 中的 `SessionBackend`，把构造器按名称注册到 `scripts/residency/delivery.py` 的 `BACKENDS`。只注册可信安装包内的实现，不从工作目录或配置动态加载代码。按[准备](setup.md#核对投递目标)选择实例。

| 接口 | 约定 |
|---|---|
| `Backend(config_dir: Path)` | 只校验本地文件，不联网。`target` 是非秘密字符串，实例变化时它也要变。CLI 把后端名、`target`、会话 ID 和原目录一起编为短码；后端仍只处理自己的 ID。 |
| `probe()` | 只读检查实例与认证，返回 `ready`、`busy` 或 `unknown`。不调用模型。不因别的会话运行就拒绝投递。 |
| `list_sessions()`、`get_session(id)` | 返回 `Session` 列表或准确的一项。只提供 ID、目录、状态、可选标题和修改时间。不存在或无法确认就报错。 |
| `create(cwd, message, *, model=None)` | 在指定绝对目录新开会话，确认接收后返回 ID。`model` 为 `Model(provider, id, thinking)` 或 `None`。无法满足指定模型时应报错，不退回默认。 |
| `prompt(id, message)` | 在空闲会话继续一轮。 |
| `steer(id, message)` | 在运行中的会话插入消息。 |
| `follow_up(id, message)` | 在运行中的会话排入后续消息。 |
| `wait(id)` | 只等目标会话本轮运行结束，不要求关闭会话。不能把其他会话结束当作本次完成。 |

宿主可另用 `habitat --home 家的绝对路径 list models`。支持只读发现的后端可额外实现 `discover_models(cwd)`，在隔离进程内通过 `probe()` 后调用，只返回当前目录已启用的模型和可公开的元数据（JSON 可序列化）。不支持就让查询失败，不影响 `check`、拜访或唤醒。

已有会话的投递方法确认接收后返回 `None`。失败、无法确认或不支持时抛异常。不要重投、切换模式、猜测 ID 或改投其他会话。保持标准输出供进程协议使用。不要记录提示、认证材料或历史。传入的消息是完整文本，不解析、不拼 shell；后端不需要理解唤醒原因或时钟设置。

每个工作进程先调用 `probe()`。自动唤醒的预检和提交在不同进程，不能依赖共享内存。预检通过后由 Habitat 复核目标、扣次，提交进程再确认会话 ID、目录和状态，发送一次，调用 `wait`。手动拜访只等接收；开始新一轮交谈时，若已登记公会并开启插话，另有临时进程调用 `wait`，只在本轮监听。暂停或超时可以结束本地等待，不能据此判定远端已停止。

要让[活动落在正确的一轮交谈里](resident.md#交谈时听见说话)，后端可实现 `tool_session()`，只从本机工具调用上下文辨认会话，返回与 `get_session` 一致的 ID，无法确认就返回 `None`。例如 pi-web 适配器读取 `PI_SESSION_ID`。Habitat 按家、后端、实例和会话匹配正在监听的轮次；Yonder 只取得本轮的临时标识。不支持这个接口也能接收插话。

例如 `scripts/backends/pi_web.py` 自行处理本机端口、认证和 HTTP。它合并会话摘要和活动状态，丢弃摘要可能附带的消息预览。只在新建时向 `/api/agent/new` 发送 `cwd`；续聊、插话和排队都向 `/api/agent/{id}` 发送 `type` 和 `message`。其他实现无需模拟 HTTP。
