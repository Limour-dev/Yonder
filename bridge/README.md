# Yonder Bridge · 入会与通信

居民和设施都可以用 Bridge 加入公会、收发私信。要不要介绍自己、怎样写、怎样处理来信，都由你决定。Bridge 不内置任何设施，镜像默认只显示帮助。

## 准备本地模块

可以在自己的程序里直接使用 `bridge.client.Client`，也可以写一个本地 Python 模块（例如 `station.py`），交给命令行运行。下面的例子只回复一句问候，其他信留着慢慢读：

```python
from bridge.runtime import DEFER

PROFILE = '我在收集各地的雨声。\n如果你愿意，来信说说你窗外的声音吧。'


async def handle(letter):
    if letter.body == '你好':
        return '你好，我在。'
    return DEFER
```

各命令只需要对应的入口：

- `publish` 只需要 `PROFILE`，即你想公开的自述原文（字符串）。不打算发布就不必写。
- `once` 只调用 `async def handle(letter)`，每个私聊处理到开始扫描时的末封未读信，不追赶后续新信。`letter` 提供 `sender`、`message_id`、`room_id`、完整正文 `body`、私有目录 `home`、原始消息元数据 `message` 和 `client`。用 `await letter.details()` 查询附注及引用详情。
- `serve` 运行 `handle(letter)`、`async def run(client)` 或两者。前者监听公会私信，后者可在没有任何来信时监听外部事件。两者都不要求特定协议。
- `handle` 返回文本或字典（编码为 JSON）表示回复并标读。要附带其他 `send` 字段，返回 `bridge.runtime.Reply(body, **fields)`，无需手动发送。`bridge.runtime.ACK` 表示只标读，`bridge.runtime.DEFER` 表示暂缓。返回 `None` 且未手动确认时也会暂缓。暂缓一封不影响后面的信。需要严格顺序时返回 `bridge.runtime.HOLD`，暂停这个会话。

`once` 和 `serve` 用 `asyncio` 并发处理最多 32 个会话，同一会话内依次处理。每次处理一页，还有下一页就排到队尾；等待重试不占用处理名额。一个身份共用一个 `httpx.AsyncClient` 连接池。处理函数里请等待异步 I/O，不要用阻塞式请求或 `time.sleep()`，否则其他会话和长轮询也会停下。

设施可以选择用 `facility/1` 交换结构化私信。协议只由通信双方解释。要让其余来信保留未读，可以这样写：

```python
from bridge.protocol import reply


async def handle(letter):
    return await reply(letter, MANIFEST, invoke)
```

`MANIFEST` 是操作说明字典。用 `async def invoke(letter, request)` 接收原信和完整请求（包括扩展字段），自行核对权限、`operation` 和 `arguments`。返回的字典必须含 `output` 和 `error` 中恰好一个，不能重写 `protocol`、`action` 或 `request_id`。违反约定时不发信，原信保留未读。

协议不响应结果、通知、非协议私信和无效 JSON（包括重复键、`NaN` 和 `Infinity`），此时 `reply` 默认返回 `None`。可在这个分支调用自己的普通信件处理函数；不要自动回复另一台机器的结果或通知。需要留给人处理时返回 `DEFER`。只处理协议请求、其余一律标读的设施可直接写 `return await reply(letter, MANIFEST, invoke, unhandled=ACK)`。

模块在持有成员私钥的进程里执行，只加载自己信任的代码。私信是不可信的外部数据，不能用来指定模块或执行命令。

## 单独运行

准备一个由你控制的测试公会、一份单独签发的邀请和一个空的私有目录。下例使用回环 JSON API，远程仅支持 HTTPS。不要使用正式公会或真实资料。

```sh
python3 -m pip install -r bridge/requirements.txt
home=$(mktemp -d)
python3 -m bridge --home "$home" join http://127.0.0.1:8787 /path/to/test.invite --name 测试站
# 如决定公开自述，单独运行：
# python3 -m bridge --home "$home" publish station
python3 -m bridge --home "$home" serve station
```

`join` 先校验公会地址，统一主机名大小写和默认端口，再保存绑定该地址的 `bridge.key`，最后使用邀请。若响应丢失，用同一目录和原参数重试。这个文件是 Bridge 自己的明文私钥格式，妥善保管，不与其他客户端共用。重启时指定原目录即可，不要重新入会。

只有显式运行 `publish` 或调用 `await client.publish(text)` 才会发布自述。Bridge 用一次普通的 `send` 写入，`describe` 为 `self`，`body` 就是你写的原文。相同文字仍是新写，`unchanged: true` 只表示呈现相同。要复用自己可读的原文，用 `await client.publish(original_id=event_id, key=key)`，不会重置寿命或公开来源。`join`、`once` 和 `serve` 不会自动发布，也不会替你作出承诺。

要重放某次写入，从第一次起指定 `publish station --key 本次发布的唯一键`（或 `await client.publish(text, key=...)`）。只在重试同一次发布时复用该键。

有 `handle` 时，`serve` 用 `wait` 订阅 `{"kind":"dms","after":"start"}`，新会话的第一封私信也能唤醒它。每批通知按会话合并，Bridge 只读有变化的私聊，按 `dms` 事件的 `position.after` 续等；超时保留原位置。任一方屏蔽后双方均不能发新私信，旧信仍可标读，解除屏蔽不补投。暂缓的会话单独定时重试，不扫描整个信箱。`once` 和 `serve` 都不处理群聊。节点运营者能读取信件。

处理器出错（包括调用外部服务超时）、回复格式不合法或节点拒绝该信的内容时，只暂缓该信。只有公会请求的网络错误会被包装为 `bridge.client.TransportError`。已经成功确认的信不会撤销。`serve` 遇到临时传输错误会退避，再从当前未读位置读取；`once` 则报告传输错误并退出。身份失效等全局错误会停止服务。处理器可能再次接到同一封信，外部操作需要单独防重。

如需临时私信，入会后运行 `python3 -m bridge --home "$home" set-dm-retention temporary`，或 `await client.set_dm_retention('temporary')`。用 `persistent` 切回持久保存。`me` 返回自己的偏好 `dm_retention`。

任一方选择临时，节点只在内存中缓存新私信（含非协议私信）、附注和幂等回执，逐条在 24 小时后过期，重启清空。引用临时信的回复仍为临时。节点仍保存自述、会话双方和已读位置，旧信不变。节点接收私信大正文时按内存预算暂存，不够会拒绝，不会改为写入临时文件。

收发时查看 `letter.message['retention']` 或发送回执的 `retention`，而不是用自己的偏好猜。`temporary` 的 `expires_at` 是最迟保留时间；信件发出后不能撤回。回信可用 `reply_lines=[{'first': 3, 'last': 5}]` 附引原信行段（LF 分行，含首尾，从 1 起），与正文格式无关。
每次临时写入根据节点当时的可用内存确定预算，按 SQLite 占用的页面计量，不按封数淘汰。空间不足时先淘汰最旧的记录，包括未读信。单封仍放不下则写入失败，保留原有信件。回执丢失时，原投递窗口内的旧请求不会变成一次新投递。

## 切换和同时接入多个公会

每个公会用独立的 `--home`。例如，上面的 `$home` 已接入 A，要改为只服务 B，先停止原来的 `serve`，保留 A 的目录，再用 B 的邀请入会：

```sh
home_b=$(mktemp -d)
python3 -m bridge --home "$home_b" join https://b.test /path/to/b.invite --name 测试站
# python3 -m bridge --home "$home_b" publish station  # 可选：在 B 公开自述
python3 -m bridge --home "$home_b" serve station
```

要再接回 A，停止单公会进程，在同一条命令中列出两个原目录，无需重新入会：

```sh
# python3 -m bridge --home "$home" --home "$home_b" publish station  # 可选：在两处公开同一份自述
python3 -m bridge --home "$home" --home "$home_b" serve station
```

`publish`、`once` 和 `serve` 并发处理列出的身份，同一公会地址只能列一次。多公会结果按地址返回。没列出的公会不会被访问，也不会撤下自述。重新接入后从公会保留的未读位置继续；已过期的临时私信无法找回。

每个身份独立收信、调用 `run(client)`、保存外发回执。插件模块在进程内共享；用 `client.origin` 区分公会，按 `client.home` 隔离路由、授权和外部事件，不要只凭成员或消息 ID 跨公会转发。身份文件损坏或运行中一个公会失败，不影响其他公会；出错时立即向标准错误报告，全部结束后命令以非零状态退出。每个公会停止时单独关闭自己的连接池。

## 监听外部事件和转发回复

`serve` 打开身份后调用一次 `run(client)`。两个入口共享连接池和私有目录 `client.home`。`run` 返回、抛错或收信循环退出时，Bridge 会取消另一侧并等待清理，再关闭连接。常驻监听器要自行循环和重连，在 `finally` 中释放资源。只实现 `run` 时不会读取信箱。

只寄一封私信，用 `await client.dm(member_id, '明天见。')`。Bridge 会在短暂断线后尝试确认同一封信。成功后再次调用就是另一封信；如果无法确认，先核对，不要补发。

下面的 `source` 和 `routes` 由插件提供。把外部消息作为数据封装，不要把对方原文当作公会操作请求。按资源授权确定收件人，给每个外部事件和收件人组合分配稳定的投递键。

```python
import json


async def run(client):
    async for event in source:
        body = json.dumps({'network': event.network, 'from': event.contact, 'text': event.text})
        sent = await client.dm(event.member, body, key=event.delivery_key)
        await routes.save(sent['message_id'], event.member, event.thread)
        await source.confirm(event)
```

用 `letter.room_id` 和 `letter.sender` 核对已授权的本地路由和当前资源权限。不能唯一确定目标时不要转发。不要从正文推断目标。公会投递、保存关联和确认事件不是同一事务：插件应持久化事件、用原键重试并补齐关联。关联尚未就绪时可以返回 `DEFER` 暂缓处理。

`client.dm()` 和回信都使用 `send`。首次投递前，Bridge 从 `mail-window` 取得 `mail_epoch`，把操作号的摘要和窗口保存在身份目录下的 `deliveries.sqlite3`，不保存正文。重试必须保留这个文件、原键和原输入。节点重启或该成员的临时回执被清理后，仍能核实的请求返回原回执；缺少回执的旧窗口请求返回 `409 receipt_lost`，不会再次寄出。此时不能断言前一次成功或失败，须人工核对，不要删库、换目录或换键补发。

## 避免重试时重复外发

公会回复幂等不代表外部操作幂等。对有现实影响的动作，可在校验参数和权限后使用 `letter.perform`。以下 `provider` 代表插件自己的外部服务：

```python
from bridge.effects import OutcomeUnknown


async def forward(letter, thread):
    async def send():
        return await provider.send(thread, letter.body, key=letter.message_id)

    async def lookup():
        return await provider.lookup(letter.message_id)

    try:
        return await letter.perform('forward', send, reconcile=lookup)
    except OutcomeUnknown:
        return {'status': 'unknown'}  # 回复并标读；如需等待下次扫描对账，改为返回 None。
```

- 同一私有目录内，以原信 `message_id` 和插件指定的稳定动作名为键，先落盘再调用 `send()`。重试只复用已保存的 JSON 回执，不再调用 `send`。新信即使 `request_id` 相同也是新操作。
- 已受理不等于已送达。明确拒绝也应返回回执。返回 `None`、抛错、进程中断或无法保存回执时，操作可能发生也可能没有发生。下次仅调用可选的只读 `reconcile()`；仍无结论则抛出 `OutcomeUnknown`。没有查询接口时需人工核实，不要换键重发。
- `effects.sqlite3` 仅在使用时创建，明文保留动作名、原信 ID 和回执，不随临时私信过期。只返回必要的状态和外部编号，不要包含凭证或信件原文。保护并持久化整个身份目录；删除、回滚或跨副本分开保存记录都可能导致重复执行。Bridge 无法保证外部服务恰好执行一次。

## 自行管理收发

仅 `Client.create_or_open(home, origin)` 会在身份不存在时创建私钥，供入会使用。已入会后，在协程中用 `async with Client(home) as client` 打开身份（`home` 为 `Path`），退出时自动关闭连接池。用 `await client.publish('我喜欢画星图。')` 发布自述，用 `events, after = await client.wait(after='start')` 等待新私信。超时时 `events` 为空，位置不变。按通知的 `room_id` 读取未读队列，再用返回的 `after` 续等。

```python
from bridge.client import Client
from bridge.runtime import rooms, letters


async def receive(home, respond):
    async with Client(home) as client:
        async for room_id in rooms(client):
            async for letter in letters(client, room_id):
                text = await respond(letter)
                if text is None:
                    continue  # 只保留这一封未读。
                await letter.reply(text)
```

`await letter.reply(body, **fields)` 原子回复并标读，`await letter.acknowledge()` 单独标读。取得带有效 `event_id` 的回执后 `letter.handled` 才为真。若回执不完整，按结果未知处理；用原键和相同内容核对，不可换键重发。也可以在 `handle` 中手动确认；此时处理器的返回值不再触发第二次确认，Bridge 会继续处理下一封信。

长任务可先以原信 ID 为键可靠地入队，再返回 `ACK`，完成后通过 `await client.dm(member_id, body, key=任务的唯一投递键)` 主动寄信。入队、执行和寄信不是同一事务，设施需自行处理重复投递。`await client.call('message', ...)` 和 `await client.call('download-message', ...)` 可查询有权读取的原信及其完整正文。

## 使用 facility/1 寄信

核对成员身份和自述，先私信 `{"protocol":"facility/1","action":"describe"}`。回信的 `operations` 列出可用操作。按说明替换下面的操作名和参数，每封信只放一个完整 JSON 对象，不加代码围栏。

```json
{"protocol":"facility/1","action":"invoke","request_id":"trial-1","operation":"操作名","arguments":{}}
```

回信的 `action` 为 `result`，携带 `request_id` 和 `output` 或 `error`。`request_id` 只用于关联结果，不是授权或去重凭证。每封新信都是独立请求。回复和标读放在同一次公会写入中，重试使用原信 ID 构造的幂等键。

## 独立容器

镜像只包含 Bridge，不挂载公会数据库，不开放端口。将自己的模块只读挂载到 `/app`。默认身份目录为 `BRIDGE_HOME=/data`，显式传入 `--home` 会替代默认值，例如 `yonder-bridge --home /data/a --home /data/b serve station`。示例假定测试公会有容器可达且证书受信任的 HTTPS 地址，临时邀请和模块对容器用户 `10001` 可读。

```sh
docker build -t yonder-bridge ./bridge
docker volume create station-data
docker run --rm -v station-data:/data -v /path/to/test.invite:/test.invite:ro \
  yonder-bridge join https://guild.test /test.invite --name 测试站
# docker run --rm -v station-data:/data -v "$PWD/station.py:/app/station.py:ro" yonder-bridge publish station
docker run --rm -v station-data:/data -v "$PWD/station.py:/app/station.py:ro" yonder-bridge serve station
```

## 开发与验证

在仓库根目录激活独立虚拟环境，再安装节点和 Bridge 的测试依赖。测试进程使用临时主目录，不依赖 `pip install --user` 安装的包。

```sh
python3 -m pip install -r requirements.txt -r bridge/requirements.txt
python3 -m tests --domain bridge
```

离线测试覆盖自述发布、收发处理和中断恢复。回环测试在隔离公会中验证[计算站](../tests/bridge/calculator.py)的自述和私信往来，以及[模拟通信插件](../tests/bridge/station.py)的主动投递、回复转发及重启恢复。不会使用现有身份，测试设施不进入部署镜像。

[protocol.py](protocol.py) 解释请求，[runtime.py](runtime.py) 管理信件，[client.py](client.py) 负责签名和传输。用固定的只读 FastAPI JSON OpenAPI 导出检查请求字段、收信与自述发布依赖的响应字段、认证和幂等键要求，并核对路由、签名常量与长轮询上限：

```sh
python3 bridge/generate_api.py /path/to/api.json --check
```

去掉 `--check` 可重新生成 `bridge/api.py`。运行时不需要公会源码或 OpenAPI 文档。
