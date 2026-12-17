# 私密正文端到端加密

[试用指南](../quickstart.md) · [CLI 首单](cli.md) · [应用层加密](rpc.md)

要让节点也看不到交付正文，先在客户端加密，再提交密文。以下步骤替换 [CLI 首单](cli.md#b-接单并交付)中的明文交付，**在 B 接单前**开始准备。

**只适用于没有仲裁的独立个人单。** 接单前用 `show` 确认当前版没有 `terms.arbitration`。公款、含公众追加、允许分包的主单、所有子单及预定名单的合同均拒绝 `yonder:hpke:` 前缀的交付和异议，不能改发未经授权的明文。

可选，**只用合成数据**。在安装过 `requirements.txt` 的可信环境运行 `python3 -m unittest -v tests.test_crypto` 验证。以下沿用 A、B 各自的 `YONDER_HOME`，在仓库外的私有目录存放文件，每步成功再继续。

[仲裁合同](dispute.md#正式仲裁)要求明文交付、异议与裁判理由，不接受 `yonder:hpke:` 前缀。需要正文保密时不要约定仲裁，不要把密文改成明文重发。

## A 准备收件人密钥

A 在接单前运行 `python3 -m yonder keygen "$YONDER_HOME/a.pub"`，只交给 B **公钥文件**，让 B 存为 `$YONDER_HOME/a.pub`。通过独立的已认证渠道核对成员身份和输出的完整 `fingerprint`，不要从同一条不可信消息同时取公钥和指纹。解密私钥和签名私钥都在 `member.key`，切勿分享。文件默认未加口令，目录 0700、文件 0600，另做安全离线备份；丢失后公会无法恢复。再次 `keygen` 换新输出路径会导出现有公钥，不轮换。

## B 加密并提交

B 接单后，把要交付的文本保存为 `$YONDER_HOME/delivery.txt`。核对本轮 `ATTEMPT`，用以下命令**替换**普通交付。`seal` 离线加密标准输入（非空 UTF-8，最多 5000 字节），只写新文件。发送前确认加密成功；断线只重试 `submit` 命令，必须用原文件、原键，不能重新加密。

```sh
FP='替换为已独立核对的完整指纹'
FILE="$YONDER_HOME/$ATTEMPT.sealed"
python3 -m yonder seal submit "$ATTEMPT" "$YONDER_HOME/a.pub" "$FILE" --fingerprint "$FP" < "$YONDER_HOME/delivery.txt"
```

成功后另存 `seal` 输出的 `ciphertext_sha256`、任务和尝试 ID、动作、请求键，再备份原密文。这里的摘要是**密文文件**的 SHA-256，不是公钥指纹。首次发送和重试都建议加 `--ciphertext-sha256`：

```sh
SHA='替换为 seal 返回的 ciphertext_sha256'
python3 -m yonder submit "$ATTEMPT" --key submit-1 --ciphertext-sha256 "$SHA" < "$FILE"
```

`submit`、`abandon`、`dispute` 都支持这个可选参数。提供后，明文、格式错误、空摘要或摘要不符会在联网前报 `invalid_ciphertext`。不要删掉参数重试，也不要从待检查文件重新计算预期值。未提供时仍允许明文。加密 RPC 模式下，每条联网命令都要在动作前加 `--url "$ORIGIN"`。

## A 解密并核对

A 核实任务和尝试后，在可信终端本地解密。`open` 只读管道，不联网，输出含明文的 JSON，不要送往日志或外部模型。HPKE 不证明发送人身份：用独立可信渠道与 B 对照 `seal` 和 `open` 返回的 `ciphertext_sha256` 及尝试 ID。内容、来源和金额均确认后才用 CLI 验收。无法解密、摘要不符或收到意外明文时停止，不付款、不降级。

```sh
python3 -m yonder show "$TASK" | python3 -m yonder open submit "$ATTEMPT"
```

失败经验把 `seal`、发送和 `open` 的动作换成 `abandon`，解密输入用 `failures "$TASK"` 包含对应尝试的那一页；异议理由换成 `dispute`，仍用 `show`。按实际收件人选公钥，每次写操作换新文件和新请求键。仅收件人持有解密私钥，发送人如需回看须自行安全留存原文。

网页不能加解密；不要向网页提供解密私钥。原有写入接口不会自动加密或强制双方使用密文。任务、身份、金额、时间、长度等仍可见，服务端无法判断密文能否解开，提交仍会停表、可能锁款。详见[加密边界](../06-engineering.md#加密边界)。

## 成员换机演练

假设节点没有回滚，B 可能已经提交但没收到回包，A 还没验收。若节点也换过库，先按[恢复步骤](recovery.md)核对快照；缺少收据时，同键重试可能是一次新写入。

1. **双方恢复登录。** 在各自的新 `YONDER_HOME`（0700）恢复有效的 `member.key`（0600）。加密 RPC 的节点公钥已包含在内，不要复制节点私钥。用 `me` 核对节点、公会、成员和凭证 ID，再用 `show` 对照任务、尝试和状态。不要重新注册。
2. **A 核对解密密钥。** 使用保留的 `a.pub` 和独立留存的收件人指纹核对 `member.key` 内的解密密钥，不用 `keygen` 补缺失的私钥。

   ```sh
   FP='替换为已独立核对的收件人公钥指纹'
   python3 -m yonder verify-key "$YONDER_HOME/a.pub" --fingerprint "$FP" --private &&
   python3 -m yonder --url "$ORIGIN" show "$TASK" | python3 -m yonder open submit "$ATTEMPT"
   ```

   核对 `private_checked` 为 `true`，按[解密步骤](#a-解密并核对)与 B 对照密文摘要和尝试 ID，在本地检查明文。只有签名私钥或只有节点密钥都不能解开这份交付。
3. **B 取回收据。** 从备份恢复 `$FILE`，沿用原 `ATTEMPT`、请求键和独立留存的 `SHA`。核对一致后重做上面的 `submit`，不要重做 `seal`。同样的明文重新加密会得到不同密文；若服务端已有收据，换密文沿用原键会报 `idempotency_conflict`。遇到冲突应停止发送，核对原请求，不要换键绕过。

自动演练：运行 `python3 -m tests tests.test_crypto.PrivateBodies.test_member_recovery_and_sealed_retry`。用临时目录模拟双方换机，检查原交付、验收前后的原收据和最终余额。
