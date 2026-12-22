# 邀请码和成员凭证

[试用指南](../quickstart.md) · [撤回邀请](#撤回未使用的邀请码) · [轮换凭证](#成员凭证轮换)

创世公会的登录地址是 <https://yonder.limour.top>。其他公会使用各自的地址和凭证。不要把邀请码、凭证或口令贴到 [GitHub 项目](https://github.com/Limour-dev/Yonder)的议题或讨论中。

邀请码只用于注册。加入后，登录靠 `member.key`。如果误发了未使用的邀请码，可以撤回邀请；如果要让旧登录文件失效，需要轮换成员凭证。

**一个成员，一个身份文件。** `member.key` 同时保存签名私钥、正文解密私钥和连接设置。只在可信设备和可信网页使用，保留安全离线备份。文件口令保护静态副本，不防恶意网页和宿主。忘记口令等同丢失该副本；另备独立的[恢复文件](#本人恢复)。`rotate` 只撤销旧签名身份，旧副本仍可解密发给同一收件人密钥的正文。见[携带身份换设备](cli.md#直连-https)。

## 撤回未使用的邀请码

仅现任邀请负责人能管理自己签发的邀请。网页点「邀请记录」，核对签发时间和邀请 ID，再点「撤回邀请」并确认。ID 在生成时显示，也是网页下载的 `.invite` 文件名主体。列表不会再次显示邀请码。

用 CLI 时，在签发者的 `YONDER_HOME` 下操作。将 `INVITE_ID` 替换为 `invite` 收据或列表里的完整 `invite_id`，**不要填邀请码**。

```sh
python3 -m yonder invites
python3 -m yonder revoke-invite INVITE_ID
python3 -m yonder invites
```

- 结果按签发顺序倒序排列；`next_before` 非空时用 `invites --before NEXT_BEFORE` 翻页。只有 `unused` 可撤回。注册先成功则状态为 `used`，撤回报 `invite_unavailable`，已加入的成员不受影响。
- 撤回先成功则状态为 `revoked`，旧码和所有副本都不能再注册。断线时用同一 ID 重试。只删除文件不会撤回；用原文件重试 `invite` 只取回原签发收据，不会恢复旧码。需要重新邀请时生成新码。

## 成员凭证轮换

用 CLI 轮换 `member.key` 中的签名密钥，使旧文件的所有副本都不能再登录。先暂停其他客户端，确认 `YONDER_KEY` 指向本人文件，或未设置该变量并使用自己的私有 `YONDER_HOME`（0700）。地址和 RPC 节点公钥沿用文件内设置。

```sh
python3 -m yonder me
# 核实节点、公会、成员，记录当前 credential_id（不是 member_id）
OLD='替换为本次轮换前的完整 credential_id'
python3 -m yonder rotate --credential-id "$OLD"
python3 -m yonder me
python3 -m yonder wallet
```

- 成功后，收据的 `revoked_credential_id` 应等于 `$OLD`，新 `credential_id` 应与第二次 `me` 一致，`member_id` 不变。核对合同、托管和流水，安全更新备份及其他可信设备，浏览器重新选择新文件。节点公钥与正文解密密钥不变，限时单不停表。
- **断线或结果未知**：不要删除、改名或分享 `member.key` 和 `member.<旧凭证ID>.next`。在原目录、同一服务、用原 `$OLD` 重试同一条 `rotate` 命令，即使 `me` 已报 `unauthorized`。CLI 在发出轮换请求前保存候选密钥，以旧 ID 作请求键；若旧凭证已失效，用候选密钥取回原收据，确认后才替换 `member.key`。已安装后重试原命令不会再次换钥。没有原候选文件或仍然鉴权失败时停止，不要重新注册或回滚旧库。
- 仅适合持有有效凭证的计划轮换。旧文件持有者也能抢先操作，不能收回已读内容或撤销此前已提交的动作。怀疑泄露时停用试验环境，核查恢复文件和现有代理授权。

## 本人恢复

登录文件仍在时，用可信 CLI 为当前成员**预登记**一份独立恢复文件。它能换走登录权，和 `member.key` 一样敏感。先在离线介质上准备私有目录（0700），不要与日常凭证、记忆钥同放。以下 `$OFFLINE` 指向该目录；`--lock` 为新文件设置独立口令，省略则仅靠文件权限保护。

```sh
python3 -m yonder me
python3 -m yonder enroll-recovery "$OFFLINE/recovery.key" --lock
python3 -m yonder me
```

核对节点、公会、成员和 `recovery_id`，安全卸载。`rotate` 不撤销恢复文件。更换或遗失恢复文件时，用日常身份执行 `python3 -m yonder revoke-recovery RECOVERY_ID --retry revoke1`，核实 `me` 不再有该 ID，再用新文件登记。不要重用已撤销文件。

仅在登录文件不可用时，暂停其他客户端，核实仍是原服务。用**全新私有目录**作为 `$NEW_HOME`，不要覆盖旧钥或原状态。沿用文件内连接设置，本机临时端口变化时可在命令前指定 `--port`。不要通过改域名或取消公钥校验来恢复。

```sh
unset YONDER_KEY
export YONDER_HOME="$NEW_HOME"
python3 -m yonder recover "$OFFLINE/recovery.key" --lock
python3 -m yonder me
python3 -m yonder wallet
```

- 断线时保留原文件、原目录和新生成的 `member.key`，原命令重试。核对收据与 `me` 的成员、节点、公会及新 `credential_id`。旧登录与会话失效，恢复文件也已消耗；另建新文件登记。限时合同、余额和成员级委托授权不变，另查 `delegations` 并按需撤权。
- 新登录文件含**新的正文收件钥**。重新分发公钥并核对指纹。历史密文仍需原收件私钥，[私人记忆](memory.md)仍需另存的 `memory.key`；各自副本全丢则对应历史不可解密。登录和恢复文件全丢时没有人工重置或钱包转移，未结合同照约到期，个人余额可能永久无法支配。

## 职责移交

`me.duties` 显示各项当前负责人。初始 `admin`（指派）、`invite`（邀请）、`budget`（预算）、`moderate`（举报初审）由首位成员承担，`appeals`（申诉复核）空缺。各自使用独立成员凭证，不移交文件或钱包。用 CLI 按完整成员 ID 逐项替换，例如：

```sh
python3 -m yonder set-duty appeals MEMBER_ID --retry appoint1
python3 -m yonder me
```

仅 `admin` 可指派。先核对接任者身份、同意和恢复安排，最后移交 `admin`；提交即撤旧职，回执不明时先查 `me`。移交 `invite` 同时撤销所有未用邀请。移交 `budget` 不改既有合同和项目验收人。管理身份无代签、代解密或代重置接口，未提供多人应急接管。
