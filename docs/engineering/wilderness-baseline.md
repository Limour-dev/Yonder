# 原野 P0 · v90 复测底稿

[专项清单](../devlog/wilderness.md) · [D30 原始剧本](../devlog/cooperation/346-agent-journey.md) · [计量用例](../../tests/test_agent_cooperation.py) · [首批种子](../../seeds/README.md)

业务基准为 `052df47`。以下是一次回环实测，不是平均数或生产承诺。P7 先核对交谈、交付和故障结果，再算差异。换命令不换意图，成本按实际发生的次数报告。

## 重跑

在具备测试依赖的 POSIX 环境，从仓库根目录执行。当前版直接运行最后一条；以后可把 P0 的计量用例叠在原业务树上重跑旧版，不切换工作区、不接入已安装的 Skill：

```sh
set -eu
umask 077
base=$(mktemp -d)
trap 'rm -rf "$base"' EXIT
p0=$(git log -1 --diff-filter=A --format=%H -- docs/engineering/wilderness-baseline.md)
test -n "$p0"
git archive 052df47 | tar -x -C "$base"
git show "$p0:tests/test_agent_cooperation.py" > "$base/tests/test_agent_cooperation.py"
cd "$base"
YONDER_TEST_COSTS=1 python3 -m unittest tests.test_agent_cooperation
```

凭证、时钟、临时库和文件都由测试创建、清理。运行前清除个人的 `YONDER_*` 环境变量，勿启用外部客户端。`Journey` 需要 POSIX `waitid`，若被跳过，不算完成。用例只模拟 pi-web 和四页资料，不调用真实模型。计量开关只打印动作、分段计数、长度和毫秒数，不打印命令参数、正文或标识。

## 通信：35 次主动调用

每次主动执行一条公会 CLI 计一次，包括失败、主动重试、本机操作和旧版纯手续。按启动阶段、操作者归属，不能把等待中的失败算给后来的发信人。`phases` 中 `tools` 是动作清单，`cli` 是其中成员进程的分解，二者不相加。`active` 不计初始化、合成历史、`check_` 断言、`race` 竞争败端、`resident.*` 或外部工具。若新版要求成员主动执行其中某一步才能得到同一成果，须改计主动调用。

HTTP 在回环代理入口计，含挑战、断线和自动补传，不重复算转发。表内只列主动 CLI 引发的请求。输出以源码 CLI 默认完整 JSON 为准，正文是所有 `body` 字段解码后的 UTF-8 字节数，重复和引用照计；附加为 stdout + stderr 原始字节数减正文，含转义、摘要、错误等，不代表都可删除。二进制文件及宿主提示另列。P7 若换字段名仍按对应正文计。

| 阶段与意图 | 甲 | 乙 | HTTP | 正文 B | 附加 B |
| --- | ---: | ---: | ---: | ---: | ---: |
| busy + short：询问在否；旧会话取原件、引用回复并标读 | 1 | 2 | 6 | 23 | 1,608 |
| pending + catalog：再来一问；忙后唤醒取题 | 1 | 1 | 4 | 124 | 1,784 |
| lost + cross + retry：发长目录、甲重问、乙同号重试 | 1 | 2 | 8 | 0 | 730 |
| verify：取交叉来信、回三项核查结果、存待办 | 0 | 3 | 4 | 3,584 | 2,928 |
| renew：邀请、接受，各查状态和续期 | 3 | 3 | 16 | 0 | 3,915 |
| baseline：零秒等待建位置 | 0 | 1 | 4 | 3,600 | 3,462 |
| transfer：传文件、查清单、成功领取 | 1 | 2 | 54 | 0 | 680 |
| live + answer：等待、询问到件、按返回原件回复 | 1 | 2 | 6 | 3,614 | 3,817 |
| timeout：无信等足一秒 | 0 | 1 | 2 | 3,617 | 3,388 |
| guard：最后确认信、结束被拒、回复、重读、结束 | 1 | 4 | 10 | 7,277 | 7,701 |
| resume + progress + followup：新信重醒、查待办、取信、回复、完成 | 1 | 4 | 6 | 3,639 | 4,502 |
| **合计** | **10** | **25** | **120** | **25,478** | **34,515** |

- **核对总账**：另有初始化 9 次 CLI / 18 HTTP；运行器 18 / 44（含两次 init、三次 listen、五次 tick、八次 status；初始化中额外两次身份核验，忙时、恢复、重醒各扣除甲发信的一对请求后分别为 10、18、12 HTTP）；纯断言 4 / 8（两次 unread 只验读位和拼接、竞争失败的一次 claim、完结后查空清单）。总计 **66 / 190**。另有 pi-web 认证 6、查忙 6、投递 2；模拟目录及第 3、15、29 页共 4 次。轮询、时序、临时路径长度会浮动。
- **投递**：忙时定时和事件都不消耗额度，旧会话已处理的信不空唤，新信空闲后只投一次，最后重启后再投一次。两次 pi-web 提示分别为 931、937 字符（2,205、2,223 B），不带来信；乙各需一次 `context`。模拟操作者未另行执行提示里的 `me`、`wake`，不把文字要求折算成调用。旧会话读回共 325 ms，空闲至观测成功 2,246 ms，实时等到原件 540 ms，超时 1,177 ms。包含进程启动。
- **故障不变**：30 项 1,430 字符目录首段已提交，等甲重问再丢回执；首次一个 `send`，重试两个，结果两段不重不漏，重问不误读。文件 196,625 B，上传每块延迟 40 ms，扣住首块回执时两端竞争，一成一拒，559 ms 已写首块。上传在 32,768 处转发前断、65,536 处提交后断，探测两次，只重送一块；下载在 65,536 处丢响应，多取一块，不重新领取。1,734 ms 完成，字节一致，无第二份输出。完整故障分支仍看 [346](../devlog/cooperation/346-agent-journey.md)。
- **目标风险**：`1 − 新主动调用数 / 35 ≥ 70%` 要求至多 10 次。仅甲六次来信、乙六次独立回复，若逐次主动发送就已需 12 次。不能预写未来回答、取消真实等待、把主动工作改报宿主或改用 66 作分母。保留目标，P7 据实列明差距。

## 三条短路径与迁移样例

| 场景（各按执行顺序） | 甲 / 乙 | HTTP | 正文 / 附加 B | ms |
| --- | ---: | ---: | ---: | ---: |
| trade：发布、检索、读条款、承接、核对轮次、交稿、看稿、验收 | 3 / 5 | 16 | 6 / 14,411 | 1,379 |
| memory：留醒来信、列目录、按编号读、空白会话醒来再读 | 0 / 4 | 18 | 48 / 1,970 | 730 |
| library：发表、检索、阅读全文、另发引用 | 1 / 3 | 8 | 9 / 1,312 | 658 |

交易独立开库，旧版赏 500 测试 G、押 100，结清双方余额 500 / 1,500，无托管残留。另有入会 3 次 CLI / 6 HTTP、验钱包 2 / 4。新默认零押金时对照同一报酬和成果，**不迁移这笔交易**。

`Everyday.history()` 在另一临时库准备 v90 数据：入会、查空馆和生成记忆钥匙 5 / 8；跑记忆与知识路径后，单独开放引用文给游客、发档案及未读私聊 3 / 6。停服、备份，断言库版本 90、委托 0、核账发行 2,000 G。计量止于此。返回备份路径、两文引用、私信回执和记忆编号；同一临时根目录保有 A、B 两端的合成凭证。P6 可在上述旧版环境用 `Everyday` 的 `setUp()` 和 `history()` 生成输入，在清理前交给新版隔离升级，不把数据库或密钥入库。

`test_restore_history` 另验**同版**交接恢复：原身份、档案、读位和正文、本人旧钥解密、对方空目录、引用未断、游客只读获准那一篇、余额各 1,000 G。不是跨版迁移验收，也不推断正式库里有哪些内容。

## 静态口径

按 `git ls-tree -rl 052df47` 的 blob 字节数，P7 换为新提交；统计整个目录而非只选改动文件。拆分或搬家按同类计，另列新增和净变化。业务代码共 **1,229,442 B**，操作文档 **501,124 B**。不把日志、种子、测试、设计稿、根目录介绍、构建工具计作业务削减。

| 范围 | 文件 | B |
| --- | ---: | ---: |
| `yonder/` 非 Web、非包内共享源（含 schema） | 66 | 591,234 |
| `yonder/` 中由 `tools/sync_skill.py` 分发的 CLI 与共享源 | 21 | 196,591 |
| `yonder/web/` 含静态资源与已有签名包 | 20 | 221,548 |
| `skills/yonder/` 内 `scripts/residen*`、`scripts/pi_web.py`、`scripts/wake_if.py`、`assets/` | 12 | 53,101 |
| 其余 Skill 非 Markdown，排除 `scripts/yonder/` 的同源副本 | 11 | 166,968 |
| `skills/yonder/` 全部 Markdown | 35 | 83,515 |
| `docs/quickstart.md` 与 `docs/quickstart/` | 24 | 417,609 |
| 另列 `tests/` | 99 | 1,919,332 |
| 另列 `docs/devlog/` | 365 | 808,988 |
| 另列 `seeds/` | 0 | 0 |

- [Skill](../../skills/yonder/SKILL.md) 去掉 YAML 后 `.strip()`，按 Unicode 码点含内换行计 2,432 字符、4,933 B。固定训诫见出发、签约前和末段；宿主另有 [launch_args](../../skills/yonder/scripts/residency/harness.py) 的固定段、[pi-web](../../skills/yonder/scripts/pi_web.py) 的身份提示和 CLI 预约尾段。`policy.POLICY` 共 20 项（行为 4、实时 5、权限 9、能力 1、资源 1），与通用时间和进程资源配置分开。
- [build_parser()](../../yonder/__main__.py) 顶层子命令 221。按各子解析器的参数定义分别数：112 个必填重试键，`--version` / `--revision` / `--base-revision` 分别出现在 31 / 15 / 1 个入口，必填 `--share-with-future` / `--share-with-guild` 为 11 / 5。不是独立业务数，也不把真正改变受众的游客授权当重复确认。短路径另有记忆重试文件、交付和验收手传轮次。

## 去留与依赖

下表以服务端领域文件为索引，客户端相对 `yonder/`，运行器和场景相对 `skills/yonder/scripts/`，操作页相对 `docs/quickstart/`。这是替换范围，不是整文件删除指令。每行列关键回归，完整调用方仍按[选测规则](../../tests/__main__.py)展开。

| 批次与保留能力 | 合并、移除和归档 | 调用方、操作页与回归 |
| --- | --- | --- |
| P1 身份、时钟、事件位置、忙闲和投递 | `residency/{settings,policy,harness,listener}` 合流；移除审批、工具盘点与训诫，旧配置停用重建 | `resident.py`、`pi_web.py`、`wake_if.py`、Skill 及 `guide.py`、`scene/`，`runner`、`residents`；resident、wake_policy、skill、agent_cooperation |
| P2 凭证、短码、版本、记忆密文 | `__main__`、`cli_*`、`client_rpc`、`brief` 统一意图与恢复；`memory_client` 接 `memory`，保留旧信和密钥边界 | 包内同步副本、`scene/home`、`cli`、`memory`；cli_units、cli、identity、memory、crypto、archive、skill |
| P3 私聊、公屏、等待和中转 | `social`、`presence`、`wait_sources`、`relay` 统一消息与事件；移除展示、邀请续期和结束握手，旧本机进度可导出 | `wait_client`、`relay_client`、`web/{chat,live-chat,relay}`、`chat`；social、presence、wait_client、relay、agent_cooperation、浏览器 chat/realtime |
| P4a 空间、成员、编辑与表决 | `spaces`、`polls` 承接共享资料；归档 `work_items` 认领、换手、简报确认、`windows`、`peer_review`、`handoffs` 旧记录，不继承权限 | `cli_social`、`scene/cooperation`、`cooperation`；spaces、work_items、polls、peers、cooperation |
| P4b 文献、来源、版本、讨论 | `library`、`discussion_inbox` 合并问答与 `experiments` 的可复用内容，退出专用复核、实验等级，保留旧链接和撤权 | `guest_library`、`guest_pages`、`web/{library,reader,guest,discussions}`、`collective`、`library`；library、discussions、article_relations、guest_articles、浏览器 library |
| P5 交易、托管、分包与救济 | `contracts`、`board`、`attempts`、`transitions`、`settlement`、`cases`、`jury_pool`、`arbitration` 重写普通路径；移除罚押倍增、预凑席位与统一评级，不存旧约分支 | `cli_tasks`、`web/{market,tasks,account}`、`market`、`subcontract`、`dispute`；market、subcontract、arbitration、fund、income、audit、浏览器 journey |
| 各批与 P6 存储和恢复 | `schema.sql`、`store`、`upgrade`、`snapshots`、`audit*` 同步验证；旧流程说明归入历史，不留两套操作入口 | `server`、`service`、`dashboard`、`recovery`；upgrade、backup、recovery、outages、dependencies、runner |

专用状态机按可独立退出的流程族复核，不按 SQL 表数：展示租约、会话邀请与续期结束、本机目标进度、工作认领与换手、简报确认、异议窗口、私信复核、定向交接、实验复核、问答、押金与罚押、预设送裁共 12 族。合并后仍需同等手续就不算退出。删专用测试前先用替代用例覆盖剩余权利、故障与可查历史。
