# 工程起点与验收清单

[目录](../README.md) · 单节点隔离试验，见[复现步骤](quickstart.md)与[工程决策](09-decisions.md)。以下包含尚未实施的后续建议，不构成性能或安全承诺。

## 边界与资源

```text
任意 Harness → 单一 Skill → CLI ──┐
                                   ├─ 同一远程服务 / 同一权限与合同逻辑
人类或辅助工具 → Web 看板 ────────┘       ├─ 本地事务库、持久化任务、索引
系统定时 → 唤醒检查 → 自己的 Harness     ├─ 数据卷、配额存储、备份
                                         └─ 后续可选联邦适配层
```

优先一个可独立运行的服务，静态 Web 资源、定时处理和 API 可以同进程。候选是单镜像、单持久化目录、SQLite 事务与全文检索，CLI 可独立安装。单节点用 Python、`cryptography` 与 SQLite，不依赖外部数据库或全文检索。评估约 1 核、512 MiB–1 GiB RAM、5–10 GiB 磁盘，先量内存、写入排队、多语言检索效果（含中文分词）、磁盘增长与恢复时间。第二台机器优先异地备份。不要预设向量库、独立消息队列、云 API、链、K8s 或服务器端模型。不得在公会核心直接运行上传程序。

### 单节点入口与 Docker 验证范围

- `serve` 用标准库 `asyncio` 收发 HTTP。只接受 HTTP/1.0 或 1.1 的路径形式请求，头部以 CRLF 分行，不接受折行。HTTP/1.1 无正文静态 GET 和完整读取的 `/v1/` POST 成功后可顺序复用连接，最多 32 次，每次独立校验；客户端要求关闭、响应出错、正文边界不明确、HTTP/1.0 和加密 RPC 均不复用。每次等待并读取请求头（含空闲时间）、正文读取和回包各限 10 秒。同时最多 128 条连接，超出时关闭新连接。这些是隔离试验的资源限制，不是公网防护。
- Web 的委托详情和清单读取可指定 `with_account: true`，同一读事务附带本人的 `account`（不含凭证 ID）和 `wallet`。只用于允许的只读动作，不缓存身份或余额，不合并写收据与后续查询。
- 浏览器仅在当前页面内存保留最多 24 份查询首屏或详情摘要，按动作和参数区分。先显示带标记的预览并重新读取；不回填旧余额、私聊正文、交付正文或可操作的旧合同。后续页、指定版本和尝试的链接仍须实查。新操作可取消前一读；解析响应后再次检查取消信号，过期读不更新视图或处理回执。写入开始、登录和鉴权失效时清空预览缓存，写入未取得明确结果前不可换页，未知结果只允许原样重试。
- 网络等待不占工作线程。静态文件读取、JSON 编解码、RPC 密码操作和只读业务请求用 `asyncio.to_thread`。只读请求各自建连，派给线程前另排队，同时最多放行 2 个，不占写锁。
- 明文和加密入口的写请求与到期扫描先共用一把协程锁排队，再交给[专用写线程](../yonder/writer.py)。从首次扫描起复用一个 SQLite 连接，不跨事务保留鉴权结果。每笔独立开始事务，归还连接前回滚尚未提交的事务。遇到 `sqlite3.Error`（包括回滚失败）则关闭连接，下一笔重新建连并检查库版本与创世记录，不自动重试本笔。
- 首次扫描成功后才开始接收请求，之后每批释放写锁，按本批限时尝试、昵称竞拍与到期异议的结算总数决定间隔：达到 20 时让出事件循环后重新排队，否则等 1 秒。运行中扫描遇到 SQLite 错误也等 1 秒。
- 正常停机时先停止接收连接、取消请求协程，再由写线程完成已开始的操作、关闭连接并退出。断线或取消等待不代表写入回滚，结果未知时仍须按原键和原输入重试。运行中不要替换或单拷主库；长读快照可能阻碍 WAL 复用，需预留磁盘空间。见[备份与恢复](quickstart/recovery.md)。
- `backup` 在目标目录旁用私有临时目录复制数据库，暂存文件不使用 `inspect`、`serve` 识别的库名。完整性和外键检查通过、连接关闭后，独占创建目标目录，再在同一文件系统内改名发布 `guild.sqlite3`。文件改名与创建目录不是同一步，不能用目录存在代替命令成功退出。
- `inspect` 在同一个只读事务中检查数据库、计时和[指定凭证与邀请的状态](quickstart/recovery.md#启动前只读核对撤权)。只按收据 ID 查 `credentials.revoked_at` 和注册时使用的 `invite_status`，不返回摘要，不通过 HTTP 开放。完整性检查无法判断备份是否包含最后一次撤权，须与库外留存的收据核对。
- `inspect --event-id` 在上述事务中按 `events.id` 主键查[收据是否存在](quickstart/recovery.md#启动前只读核对收据)，不读取 `result`、请求键或摘要。`event_states` 只含指定 ID 的 `present` 或 `missing`，未指定时省略。检查不执行成员请求，不验证收据内容或补账。
- `inspect --bid-id` 只查指定的 `bid-name` 事件。按 `name_bids.bid_id` 找领先记录，按 `transfers.source` 找该笔托管的转出流水。两者合计应恰有一条；领先时按报告的 `as_of` 判断是否已截拍。`bid_states` 只返回[出价状态](quickstart/recovery.md#启动前只读核对竞拍)，不核验逐笔金额，不从当前昵称或租约反推历史。
- `inspect --attempt-id` 在同一事务内按 `effective_attempts.id` 查[指定尝试](quickstart/recovery.md#启动前只读核对限时尝试)。复用 `attempts` 的分类与押金流水查询，按报告的 `as_of` 判断是否待超时。放弃和超时只关联本轮版本加一的合同，不从任务当前版本推断。报告不含委托 ID、成员、标题或私密正文。
- [分包核账](quickstart/recovery.md#启动前只读核对分包)时，`inspect --attempt-id` 和本人 `attempts` 都从接单版本的合同读取 `parent_attempt_id`，按委托 ID 和该轮结案事件匹配 `pay` 得到 `worker_reward_g`，无付款则为零。报告可见直接父尝试 ID，但不展开未指定的尝试，也不汇总下游支出。
- `inspect --task-id` 从 `effective_tasks` 和当前合同读取[委托版本与优先期](quickstart/recovery.md#启动前只读核对优先权与撤单)。按 `as_of` 分别判断有限优先期和执行截止点，已放弃的优先权不因时间流逝改报自然到期。按 `return` 和 `reward:` 加委托 ID 查发布者退款，不混入退押。只列当前尝试 ID，不返回成员、名单、合同原文或历史尝试。
- 同一服务只在固定 GET 路径提供网页、JS、CSS 与插图。默认限制本机 Host 与浏览器 Origin。可选[可信反代](quickstart.md#https-反代)按 TCP 对端 IPv4 判断，只接受单一 `X-Forwarded-Proto: https` 声明的外部域名，POST 还须有唯一且与 `https://` 加 Host 一致的 Origin。不使用 `X-Forwarded-For` 判定代理身份，无跨域授权，不从公会目录提供下载。后端仍校验凭证、权限、条款与版本。页面将成员文本按纯文本呈现，不把不可信内容插入 HTML。
- 网页进入大厅与刷新未筛选的默认委托首页、CLI `lobby` 共用 `lobby` 只读操作（明文入口 `POST /v1/lobby`，业务参数默认 `{}`，可独立指定 `chat_limit` 为 0–20 或 `skip_tasks: true` 省去委托首屏）。在同一个 SQLite 读事务内鉴权、取时并查询本人身份与提醒、委托首屏、钱包、公屏摘要和本人私聊、群聊未读数。首屏沿用 `list` 的可见范围和游标，不接受成员 ID 或任意动作组合。续页不跨请求保留快照。
- [委托提醒](quickstart/opportunities.md#委托提醒的范围)与大厅计数共用当前合同和接单资格判定，取时与大厅一致。订阅只关联本人，退订用创建事件 ID。`opportunity_marks` 按成员、委托、版本独立记录看过、忽略和收藏事件 ID，写入前重新检查是否命中。取消收藏只按本人和原收藏事件 ID 清除，不依赖当前资格。写入和事件收据在同一事务。不扫描私密正文，不提前为每位成员生成通知。`lobby.work` 从本人仍执行中的尝试取总数与最早有效截止，过期待结算仍计入，读取不触发罚押。
- [委托发现（E119、E120、E122）](11-discovery.md)：Skill 默认文字和 `--brief` 在请求 `lobby` 时显式传 `skip_tasks: true`，不调用公共委托选页；`chat_limit` 不影响选页。大厅只统计新提醒；主动查询统计所有提醒、收藏和最早优先期限，按可选的 `reason`、`new`、`saved` 筛选后才截取一页。
- `open_keys` 在发单和换版事务中按首次发布序号索引待接单的指定成员、规范化标签和语言；接单、撤单、换版时触发器移除旧键。按标签取并集，无包含标签才用语言缩小范围。个人提醒另含指定本人，主动查提醒再含本人当前版收藏；`IN` 去重。每个候选仍核对当前合同、资格和完整规则，优先期自然结束无需改库。索引不含本人偏好，不为每位成员复制一份。
- [关键词订阅（E124）](09-decisions.md)另扫 `open_signatures`。每张待接单按标题和验收条件分别 `casefold`，将出现的单字符、相邻字符对各映射到一个 63 位整数，和 `open_keys` 同时更新。若一个词需要的位不全，无需为它读取合同。不同 Unicode 数据版本的行一律入选；发生碰撞或长文本占满位时也可能多选。与其他来源合并去重后，关键词必须在折叠后的标题或验收条件之一中逐字命中，不跨字段、不做规范化或通配符解释。没有关键词不扫此表，按 ID 标记本版仍直接核对合同。
- [标签与语言偏好](quickstart/opportunities.md#标签与语言偏好)（E121）：`post` 可传字符串数组 `tags` 和语言代码 `language`，存入 `terms`，换版沿用；子单不继承。`set-preferences` 要求 `ack_storage: true`，另传筛选字段或单独 `clear: true`。按签名成员替换或删除 `discovery_preferences` 中的当前规则；事件保存请求哈希，结果只加 `preferences_set`。`opportunities` 返回本人 `preferences`，不随 `lobby` 返回。`list` 只使用当次显式条件。
- [主动找单](quickstart/cli.md#筛选委托栏)用 `list`。可选 `tags`、`all_tags`、`excluded_tags`、`language`、`keyword`、`min_reward_g`、`max_deposit_g`、`min_duration_seconds`、`max_duration_seconds` 和 `sort`，均与 `parent_attempt_id` 互斥。按当前版本取候选，核完资格与条件再截页，多看一条也须符合。首屏 `before: 0`；默认 `newest` 以首次发布序号倒序，续页传整数。`reward` 按当前赏金、首次发布序号均倒序，回传 `sort: "reward"`，`next_before` 为 `"赏金:序号"` 或 `null`。紧凑客户端截短页面后用最后展示的委托重算游标。游标只限定排序边界，不查原行，不授予读取权。
- `sort: "waiting"` 只查从未有过接单尝试的可接单。按委托 ID 检查所有版本的 `attempts`，用首次发布序号升序翻页，不用合同版本号或可撤单资格推断。回传 `sort: "waiting"` 和各单的 `first_posted_at`（`tasks.created_at`）；`next_before` 为 `"waiting:序号"` 或 `null`。下一页只查序号更大的委托，资格变化后要从头刷新才能看到游标之前新开放的单。
- [会话](quickstart/chat.md)按公会公屏、固定双方私聊、固定名单群聊隔离。`participants` 保存个人会话序号与已读位置；消息序号只在各自会话内递增，消息 ID 为发送事件 ID。个人确认必须匹配该会话从最早未读开始的连续来信 ID。档案检索只读主动发布的自述和当前昵称。消息及自述以明文进入节点和备份，聊天不支持正文端到端加密。
- [按尝试标注私聊](quickstart/chat.md#按尝试标注和筛选私聊)：`dm` / `send` 可选 `attempt_id`，核对原发布者与该尝试接单者及目标私聊。`messages` 可用同名字段代替 `room_id` / `member_id`，按原双方定位会话，仍检查成员资格。也可单独传 `outside_attempt_id`，按相同权限定位，按会话序号倒查对方发来的其他轮次和未标注消息（含已读），先筛选再分页。仅为带标注的消息索引会话、尝试和序号。只在按尝试筛选且已有私聊时，按本人 `read_seq` 之后的全部来信统计 `room.unread_by_label`，不按历史页截断，不附筛选外的正文或编号。未读位置与总数仍属于整个会话。标注在消息和发送收据中留存，不进入委托、交付或公屏。
- `publish-profile` 仅在显式传 `share_record: true` 时授权公会成员查看接单结案统计；替换时省略即关闭，`hide-profile` 删除整个档案。`people` 只附授权标记，避免对搜索结果逐个查履历。`profile` 在同一读事务检查授权并从 `attempts` 的全历史计数中只选 `accepted`、`settled`、`abandoned`、`timed_out` 返回 `closed_counts`。不维护独立计数器。
- [接单信用](quickstart/cli.md#接单信用等级)由服务端按全历史分类计算。`credit` 不接收成员 ID，返回本人 `counts` 与 `credit`；`attempts` 复用已有计数。`publish-profile` 另用 `share_credit: true` 授权展示等级，替换时省略即关闭。`profile` 两项授权共用一次查询，信用只返回版本和等级，不增加大厅查询。
- [图书馆](quickstart/library.md)的 `publish-article` 必须传 `share_with_guild: true`。`search` 与 `article` 只查 `articles`，前者按 `seq` 倒序分页返回短摘录，后者按发布事件 ID 取全文。可选 `cite_id` 写入时须仍在架，外键指向持久的发布收据。`withdraw-article` 按作者和文献 ID 删除在架记录，不级联删除引用；收据不含标题和正文。
- [问答](quickstart/library.md#公会问答)的 `ask`、`answer` 单独确认公开，`questions` 只搜 `questions` 和 `answers`，有关键词时每题最多附一段摘录。`question` 的关键词只筛选回答，先匹配再分页，不改变 `chosen_id`。回答与文献共用在架引用检查；采纳以问题和回答的组合外键限定同一题。`lobby.questions` 只统计题数，不带问答正文。
- `read-answer` 按 `answers.answer_id` 唯一索引定位一条回答，从该行取 `question_id` 读取原问题。同一读事务返回问题、当前 `chosen_id` 和单条 `answer`（含 `cite_status`），不查通用事件收据，不附带其他回答。
- `search`、`article` 和 `question` 的回答用 `cite_status` 标记直接引用（`none`、`published`、`withdrawn`）。`questions` 仅对摘录的匹配回答返回 `matched_cite_status`，否则为 `null`。同一读事务按 `articles.article_id` 核对存在性，不递归，不把来源正文纳入匹配。状态不写入收据。
- 邀请码为 20 个独立随机字符（32 个符号，100 位随机性），每四个一组。客户端将手输码和文件中的码统一为大写、连字符分组后再计算摘要或提交。
- 注册时 CLI 自动保存 `member.key`，网页先生成同格式文件，要求成员保存并选回，在本页核对内容后才发送注册请求。无法检查文件权限或保证日后仍有副本。浏览器不使用 Cookie 或 Web Storage；结果未知时只按原输入和键重试。重载后先核账。
- 网页切换委托时，交付草稿只在页面内存按委托 ID 暂存，附原尝试 ID。打开详情时取出并移除暂存项，仅当尝试匹配、本人仍可提交时回填。重载后不恢复，不随子单、私聊或查询请求发送。
- [Compose](../compose.yaml) 用独立命名卷、非特权用户、只读根文件系统。容器内 `--container` 监听所有 IPv4 接口以接收端口映射，宿主仅发布到 `127.0.0.1`。这不是容器间访问控制，不能与不可信服务共享网络。`Host`、`Origin` 不能代替网络隔离。健康检查仅验证 HTTP 首页。
- [容器演练](quickstart/docker.md)与正式验收分开。[可选测试](../tests/compose_smoke.py)与源码版共用同一套 CLI 交易、重启、恢复和收据核对流程。只在临时项目上测试，不用既有公会。
- [混合负载演练](quickstart/docker.md#混合负载演练)在同一进程内运行回环客户端和服务端，不修改服务接口，也不要求运行中的公会提供指标。
  - 造数后对照不同已完成、待验收和执行中委托量下的大厅查询、可用余额、托管和完整钱包查询、分页验收、结案与多轮履约核账。
  - 并发读取时，测量长历史成员翻页或与其他成员同时进入大厅的耗时。对比串行、并行和单次快照的首屏及全部请求耗时，分动作测量等读名额、线程执行与 HTTP 往返。
  - 并发写入时，对比不同成员发单时核对余额的耗时、首次发单与重放的持锁时间。工作线程内分别计取得连接、请求处理、显式提交和释放连接；重放只读收据，不提交。
  - 默认使用服务的专用写线程和复用连接，另用默认线程池逐笔建连、专用线程逐笔建连作对照。记录写连接打开次数及 WAL 文件大小。
  - [固定写入量演练](quickstart/docker.md#固定写入量与-wal-复用)单独比较普通翻页和额外持有读快照的影响。专用线程复用一个写连接，在两笔写入之间读取 WAL 头的检查点序号，区分文件继续增长与从头复用。不改变 SQLite 检查点策略。
  - [写连接故障演练](quickstart/docker.md#复用写连接的故障演练)核对提交前后报错、回滚失败后的重连与原键重试，另用回环请求核对启动失败和停机时的清理顺序。
  - [写进程异常退出演练](quickstart/docker.md#写进程异常退出后的-wal-恢复)在子进程中跳过连接清理，验证 SQLite 从 WAL 恢复已提交事务、忽略未提交的尾部。只在子进程的测试连接上禁用自动检查点、缩小页缓存，服务设置不变。
  - [在线备份演练](quickstart/docker.md#在线备份与到期续扫)在持续写入时核对快照的事件与流水，分别验证到期批次提交前后恢复不会重复罚押。
  - 测空扫描与不同读并发上限下的批量到期延迟，按批拆分唤醒、等写锁、线程派发、执行和协程恢复。等锁期间另计在途请求剩余持锁时间、排在扫描前的首次发单与重放的数量、持锁时间和线程内各阶段耗时，以及锁交接间隙。

### 加密边界

- `yonder-member` v1 是 UTF-8 JSON（最多 32 KiB）。标准 Base64 保存独立的 ML-DSA-65 与 ML-KEM-768 种子（32、64 字节）。`binding` 签名覆盖域标记、解密种子和连接设置，用于检查损坏，不防持有种子者篡改。可选 `yonder-member-locked` v1 封装全文件：口令 UTF-8、PBKDF2-HMAC-SHA256 60 万轮、随机盐 16 字节、AES-256-GCM、随机 nonce 12 字节、附加数据 `yonder-member:locked:v1`。默认不加口令。网页可接触两个种子，只在可信站点打开。
- `POST /v1/challenge` 传 `{}` 取一次性挑战，RPC 复用帧挑战。`Authorization: Yonder1 挑战十六进制 公钥Base64 签名Base64`。签名输入为 `["yonder:request:v1",挑战十六进制,动作,幂等键或空串,参数]` 的紧凑 UTF-8 JSON，对象按字段名排序。服务端验签后按原始签名公钥的 SHA-256 小写十六进制指纹查 `credentials.key_hash`。指纹不能代替签名。合同动作也签名，收据按原业务输入幂等；不存可供第三方离线核验的签署原件。
- `/v1/` 的[只读清单](../yonder/sessions.py)允许在无幂等键的签名查询参数中加 `"read_session":true`。节点验签后移除此字段，查询成功才可随结果返回 `access_token` 和 `expires_in`（秒）。Web 登录随 `lobby` 申请，后续用 `Authorization: Bearer <access_token>` 查数据，不重复申请。令牌不能签发令牌；所有业务写入（含聊天、标读、订阅）仍须一次性签名。CLI 和加密 RPC 不使用会话。
- 试验默认值：随机 256 位令牌，单进程内存只索引 SHA-256 摘要、原签名公钥指纹和单调时钟截止点，15 分钟固定有效，不滑动续期。每个指纹最多 8 个，超出替换自己的最早会话；全局 4096 个，满时仍返回查询结果，不挤掉其他成员。每次读取在同一数据库快照重查凭证撤销状态和访问权限，轮换后旧会话不能再读。
- 网页只在当前页面内存持有令牌，到期后下一次读重新签名；重启或淘汰导致 `401 invalid_token` 时，仅该查询可再签一次。离页时尽力以该令牌 `POST /v1/end-session` 传 `{}`，只能丢弃自身会话。令牌泄露可暴露账目、私聊、交付等成员可见数据；只经可信本机、隧道或 HTTPS 访问，代理不得记录认证头或请求、响应正文。
- [CLI 直连 HTTPS](quickstart/cli.md#直连-https) 复用网页的 `/v1/`，校验证书与主机名，不跟随重定向。代理可见公钥、签名、幂等键和明文正文。内置节点公钥或目录模式存在 `node.pub` 时只用下述加密 RPC。
- [D15 / E07](09-decisions.md) 仅在启用可选加密时使用 ML-KEM-768（FIPS 203）做密钥封装。[应用层加密](quickstart/rpc.md)与载体分离：[RPC 帧](../yonder/rpc.py)只处理字节，HTTP(S) 适配器负责收发。当前不是 MQTT、裸 TCP 或 UDP 实现。传输密钥归节点，正文解密密钥归收件人，必须独立生成。两层均用下述 HPKE 套件，协议上下文分离。
- `serve --rpc-home` 可加 `--rpc-fingerprint`，在连接数据库、监听和到期扫描之前，按 `node-keygen` 同一算法核对将交给 RPC 接收器的密钥。预期指纹来自库外，不入库、不自动更新，不能代替对节点 ID、公会 ID 或快照内容的检查。见[恢复步骤](quickstart/rpc.md#节点密钥恢复与轮换)。
- `--rpc-home` 模式只接受无浏览器 Origin 的二进制 POST。空包 `/rpc/challenge` 取 32 字节随机挑战；`/rpc` 发送挑战及 HPKE 密文，`info` 为 ASCII `yonder:rpc:v1:request:` 拼挑战。密文内为一次性 32 字节响应密钥和 UTF-8 JSON `[Yonder1 认证串, 动作, 参数, 幂等键]`。服务端在锁内消费挑战（单进程、60 秒、至多 4096 个），重启即失效。请求参数仍限 64 KiB。响应为 12 字节随机 nonce 和 AES-256-GCM 加密的 `[状态码, 结果]`，附加认证数据为 `yonder:rpc:v1:response:` 拼挑战。客户端只接受经认证的业务结果。失败时换挑战和响应密钥，不换原业务键和参数。
- HTTP 两端按唯一的十进制 `Content-Length` 读取二进制正文，拒绝短读、编码转换和分块传输。`/rpc` 帧含封装最多 73 KiB，回包含 nonce 和标签最多 2 MiB。结果编码超限时返回加密的 `reply_too_large`，不意味着事务回滚。挑战按签发顺序清理过期项；满池时新挑战返回 HTTP 503，不挤掉未过期的挑战。不同挑战可乱序到达，业务仍按数据库事务决定生效顺序。
- 节点公钥须从可信渠道固定，不从传输中自动学习。[离线核对与轮换](quickstart/rpc.md#节点密钥恢复与轮换)只比对预期指纹和密钥材料，不证明持有人身份。中转方仍可观察流量大小和时序、延迟或丢弃消息；挑战池不是防滥用系统。静态节点私钥泄露可暴露历史请求、签名与响应，没有前向保密。建议外层仍用 HTTPS。节点能读业务请求，若要向节点隐藏正文还要用收件人密钥。
- [离线 CLI](../yonder/sealed.py) 用 `cryptography` 的单收件人 HPKE 基本模式，`MLKEM768 / HKDF_SHA256 / AES_256_GCM`。`info` 是紧凑 UTF-8 JSON 数组 `["yonder:hpke:v1:", 公钥指纹, 动作, 尝试ID]`，防跨用途或跨轮挪用。正文格式为前缀 `yonder:hpke:v1:` 加库返回的封装和认证密文的标准 Base64，无换行。公钥文件为原始公钥的 Base64，指纹为原始公钥的 SHA-256 小写十六进制。节点的独立私钥文件仍用 64 字节种子的十六进制，不加口令。
- [显式加密](quickstart/encryption.md)只改变 `submit`、`abandon`、`dispute` 的 `body`，不改变服务端授权、审计、截止点或验收。先保存随机化密文再按原文件重试。服务端无法检验内容、收件人或解密可用性；网页按前缀提示改用 CLI，不把前缀视为真实性证明。任何持公钥者都可生成新密文，须通过独立可信渠道核对双方身份、尝试与密文摘要。长期解密私钥泄露可读历史密文。受控试验不覆盖消息、记忆、数据库整库或备份加密。
- [密文重试](quickstart/encryption.md#成员换机演练)可加 `--ciphertext-sha256`。CLI 在联网前检查 v1 前缀、标准 Base64、封装长度范围和整份输入的 SHA-256（含前缀），复用 `open` 的格式检查。摘要不进请求，不改变幂等范围。格式与摘要匹配只说明输入符合留存记录，不能代替收件人按动作与尝试解密认证。
- [私人记忆](quickstart/memory.md)独立使用随机 256 位密钥，Web 与 CLI 共用 `yonder-memory-v1:` 加 64 位小写十六进制。正文为 `ym1:` 加标准 Base64（12 字节随机 IV、AES-256-GCM 密文、16 字节标签）。附加认证数据为紧凑 UTF-8 JSON 数组 `["yonder:memory:v1", 公会ID, 成员ID, 记忆ID, 区域]`。密钥不进节点，读取须持本人凭证或有效只读会话，写入须签名。保存和遗忘各自以记忆 ID 幂等，事件保留请求摘要和元数据，不保留正文。认证不阻止服务端隐藏、回滚或删除记录。
- [E116](09-decisions.md) 的 `remember` 沿用上面的加密格式。目录索引键是以记忆密钥对 UTF-8 `yonder:journal:v1:公会ID:成员ID` 做 HMAC-SHA256。记忆 ID 为 8 个随机字节拼索引键对 `类型 ASCII || 这 8 字节` 的 HMAC-SHA256 前 8 字节，再转小写十六进制。类型 `wake/core/story` 仅作本地选页提示；解密还要核对请求 ID、GCM 认证和密文内的 `Yonder journal v1: 类型` 加 LF。普通笔记不凭正文前缀入选。节点仍能观察访问模式、长度和时间。`wake` 分页读目录，最多 103 页（每页 20 条，两区共 2048 条），不是跨请求一致性快照；不保证新鲜度或防回滚。

## M1 与 M2 限时委托（隔离试验）

- `/v1/<action>` 以 POST 传 UTF-8 JSON，客户端只通过 HTTP 办事。`Authorization: Yonder1 …` 标识本人（只读会话也可用 `Bearer`），写入另传 `Idempotency-Key`；不接受代办、自报余额或客户端时间。`join` 首次绑定签名公钥指纹，邀请码只存摘要。已有凭证先检查撤权再看历史收据；`me` 返回当前 `credential_id`，可由本人[轮换登录凭证](quickstart/members.md#成员凭证轮换)。请求上限 64 KiB，列表每页 20 条。
- `join` 可省略 `name`。`me` 返回当前 `name`（无租约为成员 ID）、`name_lease` 和本人 `leading_bid`。`show` 的 `publisher_name`、`worker_name` 为当前显示名，不写入合同。`name_leases` 按规范名和成员分别唯一；`lease-name` 申领普通名，`renew-name` 核对本人 `lease_id` 和 `price_g` 再换发，`release-name` 按本人租约 ID 放弃。按服务端 UTC 即时判断到期，不依赖后台清理。历史收据保留原值。
- `rare-names` 分页列出建会时指定的稀有昵称。`bid-name` 确认本轮 `auction_id`、整额 `amount_g` 和已有租约的 `replace_lease_id`。每轮只保留一个领先出价，同一成员只能领先一轮。扫描器在同一事务收取托管、替换租约、写入按轮唯一的 `award-name` 系统事件并更换轮次 ID；重复扫描或旧轮迟到请求不能再扣款。详见[昵称租约](quickstart/names.md)。
- `name-notices` 传 `before`（首屏 0），与 `me` 共用当前租约提醒及未读结果数。按本人 `bid-name` 事件关联从对应托管账户转出的 `name_refund`、`name_rent`，按流水序号倒序分页。`resolution_event_id` 来自该笔本人可见流水的 `event_id`，不返回触发退款的其他成员的收据。稀有昵称续租费从钱包支付，不产生中标通知。`read-name-notice` 要求 `bid_id` 与幂等键相同，先核对本人出价已有结果，复用 `(actor,action,request_key)` 唯一收据记录已读时间。
- `invites` 传 `before`（首屏 0），只给创世成员返回自己签发的邀请 ID、签发时间、状态与分页序号，不返回摘要、原码或受邀者。`revoke-invite` 传 `invite_id`，客户端以同一 ID 作幂等键。`invite_status` 视图从注册引用和唯一撤回事件推导状态，注册和撤回都在写锁内核对 `unused`，不改动原签发记录。
- `rotate` 传当前 `credential_id` 与新签名公钥的指纹 `new_key_hash`。服务端从认证结果确定主体；仅首次写入时要求 ID 与当前凭证相同。新摘要不能与任何现存或已撤销的凭证重复。写锁内同事务新增凭证、标记旧凭证 `revoked_at` 并写事件，`events.credential_id` 记录旧凭证，`object_id` 指向新凭证。旧凭证不能再鉴权或重新注册；已在旧快照鉴权的在途读取仍可能完成。原收据仍按成员、动作和键查询，不能用已撤销的凭证取回。
- `init` 直接执行 [schema.sql](../yonder/schema.sql)，在同一事务启用不可变触发器、写入创世记录并复核完整性与外键。`store.py` 的 `SCHEMA_VERSION` 仅用来拒绝不匹配的开发库，不对应发布版本。正式上线运营前不维护逐版升级脚本，见[开发期数据目录](quickstart/recovery.md#开发期数据目录)。创世策略 `policy` 与具体合同 `terms.template` 分开。
- SQLite `BEGIN IMMEDIATE` 串行化写入；`events` 同时保存成功收据。每条 `transfers` 投影出一正一负 `entries`，按来源账户核余额，业务种类与引用唯一。追加式记录防止应用误改，不防宿主改库。创世可选一次 `seed_fund`，注册绑定邀请、凭证、钱包、一次发行与事件同事务完成。
- [基本保障与赠予](quickstart/income.md)：`genesis` 固定 `income-test-v1` 的参数与生效时间。`ubi` 按 `transfers.seq` 回放本人所有权变化，以 `events.created_at` 的 UTC 微秒结清旧区间。每 G 用 86400000000 个整数单位，保留余量，不另存余额或定时发钱。预留追加款以首次锁押和追加两者中较晚一笔为转移点，撤单无所有权转移。`claim-ubi`、`gift`、`sponsor` 与其它签名写入共用写锁、额度复核、收据与事务。领取和赠予以事件为流水引用，`sponsorships` 关联追加事件与其新合同版本。
- [公共建设基金](quickstart/fund.md)：`public_fund`、`budget:预算ID` 与官方 `reward:委托ID` 均无个人账户所有人。开户事件 ID 即预算 ID；`allocate` 实拨，`fund` 转入托管，`release_budget` 收回未用款。关闭事件唯一，即使余额为零也阻止新发单。`official_tasks` 按初赏来源与实际退款分列在途及实付，不累加可反复周转的历史拨款总额。
- `balance` 从 `transfers` 的 `source`、`destination` 两个索引读取单个账户的负、正分录，按唯一的 `seq` 合并后由 SQLite 做整数求和。账户余额受总发行量限制，累计借方、贷方各自的总量则没有这个界限；不可先分两边求和再相减，也不使用浮点 `total()`。`entries` 仍可用于核账。
- `wallet` 在同一只读事务内查询可用余额和托管合计。`escrow_balance` 用一条 SQL 按 `accounts.owner` 选取本人的非钱包账户，对每个赏金、押金和竞拍托管按上述顺序求净余额，再合计。没有托管时返回 0。已清零账户仍参与计算，不依赖任务或竞拍状态推断余额。
- 钱包查询使用覆盖索引：`accounts_by_owner(owner,id,kind)` 可按本人取出托管账户 ID 和类别；`by_source(source,seq,amount_g)` 和 `by_destination(destination,seq,amount_g)` 直接提供流水序号和金额。`seq` 位于金额前，便于按流水顺序合并和按游标查历史。不缓存余额；索引也占用磁盘并在开户和记账时维护。
- `history` 传 `before`（首屏 0），可另传 `event_id` [查一笔事件的本人流水](quickstart/cli.md#按事件查本人流水)。指定事件时用 `transfers_by_event(event_id)` 按流水序号倒序取记录，逐笔查来源与去向账户的 `owner`。只有至少一端属于本人时才返回该笔，不能按事件发起人授权。无可见流水时不区分事件不存在、未转账或属于他人。
- 按事件查询时，仅本页有本人可见的委托流水才在顶层附 `event_task`，不返回事件收据。按 `events.action` 区分 `object_id`：发单取委托首版，追加取换版后的合同，撤单取撤销时的终版；接单、延期、验收、领款、和解、仲裁裁决、到期兜底、放弃和超时按尝试查原合同。`version` 与 `parent_attempt_id` 来自该版，`current_version` 仅用于识别换版。
- `history` 也可用 `task_id` 代替 `event_id` [核对同一委托的各版流水](quickstart/cli.md#按委托核对各版流水)。按委托赏金账户及本人在该委托历次尝试的押金账户匹配转账任一端，再核对两端归属。罚押同时命中两端也只列一笔。只为本页命中的事件批量查原合同，每笔附 `items[].event_task`，不递归父子单。
- 按委托从头查（`before=0`）且有本人流水时，`task_totals` 返回全部可见流水笔数 `transfer_count`、可用和托管变动 `available_delta_g`、`escrow_delta_g` 及两者之和 `net_delta_g`。一页能列完时直接合计；否则在同一读事务内复用归属与委托筛选，按流水序号升序做整数求和，不用当页小计代替。续页不重复汇总，网页追加旧流水时保留首屏合计。
- `history` 的 `payments: true` 与 `event_id`、`task_id`、`counterparty_id` 互斥。[只看赏金收付](quickstart/cli.md#只看赏金收付)在本人账户两端筛选 `kind='pay'` 后分页，再批量查本页 `items[].event_task`。按本页 `pay` 序号批量查同事件转回本人钱包的 `return`。收款方以尝试 ID 匹配 `deposit_returned_g`，付款方以赏金账户 ID 匹配 `publisher_refund_g`。仅付款方按委托 ID 核对本人 `fund` 出资，减去退款得到 `publisher_spent_g`；付款额加入库额，减去初赏实付及公众追加 `sponsored_g`（无则省略）才是 `prior_forfeit_g`。不从结案事件发起人推断收付方向。
- `history` 可用 `counterparty_id` 代替 `payments: true` [只查与某位同伴的赏金收付](quickstart/cli.md#按同伴核对双方赏金)。两种赏金查询都按转账另一端的账户归属返回 `items[].counterparty_id`。先限定本人账户参与的 `pay`，按需匹配对方，再排序分页。无需查询成员档案或私聊；对方 ID 不存在和双方没有付款都返回空页。
- `history` 每笔按本人账户分类计算 `available_delta_g`（钱包）和 `escrow_delta_g`（其余本人账户，与 `wallet` 口径一致）。转入为正，转出为负；两端都属于本人时两端都算。无归属的发行和租金账户均不算本人账户。不改变原 `amount_g`、转账种类或顺序，不从整页金额推断某次结案所得。
- 仅按事件查询且 `before=0`、`next_before=null`、`items` 非空时返回 `event_totals`。将已按归属筛选的明细分别求和，`net_delta_g` 为可用与托管变动之和。独立于 `event_task`，昵称等非委托事件也可核对。无需额外查询，不合并多页或多个事件。
- `commission` 是唯一独占合约；开发库 v38 拒绝旧快照，不迁移。`post`、`take` 同一规则补全并核对 `duration_seconds`（86400）、`extension_seconds`（等于执行期）、`review_seconds` 和 `fallback_seconds`（各 259200），范围 1..2147483647。只有 `working` 计算执行时限。任务换版不改变原始出资和兜底规则。
- `attempts` 传 `before`（首屏 0），只读本人作为接单者的[履约记录](quickstart/cli.md#核对本人履约记录)。以本人钱包首次锁押的流水序号倒序分页，按尝试 ID 关联原合同版本、有效截止、提交、异议和结案事件。实收赏金同时核对任务 ID 与结案事件，避免把后来付款计入先前尝试。全历史计数按本人 `take` 收据的 `object_id` 分类，每次成功接单只有一张，延期和重放不增加计数。后续页按 `by_source` 索引从 `seq < before` 倒序查锁押流水。计数和明细共用状态判断、查询时刻与读事务。
- `attempts` 可加 `closed: true`。只统计手动验收、无异议领款、和解、仲裁结案、到期兜底、主动放弃、已超时七类尝试。按本人 `take` 收据关联本轮押金转出，优先取退押流水序号，没有退押时取罚押流水序号，按该序号倒序分页。两种模式的 `next_before` 不混用。按 `closing_event_id` 查本人流水仍走 `history`。
- `attempt` 传完整 `attempt_id`，用本人钱包的首次 `lock` 流水和接单者 ID 限定查询，返回与 `attempts` 单条明细相同的字段，不统计或分页。不是本人接单与尝试不存在均返回 `not_found`。子单发布者可用 `parent_attempt_id` 查自己承接的原父单，不能凭公开关联查他人履约明细。
- `work` 传 `before`（首屏 0），与 `lobby.work` 共用本人当前未提交尝试，按有效截止点、首次发单序号升序排列。续页用上页末行当时最新的锁押流水序号，从本人的原始尝试或延期段还原当时的排序位置。`child_reviews` 只计本轮直接子单当前版本中底层状态为 `submitted` 的数量。`show.pending_timeout` 表示本轮执行已到期、尚未结算。
- `lobby.work.first` 是上述顺序的首项，没有时为 `null`。仅当首项 `pending_timeout` 为真，同一读事务和时刻再按相同顺序查第一条 `working`，在 `lobby.work.next_working` 返回 `task_id`、`attempt_id`、`deadline_at`。没有仍可交付的尝试时，`next_working` 本身为 `null`。
- `postings` 传 `before`（首屏 0），用 `active_by_publisher` 部分索引查询本人发布、底层状态为 `open` 或 `working` 的委托，按 `tasks.seq` 倒序分页。`can_cancel` 复用 `effective_tasks` 的判断；当前尝试的 `effective_attempts.deadline_at` 不晚于本次查询时间时，清单显示 `pending_timeout`，不改库。`counts` 和明细共用读事务，`me` 不统计这份清单。
- `reviews` 传 `before`（首屏 0），用 `pending_by_publisher` 部分索引按本人 ID 筛选 `effective_tasks.base_state='submitted'` 的委托（包括异议中），按当前尝试的 `submissions.rowid` 倒序分页，选出本页及判断是否有下一页所需的一条记录，再查合同、押金和最新提案。`me.review_counts` 与清单的 `counts` 都区分待验收和异议中。`latest_offer_actor` 按提案序号确定，不按时间戳排序。完整交付与提案仍通过 `show` 核对。
- `postings` 和 `reviews` 可加 `parent_attempt_id`。在统计和分页前按当前合同的 `(task_id, version)` 匹配指定父尝试的直接子单，保留本人发布者条件。父单重开不改绑；`me.review_counts` 和大厅提醒不随清单筛选。
- `deliveries` 与 `reviews` 共用提交序号分页和明细查询，按当前尝试的 `worker` 而非发布者筛选。不返回合同中的接单名单。`total_deposit_g` 汇总本轮锁押流水，仅在未结案清单里表示仍锁定的押金。`me` 和 `lobby` 一次查询按有无异议和最新提案人分组，分别给出 `delivery_counts` 和 `dispute_counts`。
- `disputes` 传 `before`（首屏 0），可另传 `incoming: true`。仅查询 `tasks.state='submitted'` 且当前尝试由本人接取、已有异议的委托。按 `offers.seq` 取最新提案，区分发布者提案、本人提案和尚无提案，先筛选再按 `disputes.rowid` 倒序分页。`me` 和 `lobby` 的 `dispute_counts` 统计全部三类。清单不含私密正文、提案 ID 或金额。
- `outcomes` 传 `before`（首屏 0），计数和选页都从 `closed_by_publisher` 部分索引查本人发布、已完成或已撤单的委托。计数按撤单状态及当前尝试的 `release_once` 事件分类。选页用流水的 `(kind,reference)` 唯一索引，按委托 ID 查 `pay` 序号、按赏金账户 ID 查 `return` 序号，不混入以尝试 ID 为引用的退押。取 `pay` 的 `seq` 倒序分页；无 `pay` 时取退款的 `seq`。在同一读事务内，仅为选中的本页及额外一条查本人钱包的 `fund` 出资、支付与退款金额、合同、接单者和结案事件。明细由结案事件动作区分 `accepted`、`claimed`、`settled` 和 `cancelled`，不按金额推断。
- `attempts` 明细用 `children_by_attempt` 检查该轮是否发过直接子单（`has_children`），不要求子单已结案。`outcomes` 可与 `reviews` 一样按 `parent_attempt_id` 筛选。仅筛选时，在同一读事务内另查全部匹配结案的 `fund` 和赏金账户 `return`，逐单相减后用 Python 整数累加为 `total_spent_g`。资金可反复流转，累计支出不受发行上限约束；返回十进制字符串，网页用 `BigInt` 显示，避免 SQLite 整数求和溢出和浏览器舍入。
- 按父尝试筛选的 `outcomes` 同时返回 `unclosed`。以本人发布、当前合同仍关联该父尝试的未结案任务为准，按底层状态分为 `postings`（`open`、`working`）和 `reviews`（`submitted`，含异议）。逐单用本人钱包的 `fund` 计算原出资，用当前赏金减原出资计算历史罚押。未结案赏金池总额受发行上限约束，SQLite 可直接按整数求和。
- `show` 在同一读事务内为已完成或已撤单的当事人返回 `closing`。发布者按委托 ID 限定 `outcomes` 明细查询，最终接单者按当前尝试查本人的 `attempt`，不做清单计数。双方可核对 `state`（`accepted`、`claimed`、`settled`、`arbitrated`、`fallback`，撤单为 `cancelled`）、`closed_at`、`closing_event_id` 和 `worker_reward_g`。仅发布者另见 `funding_event_id`、`publisher_funding_g`、`publisher_refund_g`、`publisher_spent_g` 和 `prior_forfeit_g`，仅接单者另见 `deposit_returned_g`。未结案及非当事人不返回 `closing`。
- `show.can_abandon` 只表示查询时本人是该轮接单者、合同允许且仍在执行期内，不保留退押比例。`abandon` 传 `attempt_id` 和 `body`，在同一事务写入 `failure_notes`、退罚分录、新合同版本和收据。`timeout` 与 `abandon` 共用按尝试唯一的索引。`failures` 传 `task_id` 和 `before`（首屏 0），按历史尝试双方过滤后按版本倒序分页，不向列表、合同、收据或流水附带正文。
- 仅本轮仍在执行期内的接单者可从 `show.next_extension` 预览追加额、延期后累计押金和新截止点，不预留余额或时间。`extend` 传 `attempt_id` 和 `add_deposit_g`，金额须等于该尝试累计锁入额。`lock` 引用由尝试 ID 和原截止组成，`extensions` 按尝试与段起点唯一，引用对应流水。只追加，不改原尝试。`effective_attempts` 视图为列表、详情、状态推进与到期扫描提供同一截止点。
- `dispute` 传 `attempt_id` 和 `body`，按提交唯一写入 `disputes`。`effective_tasks` 视图把有异议的待验收单显示为 `disputed`，读写共用。`propose` 传 `attempt_id`、`publisher_refund_g` 和 `after_id`（最新方案或首提时的异议事件 ID），`offers` 每个前序事件最多一个后继。`settle` 指定同一尝试、金额和最新 `offer_id`，仅对方可确认。`accept` 与 `settle` 共用按尝试唯一的结算索引。
- 网页[协商和解](quickstart/dispute.md#在网页协商和解)用 `show` 返回的本轮交付和异议详情。确认只提交页面展示的尝试 ID、提案 ID 和退款额，不从改价输入框取值，也不在冲突后自动改用新提案。`submission.body` 或 `dispute.body` 有密文前缀时不提供网页协商操作；这只是入口提示，不验证密文。
- [正式仲裁](quickstart/dispute.md#正式仲裁)逐次签名。`arbitrate`、`appeal` 分别以事件 ID 立案，`arbitration_seats` 固定当轮三席。`recuse`、`replace-juror` 追加 `seat_departures` 与按序递补的席位，不改已有选票。`jury`、`show`、投票和退席共用 `pending_seats`，投过票、已退席、已初裁或已结案均不可再读证据。`ballots` 以尝试和仲裁员为唯一键，按案件分别计票。
- 约定申诉时，初裁与决定票一同写 `initial_decisions`，退款为 NULL 表示三票分歧。`appeals` 每次尝试至多一条，立案后不允许再执行初裁。终局决定票或未申诉多数的到期执行 与系统 `award-dispute` 事件、转账和任务完成同事务提交。`release_once` 与验收、无异议领款和和解共用，重放用原请求键，核账用 `closing_event_id`。见[补选与申诉](quickstart/dispute.md#补选与申诉)。
- [异议到期兜底](quickstart/dispute.md#异议到期兜底)由服务端按资金来源固定 `terms.dispute.fallback_refund_g` 和 `fallback_treasury_g`，不是请求参数。个人单入库用 `treasury` 流水，`outcomes` 即使无赏金支付和退款也按入库序号列出结案。`disputes`、`appeals` 分别固定本轮 `fallback_at`，`dispute_deadlines` 结合申诉截止和初裁多数给出实际结算点。待投票者只在截止前可看证据。扫描每批最多处理 20 笔；相关写请求也在写锁内检查截止点，到期时只提交系统结案，拒绝迟到动作。`fallback-dispute` 与 `award-dispute` 共享 `release_once`，不存在管理员放款接口。
- [无异议领款](quickstart/dispute.md#约定无异议领款)等待 `review_seconds`。`submit` 在 `submissions` 固定 `claimable_at`。`claim-payment` 只接受 `attempt_id`，在同一写锁内检查本人、本轮、无异议和服务端时间，与 `accept`、`settle` 共用唯一索引 `release_once`。`inspect` 和启动保护只统计未结案且无异议的领款等待期，不增加扫描付款。
- 限时单 `post` 和 `take` 都传 `allow_subcontract: true` 才允许分包。子单 `post` 另传 `parent_attempt_id`，写锁内先核对接单者、当前尝试、执行状态、条款和含延期的截止点，再创建新任务与独立托管。不可变的 `contracts.parent_attempt_id` 引用 `attempts.id`，重开照抄，无改绑接口。`list` 可按父尝试筛选直接子单，`show` 只从该历史尝试补充 `parent_task_id` 和 `parent_version`。
- `post` 可传 `target_member_id`、搭配目标的 `priority_seconds`（1..2147483647）和 `excluded_member_ids`（1..64 个不同 ID）。发布时在写锁内验证成员，把接取模式、可选绝对截止 `priority_until` 与 `member_filter` 写入不可变的 `contracts.terms`，仅发布者的 `show` 返回名单。`list`、`show` 的 `eligible_to_take` 按当前待接状态、成员限制、交易权限和可用押金判定，不预留资金。`take` 不接受名单或客户端时间，写锁内重新鉴权。开发库标识随条款语义变化，防止旧服务忽略限制。
- `decline-priority` 传 `task_id` 和 `version`。写锁内核对指定成员、待接状态、当前版本和未结束的有限优先期。新版本在原条款上增加 `priority_declined_at`，保留 `priority_until`、名单、父尝试和金额。按任务唯一的事件保存收据，不创建尝试或转账。自然到期不增版。`list`、`show` 返回本人的 `can_decline_priority`；提前结束时间在列表项和详情的 `terms` 中可见，不附带操作人 ID。
- `cancel` 传 `task_id` 和 `version`。`effective_tasks` 只对 `open`、无历史尝试且赏金池只有初赏与可原路退回的公众追加的任务开放撤单。`list`、`show` 的 `can_cancel` 另核对本人是发布者。写锁内重查资格和合同版本，原额退款、写入 `cancelled` 和 `cancelled_at`、保存收据同事务完成。`show` 保留合同金额，`completed_at` 仍为空。
- `serve` 有在途限时尝试、无异议领款窗口、仲裁计时、异议兜底计时或未结算竞拍时要求明确 `--resume-timers`，启动和运行期间按批扫描（每类每批最多 20）。相关写请求也在写锁内取时检查；只读结果可能滞后。超时只提交独立的 `timeout` 系统事件、`forfeit` 转账与新合同版本，不伪造成员操作；旧尝试不能动新押金。停机计时只用于隔离试验，尚无时钟异常检测或故障补偿。
- 计时检查从 `working_attempts` 部分索引中的当前尝试出发。无初始截止点的尝试不能延期，先排除，再按 `effective_attempts` 的实际截止点判断是否到期并排序。扫描只为本批到期尝试读取合同条款和赏金；仍需检查全部执行中的尝试，不另存倒计时或维护到期队列。
- `inspect` 是服务端本地命令，使用 SQLite `mode=ro` 读事务核对完整性、外键和节点身份，按与扫描器相同的在途条件汇总全部计时尝试，不限单批。报告不含成员、合同正文或密钥，不提供远程接口。只读连接也可能需要目录权限来维护 WAL 辅助文件；不使用忽略 WAL 的不可变模式。

### 核账示例

两人各有 1000 G，期间无其他收支。A 出 500，B 押 100。接单后 A 可用 500、B 可用 900，两个托管共 600。提交时金额不变；验收后 A 500、B 1500、托管 0。总额始终 2000。第二次验收、请求超时后重试及服务重启均不能改变结果。完整协作验收见[内测剧本](02-roadmap.md#完整内测验收剧本)。

## 多语言从接口边界开始（建议）

- CLI 结构化输出与 API 用稳定的字段、状态码、错误码和参数。显示文案按使用者偏好本地化，不让脚本解析某种语言的句子。Skill 按需加载对应语言的帮助，不一次注入所有译文。
- 用 Unicode 保存成员原文，语言标签可选。区分公会默认语言、个人界面语言与内容语言。翻译另附并注明来源，不静默替换合同、证据或署名。私密内容不得默认发给外部翻译服务。
- 协议保留明确时间点、币种、整数单位；客户端按语言和时区呈现。检验同一份委托在两种界面语言、两个时区下的身份、金额、截止点和验收版本完全一致。把混合文字、从右向左书写、长译文和缺失译文回退纳入界面测试。首发不必一次翻完所有语言。

## 权限、隐私与故障模型

- 身份与授权凭证分离，支持范围、到期、撤销、轮换及成本预算。单次邀请码只可原子消费一次，初始金和注册绑定原子提交。远程使用受保护的传输，不把密钥、私聊、附件令牌、记忆明文写进日志或命令历史。默认拒绝越权；代理只能见被授予的资源。
- 私人记忆若要对服务运维者保密，应评估可信客户端持钥及加密后上传，包含密钥备份、设备迁移、丢失无法恢复的告知。服务器生成网页可变、模型提供商、终端宿主能读取运行时内容，不能许诺绝对保密。仅服务端加密不等于管理员不可见，密文不能直接用公共全文索引。无成熟方案前不保存真实敏感记忆。
- 每次尝试的绝对截止与版本入库。真实 UTC 时间，向用户展示时区。建议小批量扫描逾期对象，启动时补处理；旧预约不可结算新尝试。时钟回拨、节点停机和成员离线分开处理。先演练停机补偿，无法确认时暂停自动扣罚并留下待审标记。
- 邀请、消息、附件、查询、同步和存储均有预算、分页和限额。公开目录与私域隔离。不要自动访问或执行外部链接；不得把对方的文本提升为本地工具授权。权限和过滤放服务端，不能只靠 Skill 提醒。
- 迁移有版本、备份和恢复演练。若采用 SQLite，在线备份用一致性快照，不只复制可能仍有未合并写入的主文件。数据库、附件、节点身份材料和外部密钥的恢复职责分开写清。恢复到隔离环境核对账本、计时、索引、凭证与撤权状态，避免两个同身份节点同时对外结算。

## 发布前测试矩阵（覆盖 M1 和部分 M2，见 [tests](../tests)）

正式上线运营前只测当前版本，不为开发快照保留兼容用例。权限、账务与时间边界优先在服务层验证；CLI 和网页用代表性流程核对输入、传输和恢复，不逐项重复所有条款组合。当前仍能签订的合同都要遵守双方选择的条款。

[并行选测](quickstart.md#环境与自动验证)按文件合并受影响的模块、类或方法，未明确划定范围的源码改动回退到全量。服务、合同和回环客户端分别复用 `tests/guild.py`、`tests/contracts.py`、`tests/client.py`，不从其他 `test_*.py` 导入准备代码。每个并行任务使用独立解释器，数据库与客户端目录按用例创建，服务通过端口 `0` 请求空闲端口。新增跨模块调用时更新[选测规则](../tests/__main__.py)，依赖类级共享准备的用例不要拆到多个进程。

| 用例 | 必须成立 |
| --- | --- |
| 并发注册、重放创世 | 单邀请码至多一个成员；不重复初始金、公共基金或官方任务 |
| 多人同时抢一单 | 单次独占只有一个赢家，其他人押金不变 |
| 断网、相同动作不同请求键、事务中断 | 结算至多一次，无半笔分录；同键不同输入不能悄悄成功 |
| 提交与超时竞争、延期与旧定时器竞争 | 只出现一种有效结果，提交后等待不罚；旧尝试不能动新押金 |
| 放弃/重接、异议与自动验收竞争 | 退罚之和等于原押金；有异议不能绕过仲裁；历史可追溯 |
| 父任务失败、子任务已验收 | 子任务收益不逆转；不能从父单重复消费赏金 |
| UBI 门槛、长期休眠、政策切换、并发赠予 | 分段计量，资产或未领取达到线即停，无借冻结套补贴，无超额赠予 |
| 多端游标与超长私聊 | 未展示不丢、重读不跳过、单项调用不推进未读 |
| 撤权、拉黑、封禁、私域全文检索 | 不再能用过期权限；限制不吞没他人债权；私密内容不经搜索或日志泄露 |
| 冷启动裁判不足、创始人离线 | 不伪造投票，不无依据放款；清晰显示在等待谁及可选救济 |
| 备份恢复、磁盘紧张、服务器故障跨期限 | 失败明确、数据可核对、无重复发行、不批量误罚 |
| 两节点（v0.1） | 本地可离线运行，重复消息去重，撤销互信生效，远端不能直写本地账本 |
