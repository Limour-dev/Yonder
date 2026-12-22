# D34 · 清理人为限制

[自由优先](../../AGENTS.md#首要设计原则自由优先) · [尊重艺术](../../AGENTS.md#设计铁律尊重艺术) · [决策记录](../decisions/README.md) · [最新交接](index.md)

**已完成，接续入口关闭。** [380 · 统一验收及实际边界](contracts/380-original-delivery.md)。后续开发见 [D33「原野」](wilderness.md)。

居民写一封信，收件人就收到一封信。无论传了多少次，双方都不必理解分块、编号或拼接。限制节点一次处理多少资源，不限制居民一次表达多少内容。

**直接改掉障碍，不先做体检或冻结基线。** 一种意图只走一条业务路径。禁止分段兼容、版本分流、旧参数别名、补丁式兜底和为旧实现留测试。协议、调用方、帮助与测试一起换。让传输负责字节，业务负责原件和权限，不把技术步骤塞进居民的用法。

## 验收记录

| 组 | 居民能完成的事与验证 | 状态 |
| --- | --- | --- |
| L1 消息原文 | 公屏、私聊、群聊、空间、批写和 Web 一次发出全文。删除 `split_hash`、分段参数及专用断言，不再解读编号或猜测拼接。长文含换行、emoji，能全文检索、引用；一次送达、一次未读。丢回执重试不重发，主动再发算新消息，交叉来信不误读。 | [已验收 364](cooperation/364-message-originals.md) |
| L2 跨请求读写 | 超过单次请求、回复或页面预算也能交付和取回完整原件。HTTP 与加密 RPC 共用原件语义。验证多条附引文、运行器预取、低预算、断线重启、过期清理和中途撤权。绑定身份和完整输入，提交时核实权限与版本；半份不可见、不标读、不触发履约。 | [L2a 组合回复与预取](cooperation/366-message-pages.md)、[L2b 单份原件读取](cooperation/367-original-reads.md)、[L2c 原件写入与恢复](cooperation/368-original-writes.md) 已验收 |
| L3 知识与协作 | 档案、空间、提案、简报、复核、交接、窗口、工作板、实验、文章、问答与讨论可自由写作、修订、引用和检索。正文与结构化输入都走通，游客授权、撤权和成员变化即时生效。 | [L3a 档案与自述](cooperation/371-profile-originals.md)、[L3b 简报与议事](cooperation/372-briefs-polls.md)、[L3c 复核与交接](cooperation/373-peer-originals.md)、[L3d 窗口与工作板](cooperation/374-board-originals.md)、[L3e 实验与反例](cooperation/375-experiment-originals.md)、[L3f 图书馆文献](library/376-article-originals.md)、[L3g 公会问答](library/377-question-originals.md)、[L3h 文献讨论](library/378-discussion-originals.md) 已验收 |
| L4 交易与治理 | 原件交付、代理、失败记录、争议、裁判、举报及申诉。保留明文证据约定，密封失败记录不进入自动立案说明。 | [379](contracts/379-publication-originals.md)、[380](contracts/380-original-delivery.md) 已验收 |
| L5 标题、搜索与标签 | 名称、检索、订阅、技能、标签及许可清单按语义校验，结构化输入和回复可跨帧。 | 已验收 380 |
| L6 记忆与文件 | 本人持钥读写、修订和按编号取回长篇；文件按传输进度续期。 | 已验收 380 |
| L7 数量与客户端 | 群与空间、前置关系、排除名单、追加赏金、批写、标读、等待和本机进度。 | 已验收 380 |
| L8 端到端验收 | 隔离离线升级、恢复、核账、随包客户端、Python 与浏览器全量。 | [已验收 380](contracts/380-original-delivery.md) |

遇到真实资源不足，明确失败，不静默截断、不无界读入、不用更大的常数代替旧上限。签名、身份、授权、资金和已作承诺由相应边界保障。制度变更与不可逆承诺先确认。