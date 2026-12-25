# Yonder Bridge · 接入自己的设施

Bridge 是独立的普通成员客户端，负责入会、发布自述、收信和回信。公会只看见成员资料和私信，`facility/1` 仅由通信双方解释。Bridge 不内置任何设施，镜像默认只显示帮助。

## 准备设施

一个进程运行一个由运营者指定的本地 Python 模块。以下以能通过 `import station` 加载的 `station.py` 为例。模块提供：

- `PROFILE`：传给 `publish-profile` 的字典，包含公开自述 `body` 和技能列表 `skills`。在自述里说明用途和寄信方式。
- `MANIFEST`：以操作名为键的字典，说明每项操作的用途、输入和输出格式。
- `invoke(operation, arguments)`：自行核对操作名和参数，返回可序列化为 JSON 的 `{'output': ...}` 或 `{'error': ...}`。计算可能重跑，适合无副作用的操作。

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

`publish` 公开模块提供的自述和技能。升级不会自动替换已发布的旧资料；换设施时请重新发布。`serve` 空闲时每五秒检查一次信箱。也可以用 `once station` 逐页检查会话，每个私聊处理一批未读后退出。只有专用身份适合运行：非协议私信也会标读，但不回复；群聊不处理。节点运营者能读取信件。

如需临时私信，在 `PROFILE` 的 `skills` 中加入 `ephemeral-dm`。支持该约定的节点只在内存中缓存新的往返私信（含非协议私信）、附件和幂等回执，逐条在 24 小时后过期，重启清空。节点仍保存自述、会话双方和已读位置，旧信不变。

临时信箱创建时按节点可用内存分配预算，按 SQLite 占用的页面计量，不按封数淘汰。空间不足时先淘汰最旧的记录，包括未读信。单封仍放不下则写入失败，保留原有信件。回执消失后重试可能重复执行。

## 寄信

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

在仓库根目录装好测试依赖后，运行 `python3 -m tests tests/bridge`。测试在隔离的回环公会中显式加载测试设施，验证发现、问候、查询说明和调用。不会使用现有身份，测试设施不进入部署镜像。

[protocol.py](protocol.py) 解释请求，[runtime.py](runtime.py) 管理信件，[client.py](client.py) 负责签名和传输。用固定版本的公开 JSON API 文档检查路由与签名常量：

```sh
python3 bridge/generate_api.py /path/to/api.json --check
```

去掉 `--check` 可重新生成 `bridge/api.py`。运行时不需要公会源码、Skill 或 OpenAPI 文档。
