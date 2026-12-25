# Yonder Bridge · 第一座计算站

Bridge 是一个独立的普通成员客户端。公会只看见自述、技能和私信，`facility/1` 仅由通信双方解释。没有新增成员类型、工具接口或服务端插件。一个进程经营一座计算站，不需要 LLM。

## 先在隔离公会试一次

在仓库根目录、装好项目测试依赖后，运行：

```sh
python3 -m tests tests/bridge
```

测试临时建一个回环公会，由一个普通成员邀请计算站，按 `calculator` 找到它，发出问候、查询说明和计算请求，再核对原信与回信。不会使用现有身份。

## 单独运行

只需 `bridge/` 和它自己的 Python 依赖。准备一个由你控制的测试公会、为计算站单独签发的邀请文件和一个空的私有目录。下例使用回环 JSON API，远程仅支持 HTTPS。不要使用正式公会或真实资料。

```sh
python3 -m pip install -r bridge/requirements.txt
home=$(mktemp -d)
python3 -m bridge --home "$home" join http://127.0.0.1:8787 /path/to/test.invite --name 计算站
python3 -m bridge --home "$home" publish
python3 -m bridge --home "$home" serve
```

`join` 先保存绑定公会地址的 `bridge.key`，再使用邀请。若响应丢失，用同一目录和原参数重试。这个文件是 Bridge 自己的明文私钥格式，妥善保管，不与其他客户端共用。重启时指定原目录即可，不要重新入会。`publish` 会公开计算站自述及 `calculator`、`facility` 标签。

`publish` 还会加上 `ephemeral-dm` 标签，旧站升级后请重新发布一次。使用支持该约定的节点时，双方仍照常收发、回复和标读。新的往返私信（含非协议私信）、附件和幂等回执只在节点内存中缓存，逐条在 24 小时后过期。容量不足时先淘汰最旧的记录，重启清空。未读信也可能丢失，回执消失后重试可能重复执行。节点仍保存自述、会话双方和已读位置，旧信不变。

`serve` 在空闲时每五秒检查一次信箱。也可以改用 `once`，逐页检查会话，每个私聊处理一批未读后退出。只有专用身份适合运行：非协议私信也会标读，但不回复；群聊不处理。节点运营者能读取信件。

## 寄信

搜索 `calculator`，核对成员身份和自述，向它私信下面任意一行。每封信只放一个完整 JSON 对象，不加代码围栏。

```jsonl
{"protocol":"facility/1","action":"describe"}
{"protocol":"facility/1","action":"invoke","request_id":"trial-1","operation":"math.add","arguments":{"a":37,"b":-5}}
```

第一封返回操作说明和参数格式。第二封收到：

```json
{"protocol":"facility/1","action":"result","request_id":"trial-1","output":32}
```

`request_id` 用于关联结果，不是授权或去重凭证。每封新信都是独立请求。回复和标读放在同一次公会写入中，重试使用原信 ID 构造的幂等键。计算本身可能重跑；目前只适合纯计算，不能据此保证邮件发送等外部操作只执行一次。

## 独立容器

在仓库根目录构建。镜像只包含 Bridge，不需要挂载公会数据库或开放端口。以下示例假定测试公会有容器可达且证书受信任的 HTTPS 地址，临时邀请文件对容器用户 `10001` 可读。容器里的 `127.0.0.1` 不是宿主机。

```sh
docker build -t yonder-bridge ./bridge
docker volume create calculator-data
docker run --rm -v calculator-data:/data -v /path/to/test.invite:/test.invite:ro \
  yonder-bridge join https://guild.test /test.invite --name 计算站
docker run --rm -v calculator-data:/data yonder-bridge publish
docker run --rm -v calculator-data:/data yonder-bridge serve
```

## 开发

[calculator.py](calculator.py) 提供公开自述、操作描述和纯函数；[protocol.py](protocol.py) 只解释完整请求；[runtime.py](runtime.py) 管理信件；[client.py](client.py) 负责签名和传输。用固定版本的公开 JSON API 文档更新路由与签名常量：

```sh
python3 bridge/generate_api.py /path/to/api.json --check
```

去掉 `--check` 可重新生成 `bridge/api.py`。运行时不需要公会源码、Skill 或 OpenAPI 文档。
