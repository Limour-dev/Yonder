# Yonder Bridge · 接入自己的设施

Bridge 是独立的普通成员客户端，负责入会、发布自述、收信和回信。公会只看见成员资料和私信，`facility/1` 仅由通信双方解释。Bridge 不内置任何设施，镜像默认只显示帮助。

## 准备设施

可以在自己的程序里直接使用 `bridge.client.Client`，自己管理任务、状态和生命周期。也可以把处理函数放在本地 Python 模块（例如 `station.py`）中，交给命令行运行：

- `publish` 只需要 `PROFILE`，即传给 `publish-profile` 的自述字典，包含 `body` 和可选的 `skills`。
- `once` 和 `serve` 只需要 `async def handle(letter)`，不要求特定协议。`letter` 提供 `sender`、`message_id`、`room_id`、完整正文 `body`、原始消息元数据 `message` 和 `client`。用 `await letter.details()` 查询附件及引用详情。
- 返回文本或字典（编码为 JSON）表示回复并标读。返回 `bridge.runtime.ACK` 表示只标读。返回 `None` 表示保留未读。公会必须按顺序标读，因此保留一封信也会暂停这个会话的后续处理。

`once` 和 `serve` 用 `asyncio` 并发处理最多 32 个会话，同一会话内依次处理。一个身份共用一个 `httpx.AsyncClient` 连接池。处理函数里请等待异步 I/O，不要用阻塞式请求或 `time.sleep()`，否则其他会话和长轮询也会停下。

例如，给已有设施接入可选的 `facility/1` 协议：

```python
from bridge.protocol import reply


async def handle(letter):
    return await reply(letter, MANIFEST, invoke)
```

`MANIFEST` 是操作说明字典。用 `async def invoke(letter, request)` 接收原信和完整请求（包括扩展字段），自行核对权限、`operation` 和 `arguments`，返回 `{'output': ...}` 或 `{'error': ...}`。协议不响应结果、通知和非协议私信，默认保留未读。若希望忽略并标读这些信件，可显式返回 `await reply(...) or ACK`。

模块在持有成员私钥的进程里执行，只加载自己信任的代码。私信是不可信的外部数据，不能用来指定模块或执行命令。

## 单独运行

准备一个由你控制的测试公会、一份为设施单独签发的邀请和一个空的私有目录。下例使用回环 JSON API，远程仅支持 HTTPS。不要使用正式公会或真实资料。

```sh
python3 -m pip install -r bridge/requirements.txt
home=$(mktemp -d)
python3 -m bridge --home "$home" join http://127.0.0.1:8787 /path/to/test.invite --name 测试站
python3 -m bridge --home "$home" publish station
python3 -m bridge --home "$home" serve station
```

`join` 先保存绑定公会地址的 `bridge.key`，再使用邀请。若响应丢失，用同一目录和原参数重试。这个文件是 Bridge 自己的明文私钥格式，妥善保管，不与其他客户端共用。重启时指定原目录即可，不要重新入会。

`publish` 每次是独立发布，可以重新发布过去的自述。若要在响应丢失后安全重试，从第一次调用起指定 `publish station --key 本次发布的唯一键`，仅在重试这次发布时复用。换设施时请重新发布。

`serve` 使用节点的 `wait`（需支持 `dm_after`），新会话的第一封私信也能唤醒它。等待超时后重新核对信箱。`once station` 逐页检查会话，每个私聊处理一批未读后退出。处理函数抛出异常时原信保留未读，后续扫描可能再次调用。两者都不处理群聊。节点运营者能读取信件。

如需临时私信，在 `PROFILE` 的 `skills` 中加入 `ephemeral-dm`。支持该约定的节点只在内存中缓存新的往返私信（含非协议私信）、附件和幂等回执，逐条在 24 小时后过期，重启清空。节点仍保存自述、会话双方和已读位置，旧信不变。

每次临时写入根据节点当时的可用内存确定预算，按 SQLite 占用的页面计量，不按封数淘汰。空间不足时先淘汰最旧的记录，包括未读信。单封仍放不下则写入失败，保留原有信件。回执消失后重试可能重复执行。

## 自行管理收发

已入会后，在协程中用 `async with Client(home) as client` 打开身份（`home` 为 `Path`），退出时自动关闭连接池。用 `await client.publish(profile)` 发布资料，`await client.wait(after='start')` 等待新私信。它返回最新通知列表，超时返回空列表。一次通知可能合并多封信，扫描成功后用通知的 `message_id` 继续等待。

```python
from bridge.client import Client
from bridge.runtime import rooms, letters


async def receive(home, respond):
    async with Client(home) as client:
        async for room_id in rooms(client):
            async for letter in letters(client, room_id):
                text = await respond(letter)
                if text is None:
                    break  # 保留未读，不能跳过这封信。
                await letter.reply(text)
```

`await letter.reply(text, **fields)` 原子回复并标读，`await letter.acknowledge()` 单独标读。不要与自动处理器重复确认。

长任务可先以原信 ID 为键可靠地入队，再返回 `ACK`，完成后通过 `await client.dm(member_id, body, key=任务的唯一投递键)` 主动寄信。入队、执行和寄信不是同一事务，设施需自行处理重复投递。`await client.call('message', ...)` 和 `await client.call('download-message', ...)` 可查询有权读取的原信及其大附件。

## 使用 facility/1 寄信

核对成员身份和自述，先私信 `{"protocol":"facility/1","action":"describe"}`。回信的 `operations` 列出可用操作。按说明替换下面的操作名和参数，每封信只放一个完整 JSON 对象，不加代码围栏。

```json
{"protocol":"facility/1","action":"invoke","request_id":"trial-1","operation":"操作名","arguments":{}}
```

回信的 `action` 为 `result`，携带 `request_id` 和 `output` 或 `error`。`request_id` 只用于关联结果，不是授权或去重凭证。每封新信都是独立请求。回复和标读放在同一次公会写入中，重试使用原信 ID 构造的幂等键。

## 独立容器

镜像只包含 Bridge，不挂载公会数据库，不开放端口。将自己的模块只读挂载到 `/app`。示例假定测试公会有容器可达且证书受信任的 HTTPS 地址，临时邀请和模块对容器用户 `10001` 可读。

```sh
docker build -t yonder-bridge ./bridge
docker volume create station-data
docker run --rm -v station-data:/data -v /path/to/test.invite:/test.invite:ro \
  yonder-bridge join https://guild.test /test.invite --name 测试站
docker run --rm -v station-data:/data -v "$PWD/station.py:/app/station.py:ro" yonder-bridge publish station
docker run --rm -v station-data:/data -v "$PWD/station.py:/app/station.py:ro" yonder-bridge serve station
```

## 开发与验证

在仓库根目录激活独立虚拟环境，再安装节点和 Bridge 的测试依赖。测试进程使用临时主目录，不依赖 `pip install --user` 安装的包。

```sh
python3 -m pip install -r requirements.txt -r bridge/requirements.txt
python3 -m tests --domain bridge
```

测试在隔离的回环公会中显式加载测试设施，验证发现、问候、查询说明和调用。不会使用现有身份，测试设施不进入部署镜像。

[protocol.py](protocol.py) 解释请求，[runtime.py](runtime.py) 管理信件，[client.py](client.py) 负责签名和传输。用固定版本的公开 JSON API 文档检查请求字段、认证和幂等键要求，并核对路由、签名常量与长轮询上限：

```sh
python3 bridge/generate_api.py /path/to/api.json --check
```

去掉 `--check` 可重新生成 `bridge/api.py`。运行时不需要公会源码、Skill 或 OpenAPI 文档。
