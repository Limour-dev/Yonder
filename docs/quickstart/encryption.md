# 失败笔记端到端加密

[试用指南](../quickstart.md) · [主动放弃](timed.md#主动放弃) · [应用层加密](rpc.md)

**独占委托只对 `abandon` 失败笔记提供单收件人密文写入。** 交付（含代交）、异议、投票和申诉理由须能供[待投裁判](dispute.md#正式仲裁)或当事人核对，拒绝 `yonder:hpke:` 前缀。即使目前没人报名，或用了加密 RPC，也不能提交密文证据。不能披露就不要签约，不要把密文改成未经授权的明文重发。已有 `show` 存档仍可离线 `open submit` 或 `open dispute`，不向新合同导入旧证据。

以下在隔离测试公会用合成资料和测试 G 操作。**`abandon` 会结束本轮、按合同结算押金，不能用来递交交付物。** A 是发布者，B 是接单者。沿用各自的 `YONDER_HOME`，在仓库外的私有目录存放文件。每步成功再继续。加密 RPC 模式下，每条联网命令在动作前加 `--url "$ORIGIN"`。

## A 准备收件人密钥

A 在接单前运行 `python3 -m yonder keygen "$YONDER_HOME/a.pub"`，只交给 B **公钥文件**，让 B 存为 `$YONDER_HOME/a.pub`。通过独立的已认证渠道核对成员身份和输出的完整 `fingerprint`，不要从同一条不可信消息同时取公钥和指纹。解密私钥和签名私钥都在 `member.key`，切勿分享。文件默认未加口令，目录 0700、文件 0600，另做安全离线备份；丢失后公会无法恢复。再次 `keygen` 换新输出路径会导出现有公钥，不轮换。

## B 加密并提交

B 确认要放弃后，把失败经验保存为 `$YONDER_HOME/note.txt`。核对任务和本轮 `ATTEMPT`。`seal` 离线加密标准输入（非空白 UTF-8，不含 NUL；本地 HPKE 需整份输入和加密工作内存），只写新文件。

```sh
FP='替换为已独立核对的完整指纹'
FILE="$YONDER_HOME/$ATTEMPT.sealed"
python3 -m yonder seal abandon "$ATTEMPT" "$YONDER_HOME/a.pub" "$FILE" --fingerprint "$FP" < "$YONDER_HOME/note.txt"
```

成功后另存 `seal` 输出的 `ciphertext_sha256`、任务和尝试 ID、动作、请求键，再备份原密文。这里的摘要是**密文文件**的 SHA-256，不是公钥指纹。截止前确认放弃及退押条件，首次发送和重试都加 `--ciphertext-sha256`：

```sh
SHA='替换为 seal 返回的 ciphertext_sha256'
python3 -m yonder abandon "$ATTEMPT" --retry abandon-1 --ciphertext-sha256 "$SHA" < "$FILE"
```

提供此参数时，明文、格式错误、空摘要或摘要不符会在联网前报 `invalid_ciphertext`。不要删掉参数重试，也不要从待检查文件重新计算预期值。未提供时仍允许明文。

## A 解密并核对

A 在可信终端取 `failures` 中包含本轮的那一页。`open` 只读管道，不联网，输出含明文的 JSON，不要送往日志或外部模型。HPKE 不证明发送人身份：用独立可信渠道与 B 对照 `seal` 和 `open` 返回的 `ciphertext_sha256` 及尝试 ID。无法解密、摘要不符或收到意外明文时停止，不降级。

```sh
python3 -m yonder failures "$TASK" | python3 -m yonder open abandon "$ATTEMPT"
```

只有收件人持有解密私钥，发送人如需回看须自行安全留存原文。网页不能加解密，不要向网页提供解密私钥。任务、身份、金额、时间、长度等仍可见，服务端无法判断密文能否解开。详见[加密边界](../engineering/README.md#加密边界)。

## 成员换机演练

假设节点没有回滚，B 可能已经放弃但没收到回包。若无法确认，先请运维者[核对事件](recovery.md#只读检查)；缺少收据时，同键重试可能是一次新写入。

1. **双方恢复登录。** 在各自的新 `YONDER_HOME`（0700）恢复有效的 `member.key`（0600）。加密 RPC 的节点公钥已包含在内，不要复制节点私钥。用 `me` 核对节点、公会、成员和凭证 ID，再用 `failures` 对照任务和原尝试。不要重新注册。
2. **A 核对解密密钥。** 运行 `python3 -m yonder verify-key "$YONDER_HOME/a.pub" --fingerprint "$FP" --private`，用独立留存的指纹确认 `private_checked` 为 `true`。不要用 `keygen` 补缺失的私钥。按[解密步骤](#a-解密并核对)在本地检查明文。
3. **B 取回收据。** 从备份恢复 `$FILE`，沿用原 `ATTEMPT`、请求键和独立留存的 `SHA`。核对一致后重做上面的 `abandon`，不要重做 `seal`。同样的明文重新加密会得到不同密文；若服务端已有收据，换密文沿用原键会报 `idempotency_conflict`。遇到冲突应停止发送，核对原请求，不要换键绕过。

自动演练：运行 `python3 -m tests tests.test_crypto.PrivateBodies.test_member_recovery_and_sealed_retry`。用临时目录模拟双方换机，检查原笔记、重开与撤单后的原收据和最终余额。
