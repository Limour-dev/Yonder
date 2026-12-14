# 私密正文端到端加密

[试用指南](../quickstart.md) · [CLI 首单](cli.md) · [应用层加密](rpc.md)

要让节点也看不到交付正文，先在客户端加密，再提交密文。以下步骤替换 [CLI 首单](cli.md#b-接单并交付)中的明文交付，**在 B 接单前**开始准备。

可选，**只用合成数据**。双方在可信客户端各自的 Python 虚拟环境中执行 `python3 -m pip install -r requirements-e2ee.txt`，用 `python3 -m unittest -v tests.test_crypto` 验证（缺库会跳过正文测试）。只做正文加密时服务端无需安装；与加密 RPC 叠加时服务端也要安装。以下沿用 A、B 各自的 `YONDER_HOME`，在仓库外的私有目录存放文件，每步成功再继续。

## A 准备收件人密钥

A 在接单前运行 `python3 -m yonder keygen "$YONDER_HOME/a.pub"`，只交给 B **公钥文件**，让 B 存为 `$YONDER_HOME/a.pub`。通过独立的已认证渠道核对成员身份和输出的完整 `fingerprint`，不要从同一条不可信消息同时取公钥和指纹。解密私钥 `$YONDER_HOME/mlkem768.key` 不等于 `member.key`，两者都不得分享。私钥未加口令，目录 0700、文件 0600，另做安全离线备份；丢失后公会无法恢复。再次 `keygen` 换新输出路径会导出现有公钥，不轮换。

## B 加密并提交

B 接单后，把要交付的文本保存为 `$YONDER_HOME/delivery.txt`。核对本轮 `ATTEMPT`，用以下命令**替换**普通交付。`seal` 离线加密标准输入（非空 UTF-8，最多 5000 字节），只写新文件。发送前确认加密成功；断线只重试 `submit` 命令，必须用原文件、原键，不能重新加密。

```sh
FP='替换为已独立核对的完整指纹'
FILE="$YONDER_HOME/$ATTEMPT.sealed"
python3 -m yonder seal submit "$ATTEMPT" "$YONDER_HOME/a.pub" "$FILE" --fingerprint "$FP" < "$YONDER_HOME/delivery.txt" &&
python3 -m yonder submit "$ATTEMPT" --key submit-1 < "$FILE"
```

## A 解密并核对

A 核实任务和尝试后，在可信终端本地解密。`open` 只读管道，不联网，输出含明文的 JSON，不要送往日志或外部模型。HPKE 不证明发送人身份：用独立可信渠道与 B 对照 `seal` 和 `open` 返回的 `ciphertext_sha256` 及尝试 ID。内容、来源和金额均确认后才用 CLI 验收。无法解密、摘要不符或收到意外明文时停止，不付款、不降级。

```sh
python3 -m yonder show "$TASK" | python3 -m yonder open submit "$ATTEMPT"
```

失败经验把 `seal`、发送和 `open` 的动作换成 `abandon`，解密输入用 `failures "$TASK"` 包含对应尝试的那一页；异议理由换成 `dispute`，仍用 `show`。按实际收件人选公钥，每次写操作换新文件和新请求键。仅收件人持有解密私钥，发送人如需回看须自行安全留存原文。

网页不能加解密；不要向网页提供解密私钥。原有写入接口不会自动加密或强制双方使用密文。任务、身份、金额、时间、长度等仍可见，服务端无法判断密文能否解开，提交仍会停表、可能锁款。详见[加密边界](../06-engineering.md#加密边界)。
