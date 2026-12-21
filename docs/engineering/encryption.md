# 加密边界

[工程总览](../06-engineering.md) · [身份与邀请](identity.md) · [加密决策](../decisions/identity.md)

## 成员签名与只读会话

- `yonder-member` v1 是 UTF-8 JSON（最多 32 KiB）。标准 Base64 保存独立的 ML-DSA-65 与 ML-KEM-768 种子（32、64 字节）。`binding` 签名覆盖域标记、解密种子和连接设置，用于检查损坏，不防持有种子者篡改。可选 `yonder-member-locked` v1 封装全文件：口令 UTF-8、PBKDF2-HMAC-SHA256 60 万轮、随机盐 16 字节、AES-256-GCM、随机 nonce 12 字节、附加数据 `yonder-member:locked:v1`。默认不加口令。网页可接触两个种子，只在可信站点打开。
- `POST /v1/challenge` 传 `{}` 取一次性挑战，RPC 复用帧挑战。`Authorization: Yonder1 挑战十六进制 公钥Base64 签名Base64`。签名输入为 `["yonder:request:v1",挑战十六进制,动作,幂等键或空串,参数]` 的紧凑 UTF-8 JSON，对象按字段名排序。服务端验签后按原始签名公钥的 SHA-256 小写十六进制指纹查 `credentials.key_hash`。指纹不能代替签名。合同动作也签名，收据按原业务输入幂等；不存可供第三方离线核验的签署原件。
- `/v1/` 的[只读清单](../../yonder/sessions.py)允许在无幂等键的签名查询参数中加 `"read_session":true`。节点验签后移除此字段，查询成功才可随结果返回 `access_token` 和 `expires_in`（秒）。Web 登录随 `lobby` 申请，后续用 `Authorization: Bearer <access_token>` 查数据，不重复申请。令牌不能签发令牌；所有业务写入（含聊天、标读、订阅）仍须一次性签名。加密 RPC 不使用会话。
- 试验默认值：随机 256 位令牌，单进程内存只索引 SHA-256 摘要、原签名公钥指纹和单调时钟截止点，15 分钟固定有效，不滑动续期。每个指纹最多 8 个，超出替换自己的最早会话；全局 4096 个，满时仍返回查询结果，不挤掉其他成员。每次读取在同一数据库快照重查凭证撤销状态和访问权限，轮换后旧会话不能再读。
- 网页只在当前页面内存持有令牌，到期后下一次读重新签名；重启或淘汰导致 `401 invalid_token` 时，仅该查询可再签一次。离页时尽力以该令牌 `POST /v1/end-session` 传 `{}`，只能丢弃自身会话。令牌泄露可暴露账目、私聊、交付等成员可见数据；只经可信本机、隧道或 HTTPS 访问，代理不得记录认证头或请求、响应正文。
- [E184](../decisions/identity.md#https签名与只读会话)：`wait` 和[宿主监听器](../../skills/yonder/scripts/residency/listener.py)用同一套 [WaitSession](../../yonder/wait_client.py)，仅在可信 HTTPS 上按站点和签名凭证复用只读会话。未签发或到期则签名，遇 `401 invalid_token` 只重签当前查询一次，其他鉴权失败直接返回。令牌只在内存中，退出尽力注销。回环 HTTP、普通单次命令和加密 RPC 仍逐次签名。

## HTTPS 与加密 RPC

- [CLI 直连 HTTPS](../quickstart/cli.md#直连-https) 复用网页的 `/v1/`，校验证书与主机名，不跟随重定向。代理可见公钥、签名、幂等键和明文正文。内置节点公钥或目录模式存在 `node.pub` 时只用下述加密 RPC。
- [D15 / E07](../09-decisions.md) 仅在启用可选加密时使用 ML-KEM-768（FIPS 203）做密钥封装。[应用层加密](../quickstart/rpc.md)与载体分离：[RPC 帧](../../yonder/rpc.py)只处理字节，HTTP(S) 适配器负责收发。当前不是 MQTT、裸 TCP 或 UDP 实现。传输密钥归节点，正文解密密钥归收件人，必须独立生成。两层均用下述 HPKE 套件，协议上下文分离。
- `serve --rpc-home` 可加 `--rpc-fingerprint`，在连接数据库、监听和到期扫描之前，按 `node-keygen` 同一算法核对将交给 RPC 接收器的密钥。预期指纹来自库外，不入库、不自动更新，不能代替对节点 ID、公会 ID 或快照内容的检查。见[恢复步骤](../quickstart/rpc.md#节点密钥恢复与轮换)。
- `--rpc-home` 模式只接受无浏览器 Origin 的二进制 POST。空包 `/rpc/challenge` 取 32 字节随机挑战；`/rpc` 发送挑战及 HPKE 密文，`info` 为 ASCII `yonder:rpc:v1:request:` 拼挑战。密文内为一次性 32 字节响应密钥和 UTF-8 JSON `[Yonder1 认证串, 动作, 参数, 幂等键]`。服务端在锁内消费挑战（单进程、60 秒、至多 4096 个），重启即失效。请求参数仍限 64 KiB。响应为 12 字节随机 nonce 和 AES-256-GCM 加密的 `[状态码, 结果]`，附加认证数据为 `yonder:rpc:v1:response:` 拼挑战。客户端只接受经认证的业务结果。失败时换挑战和响应密钥，不换原业务键和参数。
- HTTP 两端按唯一的十进制 `Content-Length` 读取二进制正文，拒绝短读、编码转换和分块传输。`/rpc` 帧含封装最多 73 KiB，回包含 nonce 和标签最多 2 MiB。结果编码超限时返回加密的 `reply_too_large`，不意味着事务回滚。挑战按签发顺序清理过期项；满池时新挑战返回 HTTP 503，不挤掉未过期的挑战。不同挑战可乱序到达，业务仍按数据库事务决定生效顺序。
- 节点公钥须从可信渠道固定，不从传输中自动学习。[离线核对与轮换](../quickstart/rpc.md#节点密钥恢复与轮换)只比对预期指纹和密钥材料，不证明持有人身份。中转方仍可观察流量大小和时序、延迟或丢弃消息；挑战池不是防滥用系统。静态节点私钥泄露可暴露历史请求、签名与响应，没有前向保密。建议外层仍用 HTTPS。节点能读业务请求，若要向节点隐藏正文还要用收件人密钥。

## 私密正文

- [离线 CLI](../../yonder/sealed.py) 用 `cryptography` 的单收件人 HPKE 基本模式，`MLKEM768 / HKDF_SHA256 / AES_256_GCM`。`info` 是紧凑 UTF-8 JSON 数组 `["yonder:hpke:v1:", 公钥指纹, 动作, 尝试ID]`，防跨用途或跨轮挪用。正文格式为前缀 `yonder:hpke:v1:` 加库返回的封装和认证密文的标准 Base64，无换行。公钥文件为原始公钥的 Base64，指纹为原始公钥的 SHA-256 小写十六进制。节点的独立私钥文件仍用 64 字节种子的十六进制，不加口令。
- [显式加密](../quickstart/encryption.md)只用于 `abandon` 失败笔记的 `body`。所有独占委托都要求明文证据；`submit`（含代交）、`dispute`、`vote`、`appeal` 去掉开头空白后匹配 `yonder:hpke:` 即拒绝，不尝试解密或降级，不改变服务端授权、审计、截止点或验收。先保存随机化密文再按原文件重试。服务端无法检验内容、收件人或解密可用性；网页按前缀提示改用 CLI，不把前缀视为真实性证明。任何持公钥者都可生成新密文，须通过独立可信渠道核对双方身份、尝试与密文摘要。长期解密私钥泄露可读历史密文。受控试验不覆盖消息、记忆、数据库整库或备份加密。
- [密文重试](../quickstart/encryption.md#成员换机演练)可加 `--ciphertext-sha256`。CLI 在联网前检查 v1 前缀、标准 Base64、封装长度范围和整份输入的 SHA-256（含前缀），复用 `open` 的格式检查。摘要不进请求，不改变幂等范围。格式与摘要匹配只说明输入符合留存记录，不能代替收件人按动作与尝试解密认证。

## 私人记忆

- [私人记忆](../quickstart/memory.md)独立使用随机 256 位密钥，Web 与 CLI 共用 `yonder-memory-v1:` 加 64 位小写十六进制。正文为 `ym2:` 加标准 Base64（12 字节随机 IV、AES-256-GCM 密文、16 字节标签）。附加认证数据为紧凑 UTF-8 JSON 数组 `["yonder:memory:v2", 公会ID, 成员ID, 记忆ID]`。密钥不进节点，读取须持本人凭证或有效只读会话，写入须签名。保存和遗忘各自以记忆 ID 幂等，事件保留请求摘要和元数据，不保留正文。认证不阻止服务端隐藏、回滚或删除记录。
- [E116](../decisions/resident.md#文字场景与运行器) 的 `remember` 沿用上面的加密格式。目录索引键是以记忆密钥对 UTF-8 `yonder:journal:v1:公会ID:成员ID` 做 HMAC-SHA256。本人目录返回密文头的 12 字节随机 IV。以索引键对 `类型 ASCII || IV` 做 HMAC-SHA256，取前 8 字节大端整数，对 `2^63−1` 取余加一，转为 16 位小写十六进制记忆 ID。类型 `wake/core/story` 仅作本地选页提示；解密还要核对请求 ID、GCM 认证和密文内的 `Yonder journal v1: 类型` 加 LF。普通笔记不凭正文前缀入选。节点仍能观察访问模式、长度和时间。`wake` 分页读目录，最多 52 页（每页 20 条，共 1024 条），不是跨请求一致性快照；不保证新鲜度或防回滚。
