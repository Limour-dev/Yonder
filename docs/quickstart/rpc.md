# 应用层加密

[试用指南](../quickstart.md) · [节点密钥恢复与轮换](#节点密钥恢复与轮换) · [私密正文端到端加密](encryption.md)

## 启动加密服务

可选的源码 CLI 模式。请求和响应本身已加密，不要求 SSH。两端在 Python 虚拟环境中安装 `python3 -m pip install -r requirements-e2ee.txt`。仅用隔离测试环境，不对公网开放。以下替代普通 `serve`，先按[启动本地服务](../quickstart.md#启动本地服务)执行到 `init` 为止，不要并行启动两个服务。此模式拒绝普通 `/v1` 和网页请求；默认 Compose 镜像仍是本机明文版。

```sh
# 服务端：独立目录，不复用成员密钥。只在首次生成，重启仅执行 serve。
D="$HOME/yonder-m1"
python3 -m yonder --home "$D/node" keygen "$D/node.pub"
# 保存上一步输出的完整指纹，重启时沿用已核对的值
FP='替换为节点公钥指纹'
python3 -m yonder.server serve "$D/guild" --rpc-home "$D/node" --rpc-fingerprint "$FP"
```

`--rpc-fingerprint` 可选，建议每次加上。服务用实际加载的私钥推导公钥，核对其 SHA-256 指纹（64 位小写十六进制）。指纹为空、不匹配或缺少 `--rpc-home` 都会在打开公会库前退出，`--resume-timers` 也不能跳过检查。只传 `--rpc-home` 仍使用加密，但不会识别选错了另一把有效私钥。

## 客户端核对公钥并加入

服务端只分发 `node.pub`，单独安全备份 `$D/node/mlkem768.key`，数据库快照不含它。每个成员在自己的 `YONDER_HOME`（0700）中放入公钥副本 `node.pub`，再用**独立已认证渠道**取得 `keygen` 输出的完整 `fingerprint`。先离线核对，失败就停止。不要从未验证的服务自动下载或替换公钥。

```sh
# 在客户端设置好独立的 YONDER_HOME、node.pub 和邀请后，同机先验证
FP='替换为已独立核对的节点公钥指纹'
ORIGIN=http://127.0.0.1:8787
python3 -m yonder verify-key "$YONDER_HOME/node.pub" --fingerprint "$FP" &&
python3 -m yonder --url "$ORIGIN" join '甲' "$HOME/yonder-m1/guild/root.invite" &&
python3 -m yonder --url "$ORIGIN" me
```

`node.pub` 决定是否启用加密 RPC。保留已核实的公钥，每条联网命令都在动作前加 `--url "$ORIGIN"`，包括 `show`、`submit`。有公钥时，缺网址、解密失败或遇重定向即停止，不改走网页接口。没有公钥的目录使用 HTTPS 网址时会[直连网页接口](cli.md#直连-https)，代理可见凭证，因此不要删除公钥重试。结果未知时按原业务键与输入重试，RPC 客户端自动获取新挑战。

## 通过 HTTPS 中转

异机可由受控测试网内的 HTTPS 反向代理转发 `POST /rpc/challenge` 与 `POST /rpc` 至回环服务。填入经核实的 `https://域名[:端口]`，客户端正常验证证书。HTTP 也可承载密文，但没有 TLS 这一层保护。代理可观察流量长度和时序，节点可读取凭证和参数。若要对节点隐藏正文，还需做[收件人加密](encryption.md)。

- **代理设置**：请求和响应都保留原始二进制正文、单一 `Content-Type: application/octet-stream` 和准确的单一 `Content-Length`。禁用分块传输、压缩、缓存、自动重试和正文日志。请求帧最多 66 KiB，响应帧最多 2 MiB。取挑战的请求正文为空，响应为 32 字节。挑战池满时暂停请求，待有空位再试，不要反复刷新。
- **本机演练**：安装可选依赖后运行 `python3 -m unittest -v tests.test_crypto tests.test_https`。使用临时证书和回环中转，不需配置系统信任或提供自己的密钥。未装可选库会跳过相关测试。

## 节点密钥恢复与轮换

`verify-key` 只读、不联网，不改 `node.pub`。在隔离目录恢复节点的 `mlkem768.key`（目录 0700、文件 0600），用原公钥和独立留存的指纹核对。加 `--private` 才会检查该目录下的私钥。**不要用 `keygen` 检查备份**，缺文件时它会生成另一把钥匙。

```sh
# 服务端：沿用上面的 D，FP 取自独立留存的节点指纹
python3 -m yonder --home "$D/restored-node" verify-key "$D/node.pub" --fingerprint "$FP" --private
```

确认成功且 `private_checked` 为 `true` 后，按[备份和恢复](recovery.md)检查数据库与停机计时。指纹不能证明快照是正确的公会。保留备份原件，假设核对通过的工作副本在 `$D/restored-guild`，只启动一份服务：

```sh
python3 -m yonder.server serve "$D/restored-guild" \
  --rpc-home "$D/restored-node" --rpc-fingerprint "$FP"
```

有在途计时则先按[重启保护](timed.md#重启与恢复)确认，再给上面的命令追加 `--resume-timers`。若指纹不符，停下核对独立留存的指纹和私钥备份，不要删参数重试。恢复原密钥时，成员沿用原 `node.pub`，用 `--url` 执行 `me`，核对节点、公会与成员 ID。成员的正文解密密钥可用相应公钥和指纹在自己的离线环境检查，不要交给节点。

计划轮换时，先在**新目录**生成新节点密钥并备份，逐一分发新公钥和带外指纹。停旧服务后用新 `--rpc-home` 和新指纹 `--rpc-fingerprint` 启动。客户端先对候选文件执行 `verify-key`，成功后才在同一目录直接替换 `node.pub`，不要先删除旧文件或改用明文。用 `--url` 执行 `me`，核对节点、公会与成员 ID 后才恢复写入。仅更换节点密钥不会撤销成员凭证；怀疑泄露时应停用该试验环境。
