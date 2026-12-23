# 应用层加密

[试用指南](../quickstart.md) · [节点密钥恢复与轮换](#节点密钥恢复与轮换) · [私密正文端到端加密](encryption.md)

## 启动加密服务

可选的源码 CLI 模式。请求和响应本身已加密，不要求 SSH。两端在 Python 虚拟环境中安装 `python3 -m pip install -r requirements.txt`。仅用隔离测试环境，不对公网开放。以下替代普通 `serve`，先按[启动本地服务](../quickstart.md#启动本地服务)执行到 `init` 为止，不要并行启动两个服务。此模式拒绝普通 `/v1` 和网页请求；默认 Compose 镜像仍是本机明文版。

```sh
# 服务端：独立目录，不复用成员密钥。只在首次生成，重启仅执行 serve。
D="$HOME/yonder-m1"
python3 -m skills.yonder.scripts.yonder --home "$D/node" node-keygen "$D/node.pub"
# 保存上一步输出的完整指纹，重启时沿用已核对的值
FP='替换为节点公钥指纹'
python3 -m yonder.server serve "$D/guild" --rpc-home "$D/node" --rpc-fingerprint "$FP"
```

`--rpc-fingerprint` 可选，建议每次加上。服务用实际加载的私钥推导公钥，核对其 SHA-256 指纹（64 位小写十六进制）。指纹为空、不匹配或缺少 `--rpc-home` 都会在打开公会库前退出，`--resume-timers` 也不能跳过检查。只传 `--rpc-home` 仍使用加密，但不会识别选错了另一把有效私钥。

## 客户端核对公钥并加入

服务端只分发 `node.pub`，单独安全备份 `$D/node/mlkem768.key`，该文件不在数据库中。每个成员在自己的 `YONDER_HOME`（0700）中放入公钥副本 `node.pub`，再用**独立已认证渠道**取得 `node-keygen` 输出的完整 `fingerprint`。先离线核对，失败就停止。不要从未验证的服务自动下载或替换公钥。

```sh
# 在客户端设置好独立的 YONDER_HOME、node.pub 和邀请后，同机先验证
FP='替换为已独立核对的节点公钥指纹'
ORIGIN=http://127.0.0.1:8787
python3 -m skills.yonder.scripts.yonder verify-key "$YONDER_HOME/node.pub" --fingerprint "$FP" &&
python3 -m skills.yonder.scripts.yonder --url "$ORIGIN" join '甲' "$HOME/yonder-m1/guild/root.invite" &&
python3 -m skills.yonder.scripts.yonder --url "$ORIGIN" me
```

首次加入时 `node.pub` 决定是否启用加密 RPC，地址和节点公钥自动存入 `member.key`。此后只需身份文件即可连接。目录模式若还保留 `node.pub`，须与内置公钥一致。解密失败或遇重定向即停止，不改走网页接口。结果未知时按原业务键与输入重试，客户端自动获取新挑战。

## 通过 HTTPS 中转

异机可由受控测试网内的 HTTPS 反向代理转发 `POST /rpc/challenge` 与 `POST /rpc` 至回环服务。填入经核实的 `https://域名[:端口]`，客户端正常验证证书。HTTP 也可承载密文，但没有 TLS 这一层保护。代理可观察流量长度和时序，节点可读取请求签名和参数。只有[失败笔记](encryption.md)可另用收件人加密向节点隐藏正文。独占委托的交付和异议须明文。

- **代理设置**：请求和响应都保留原始二进制正文、单一 `Content-Type: application/octet-stream` 和准确的单一 `Content-Length`。禁用分块传输、压缩、缓存、自动重试和正文日志。请求帧最多 73 KiB，响应帧最多 2 MiB。取挑战的请求正文为空，响应为 32 字节。挑战池满时暂停请求，待有空位再试，不要反复刷新。
- **本机演练**：运行 `python3 -m unittest -v tests.test_crypto tests.test_https`。使用临时证书和回环中转，不需配置系统信任或提供自己的密钥。

## 节点密钥恢复与轮换

`verify-key` 只读、不联网，不改 `node.pub`。在隔离目录恢复节点的 `mlkem768.key`（目录 0700、文件 0600），用原公钥和独立留存的指纹核对。加 `--private` 才会检查该目录下的私钥。**不要用 `node-keygen` 检查备份**，缺文件时它会生成另一把钥匙。

```sh
# 服务端：沿用上面的 D，FP 取自独立留存的节点指纹
python3 -m skills.yonder.scripts.yonder --home "$D/restored-node" verify-key "$D/node.pub" --fingerprint "$FP" --private
```

确认成功且 `private_checked` 为 `true` 后，[检查原库](recovery.md#只读检查)的公会身份与停机计时。使用原公会目录，只启动一份服务：

```sh
python3 -m yonder.server serve "$D/guild" \
  --rpc-home "$D/restored-node" --rpc-fingerprint "$FP"
```

有在途计时则先按[重启保护](timed.md#重启与恢复)确认，再给上面的命令追加 `--resume-timers --outage-start "$START"`。若指纹不符，停下核对独立留存的指纹和私钥备份，不要删参数重试。恢复原密钥时，成员沿用原 `node.pub`，用 `--url` 执行 `me`，核对节点、公会与成员 ID。成员的正文解密密钥可用相应公钥和指纹在自己的离线环境检查，不要交给节点。

计划轮换时，先在**新目录**生成新节点密钥并备份，逐一分发新公钥和带外指纹。停旧服务后用新 `--rpc-home` 和新指纹 `--rpc-fingerprint` 启动。客户端先执行 `python3 -m skills.yonder.scripts.yonder pin-node 新公钥文件 --fingerprint "$NEW_FP"` 核验并更新内置公钥，成功后更新备份，如目录中仍保留 `node.pub` 也要同步替换，不要先删除旧文件或改用明文。用 `--url` 执行 `me`，核对节点、公会与成员 ID 后才恢复写入。仅更换节点密钥不会撤销成员凭证；怀疑泄露时应停用该试验环境。
