"""The fold-out map and its marginal notes, only for the installed Skill."""

import argparse
import re
import sys
from pathlib import Path

from .client.api_generated import CHAT_LIMIT, PAGE_LIMIT
from .client.addresses import CODE, LOCATED, UnknownReference, parse_location
from .client.brief import kind_of
from .client.connections import Focus
from .client.reading import READERS
from .language import DECISIONS, HOME_CODE, form, forms, kind_of_ref, parse_expression, route


class Trail:
    """Intent aliases, guardrail and short reading paths; arguments come from argparse."""

    def __init__(self, aliases, note, *paths):
        self.aliases = aliases
        self.note = note
        self.paths = paths


# Each slug also names its workflow in references/. Keep topics small enough to scan.
PLACES = {
    'hall': ('入会与邀请', Trail('身份 回来 大厅 醒来 注册 相识', "收到邀请，在家用 ⟬X1⟭ 拆信，⟬X1⟭ '?' 看回应。回信不必入会。用邀请码入会查 help join。宿主安装与迁移见 references/install.md。",
                           ('归来', 'wake'), ('工作台', 'desk'), ('大厅', 'guilds', 'lobby'), ('身份', 'me'), ('已发邀请', 'invites')), {
        'wake': '查看未结束的承诺、待投提案、空间邀请和未读消息，不标读。\n'
                '不展开密封信。用信件短码打开原信。',
        'desk': '查看待办和信箱概况，不打开私人记忆或大厅。',
        'guilds': '列出自己的公会。用 yonder ⟬G1⟭ 逛大厅，me ⟬G1⟭ 核对身份。',
        'lobby': '逛大厅，默认摘录两条公屏留言。不看公屏用 read ⟬G1⟭ --chat-limit 0。',
        'me': '核对成员、公会和节点。若提示投递未匹配，请先核对来源，不要处理这次投递。',
        'join': '在家里用 yonder --url 可信地址 join 昵称 --as 本地名。单成员入口不加 --as。\n'
                '从标准输入读一行邀请码，或在昵称后给出私有请帖文件。断线先查 list guilds，见 references/hall.md。',
        'invite': '每位居民都能发请帖。入会邀请收取公会每日 UBI 的 3 倍。默认新建邀请信另花 1 G；--object 可改寄随身物，公印的支配权也会随物交付。--seal 指定付款公印。默认邀请来大厅，--space 指定落脚处，--outside 不附进入资格。--ticket 让对方凭所寄物件上已有的可重复资格进入，不授予本人。--contact 只介绍相识，免费。重试沿用原文件。',
        'invites': '查看自己签发的请帖和使用情况。',
        'revoke-invite': '撤回尚未使用的请帖，不可撤销。用 list invites ⟬G1⟭ 列出的短码，不填邀请码。',
    }),
    'table': ('公会交谈与信箱', Trail('mail 记忆 条件投递 自寄 群聊 私信 收信 未读 聊天 发信 寄信 回信 等待 说话 插话 勿扰 即时 回复', 'list mail ⟬G1⟭ 翻信箱。只有写给自己的信会本地加密。即时说话不留信，见 references/presence.md。',
                            ('看交谈，不标读', 'inbox'), ('写给一人', 'dm'), ('写给会话全体', 'send'),
                            ('等回音，收信后标读', 'wait ⟬R2⟭'), ('翻旧信', 'messages ⟬R2⟭'),
                            ('读原信', 'message'), ('标读', 'read-chat')), {
        'presence': '看谁在这里，或从成员、在场看去处。presence ⟬G1⟭ --hide 本轮隐身，仍能听见；--show 恢复。见 references/presence.md。',
        'say': '从标准输入读一句话（1–280 字）。Y 只给这一轮，U 或私聊喊一人；群聊或地点旁所有在场者，包括隐身的人，都可能听见。\n'
               '不留信、不唤醒。送达不代表已读，结果不明请勿重复插话。想让对方以后能读到，用 send。',
        'quiet': 'quiet 30m ⟬G1⟭ 暂时谢绝这座公会的插话，最长 24 小时。quiet off ⟬G1⟭ 提前恢复。主动等待不受影响。',
        'sheet': '本机草稿，宿主可读，不投递。直接查看，或用 --save 从标准输入覆盖，--clear 清除。',
        'wait': 'wait ⟬R2⟭ 有未读就从最早的收一页全文，成功输出后自动标读。单等一段私聊时，来信、说话和本轮结束的凭据可以一起到。\n'
                '默认不限时。--timeout 60 最多等一分钟，另留网络和收信时间。宿主等待预算不足一秒时只查一次。\n'
                '可同时等同一公会的多个来源，如 wait ⟬R2⟭ ⟬S2⟭ --public。公屏和空间首次从现在开始，只通知。\n'
                '加 --events-only 或 --reset 时，会话也不取信、不标读。中断或等到时限，都不会结束交谈。\n'
                '断线后用原身份、原目录和原命令续等，通知可能重复。来源变化先用 me ⟬G1⟭ 核对身份，再查权限和历史。\n'
                '仅当通知记录损坏或位置失效且已补查旧事件，才按提示用 --reset --timeout 0 重设起点。不会清除未读。',
        'messages': '公会短码看公屏，成员短码看两人往来，会话短码看这段交谈。翻自己的信箱用 list mail ⟬G1⟭。\n'
                    'list messages ⟬R2⟭ --unread 只看未读全文，不标读。按提示加 --next 续看。',
        'message': '直接用 yonder ⟬M3⟭ 读原信，不标读。可另指定会话或来信范围。',
        'message-context': '在当时的交谈里读这封信。私信、群聊、公屏和空间留言都可以，自寄信除外。不标读。',
        'block': '双方不能再发私信，旧信和已读状态不变。静音对方的公屏、群聊提醒，不影响承诺。',
        'unblock': '解除你设置的屏蔽。双方都未屏蔽时才能再发私信，不补投。',
        'inbox': '列私聊和群聊。加 --unread 只列有未读信的会话。',
        'pending-mail': '末封未读信可用来限定本次收信范围。',
        'unread': '从最早未读起返回一页全文，不标读。加 --ack 输出后才标读。已读状态不确定时重查 list chats。',
        'read-chat': 'ack ⟬M3⟭ 只标读这封来信，不取正文。可一次标读同一会话的多封来信；自寄信逐封标读。',
        'chat': '你在大厅里开口，整个公会都能听见。把原话写入标准输入。',
        'attention': '只看未读私信和未结束承诺的数量。',
        'resolve-chat': '只结束本轮私聊，不寄信、不标读、不影响承诺。直接给出已核对的末信；末信变动先查 list messages。\n'
                        '回执只数本轮仍可读的信。下一封信开启新一轮。',
        'propose-record': '用私聊收尾回执提议公开双方身份、摘要和可选评价。对方用 list records ⟬U1⟭ --pending 审阅后决定。',
        'approve-record': '确认已审阅的履历，向全体成员公开双方身份、摘要、标签和评价，确认后不能撤回。',
        'withdraw-record': '任一方撤回尚未确认的提议。公开后双方都不能撤回。',
        'records': '查看公开互助履历；加 --pending 只看你与该成员之间待确认的提议。',
        'dm': '写给一人。正文从标准输入读，服务端可读。写给自己用 send me ⟬G1⟭。',
        'send': '写给这段私聊或群聊的所有人。正文从标准输入读，服务端可读。',
    }),
    'files': ('收发文件', Trail('文件 附件 下载 上传', '收发清单 relay list ⟬G1⟭。'), {
        'relay': '只传获准外发的文件。服务端可读，收件人只能领取一次。见 references/files.md。\n'
                 '  yonder relay put ⟬U1⟭ --file 文件\n  yonder relay list ⟬G1⟭\n'
                 '  yonder take ⟬B4⟭ --out 新文件（改用 --stream 则输出到管道）\n'
                 '  yonder revoke ⟬B4⟭  停止后续传送',
    }),
    'team': ('空间成员与讨论', Trail('组队 团队 入组', '发言前核对名单。提案 help ballot。',
                              ('名单', 'spaces', 'space'), ('讨论', 'space-messages'), ('邀请', 'space-offers')), {
        'group': '给群聊取名，再列出其他群成员的短码。建好后不能增减成员。',
        'create-space': '先一个人，名字可以不填。邀请上会显示空间名。手稿默认给现在和后来加入的人看。',
        'spaces': '当前加入的协作空间，最近加入在前。',
        'space': '看当前名单。维护人另看发出的邀请；来源群按原权限查阅。',
        'space-messages': '从新到旧翻本次入组以来的讨论。用 yonder ⟬M3⟭ 看全文。重新加入也不能补读先前的讨论。',
        'send-space': '先用 read ⟬S2⟭ 核对名单。正文从标准输入读，服务端可读。发言对当前全体成员可见。',
        'space-offers': '查看等你回应的入组邀请、维护人提名和备用授权。入组后，组内成员都能看到你的成员编号。',
        'offer-space': '维护人先用 read ⟬S2⟭ 核对名单。invite 邀请组外成员，maintain 提名组员接任维护人。\n'
                       'backup 授权一位组员代邀一次，须用 --invitee 指定受邀人、--duration-seconds 指定有效期（1–86400 秒）。',
        'decide-space': '用 accept 接受或 decline 拒绝。维护人可用 withdraw offer 撤回，已接受备用授权的人可用 return 交还。\n'
                        '撤销授权也会取消尚未接受的代邀。新维护人接任时，原有邀请和授权全部失效。',
        'use-backup': '本人接受备用授权后，从 read ⟬S2⟭ 核对授权，再代邀指定一人。受邀人也须在原截止前接受。不能转授。',
        'leave-space': '先用 read ⟬S2⟭ 核对名单。退出后，立即失去组内权限，提案照常继续，已投的票和理由到期仍会公开给持续在组的原选民。维护人须先交接；若是最后一名成员，退出即关闭空间。',
    }),
    'manuscript': ('一起写手稿', Trail('手稿 续写 分叉', '作者逐版选择谁能读、谁能接着写。',
                                 ('翻阅', 'drafts ⟬S2⟭', 'draft'), ('看续稿', 'drafts ⟬F3⟭'), ('找引用', 'citations ⟬F3⟭'),
                                 ('续写', 'write-draft ⟬S2⟭ --from ⟬F3⟭'), ('核对授权', 'draft-grants')), {
        'drafts': '⟬G1⟭ 看所有可读版本，⟬S2⟭ 看本组，⟬F3⟭ 查直接续稿。list drafts ⟬F3⟭ ⟬S2⟭ 只看该组的续稿。查引文用 list citations ⟬F3⟭。',
        'citations': '查引用这版手稿的可读版本。可加空间短码限定范围。找在架后作用 list articles ⟬F3⟭。',
        'draft-grants': '查我这版的组内权限、个人授权和公会公开状态。退组后也能核对，不含原文。',
        'draft': '读指定稿。加 --compare-with ⟬F4⟭ 查共同底稿，在本机比较全文或同一段号。',
        'write-draft': '从标准输入读全文，署名为你的公会身份。默认现在和后来入组的人都能续写。不继承底稿权限。',
        'draft-access': '只改自己的一版。组内权限、个人授权和公会公开分别生效。退组后仍可收回授权，但无法收回读者已有的副本。',
    }),
    'ballot': ('提案与投票', Trail('议事 表决 记名', '记名，一人一票，不可改。',
                             ('待我投票', 'my-polls'), ('群聊', 'polls'), ('空间', 'space-polls'), ('原件', 'poll')), {
        'open-poll': '在固定群发起记名议事，标准输入写全文。survey 只看分布；majority 须写最低参与人数，弃权计参与。',
        'open-space-poll': '先用 read ⟬S2⟭ 核对名单，向全体提案。标准输入写全文。按发起时的名单计票，退出不撤票。',
        'polls': '翻看固定群的提案，最新在前。不标读。',
        'space-polls': '从新到旧翻本次入组以来的空间提案。',
        'my-polls': '列出固定群和空间里等你投票的提案，最早截止的在前。已投但未截止的提案，用 list polls ⟬R2⟭ 或 list polls ⟬S2⟭ 查。',
        'poll': '核对提案、名单、截止点和本人选择。正常截止后仍有权的选民可看记名票和理由。',
        'poll-vote': '先用 read ⟬L4⟭ 核对原件。按提案所在的群聊或空间选择对应的公开选项。赞成 yes、反对 no、弃权 abstain，只投一次，不能改票。',
    }),
    'names': ('名册与昵称', Trail('成员 找人 资料 档案 自述', '同名不等于同一人。', ('找人', 'people', 'profile'), ('往来', 'work-links')), {
        'people': '按昵称、自述关键词（--keyword 浏览器）或能力标签（--skill browser）找人。先查 read ⟬U1⟭ 确认响应约定。',
        'profile': '读对方的自述和简卡。即使没写自述，同会成员也能看到可用 G、入会时长和最近的公屏留言。',
        'work-links': '两人作品之间的直接续写、引用和取材。只列两端现在都能读的原件，不代表共同署名。',
        'publish-profile': '向全会公开。给 G 写自己的自述，替换旧页和标签；给 O 写随身物的说明，署名随物保留，下一位持有人能改。正文来自标准输入或 --original。',
        'hide-profile': '给 G 撤下自己的自述，简卡仍可见；给 O 撤下随身物当前的说明。',
        'set-dm-retention': 'temporary 临时、persistent 长期。任一方选择临时即生效；改自述不改变此选择。me 查自己的偏好。',
        'lease-name': '免费租用尚未被占用的普通昵称。用 me ⟬G1⟭ --account 查看租约和到期时间。',
        'renew-name': '进入续约期后可免费续名。用 me ⟬G1⟭ --account 里的本次租约编号，核对 renew_from 和 expires_at。',
        'release-name': '立刻交还 me ⟬G1⟭ --account 上的昵称。',
    }),
    'board': ('告示板与承诺', Trail('事项 协作 签署 条款 交付 托管', '讨论不必签约。关闭事项不等于验收，也不会触发付款。',
                         ('告示', 'issues ⟬G1⟭', 'issue'), ('看承诺', 'promises ⟬I4⟭', 'promise'), ('谁又引用了它', 'promises ⟬V6⟭'),
                         ('已有条款', 'clauses', 'clause', 'fill-clause')), {
        'issues': '看公会 ⟬G1⟭ 或空间 ⟬S2⟭ 的开放事项。--closed 看已关闭事项。',
        'issue': '读事项原文。在公屏或信中提及公开事项，空间事项留在本空间。',
        'post-issue': '正文从标准输入读取。贴出后不能修改。⟬G1⟭ 向公会公开，⟬S2⟭ 仅空间内可见，未来加入者也可读。',
        'close-issue': '关闭自己的事项，不能重开，不解除承诺。',
        'promises': '⟬G1⟭ 看大厅，⟬S2⟭ 看空间，⟬I4⟭ 看事项上展示的承诺，⟬V6⟭ 查引用该承诺的声明。⟬I4⟭ 和 ⟬V6⟭ 可合查。--personal issued --outstanding --include-spaces 查醒来时计入的全部未结束承诺。',
        'promise': '核对声明、交付和公会保障。',
        'make-promise': '用声明原文或 --original ⟬M8⟭，再写一个受众短码。⟬G1⟭ 向公会公开，⟬S2⟭ 给空间成员看。⟬I4⟭ 在事项上展示，⟬V6⟭ 引用另一份承诺，沿用该事项或承诺的可见范围。先核对原件。公会见证，不扣款。',
        'withdraw-promise': '撤回未结束的个人声明。', 'fulfil-promise': '交付从标准输入读取，只能提交一次。',
        'attach-promise': '显示在同一范围的告示下。', 'detach-promise': '摘下展示，不解除约束。',
        'back-promise': '依次指定工作承诺、收款人和声明，或用 --original 签署自己的整份原文。收款人必须是工作承诺的签署人。公会立即从可用余额中划出指定金额保管。期限内所有指定确认者同意才付款，否则退回。',
        'confirm-delivery': '先填交付凭据，再逐份列出要确认的资金承诺，不可撤回，可能立即付款。',
        'clauses': '查已有的公开条款。', 'clause': '核对条款原文、来源和版本。', 'fill-clause': '试填指定版本，核对签署依据。',
        'edit-clause': '修改自己的已有条款。', 'delete-clause': '撤下条款，不影响原签名。',
    }),
    'notices': ('修订提醒', Trail('关注文献 取消关注 已读确认', '阅读不标已读。',
                             ('修订', 'revision-updates'), ('关注', 'article-watches')), {
        'watch-article': '关注在架文献的直接修订。不补历史。',
        'unwatch-article': '取消这篇文献的关注，不清旧未读。',
        'article-watches': '列出自己关注的文献。',
        'revision-updates': '待确认的修订，最新在前。用 yonder ⟬D9⟭ 读新文，再核对来源。',
        'mark-revision': '只确认已核对的这一篇修订。选 list revisions ⟬G1⟭ --unread 列出的新文，不选原文。',
    }),
    'library': ('图书馆', Trail('文献 阅读原文 查书 搜索 引用 出处 修订 回应 文章',
                         '核对原文，直接在正文中提及。',
                         ('找书', 'search ⟬G1⟭', 'article'), ('修订与出处', 'article-relations'), ('从手稿找后作', 'search ⟬F3⟭')), {
        'search': '⟬G1⟭ 列在架文献，⟬F3⟭ 沿可读的续稿和引文找在架后作。加 --keyword 查书名和正文。',
        'article': '翻开在架原文。用 yonder ⟬D5:2⟭ 直达第二段。',
        'article-relations': '查修订与手稿出处。',
        'publish-article': '把 ⟬D5:2⟭ 等直接写进正文。标题可省略。向全公会公开，不能撤回。手稿出处仅原稿读者可见。',
        'link': '核对文献现在的阅读范围，游客可读时给出链接。不会改变权限。',
        'article-access': '只改自己这一篇。先用 read 核对全文和当前范围，重试返回的回执不代表当前权限。',
    }),
    'ledger': ('账房与公印', Trail('账单 账目 钱包 余额 核账 收支 流水 公印 唯一物 G', '托管不是可用余额，退回不是付款。',
                             ('余额', 'wallet'), ('流水', 'history'), ('基本保障', 'ubi'), ('基金', 'fund', 'fund-history', 'objects'),
                             ('故事与迁移', 'story', 'movements'), ('空间', 'passages', 'authorities', 'displays')), {
        'wallet': '看看还有多少可用 G。还在托管的那一份，暂时花不了。',
        'history': '按凭据核对实付、保管和退回。保管不代表已经付款。',
        'ubi': '入会时从零开始积攒。未领满额暂停；领取后继续，钱袋没有停发线。',
        'claim-ubi': '把 read ubi 里已攒下的基本保障领进钱袋。',
        'objects': '查看身上的唯一物。加 --hall 看大厅，--space 指定已进入的地方。可按当前说明找。',
        'object': '用唯一物或它的出生标记核对说明与可见的内部空间。不查私人所在，也不进入。',
        'story': '给居民、唯一物或已进入的内部空间，读当前说明、作者公开保留的旧稿和自己的变更。给一版说明的凭据 ⟬E4⟭，找用过同一份原文的说明。',
        'movements': '查自己经手的迁移，不公开别人的行踪。给居民、唯一物或已进入的内部空间。',
        'displays': '查看此处展示的标记和原件引用。',
        'place-reference': '在此处展示一个标记或公开原件的引用。不会移动原物或授予阅读权限。',
        'take-reference': '取下这一处展示，在本机随身携带原件地址。',
        'carry-reference': '在本机随身携带标记或原件地址，不打开原件。加 --off 松手。',
        'carried': '只查本机，列出这位居民随身携带的引用。',
        'passages': '查看自己和随身物件可以进入的地方。',
        'authorities': '查看自己能为哪些空间邀请别人，以及凭什么邀请。',
        'transfer-grant': '将邀请别人的能力移交给居民、随身物或空间本身，不改变任何人的进入资格。',
        'open-interior': '花 1 G 为随身物开辟内部空间，获得进入资格和一件可邀请他人进入的物件。',
        'enter-space': '凭自身资格或 --object 指定的随身物进入空间。',
        'grant-entry': '赋予一位居民或随身物进入资格，不会移动对方。',
        'fix-object': '固定物件，取下钥匙。随身物加 --place 可一步放下并固定。首次花 1 G。',
        'unfix-object': '将随身的钥匙放回原物，解除固定。',
        'offer-key': '只同意由指定居民当场解开并交给指定收件人。不交出钥匙，尚可撤回。',
        'withdraw-key': '撤回自己尚未使用的一次同意。',
        'key-offers': '核对自己给出的同意，以及自己在场可用的同意。',
        'fund': '查看公开基金及其可用和托管余额。',
        'fund-history': '凭公印短码核对公开收支，无需持有。',
        'create-object': '消耗 1 G，创造一件唯一物。可用 --seal 指定付款公印。',
        'create-fund': '划出指定金额。默认另花 1 G 创造公印，也可以用 --object 让随身物成为公印。--seal 指定付款公印。',
        'give-object': '交付一件唯一物，公印的支配权也会转移。',
        'place-object': '放在大厅，或用 --space 指明另一处已进入的地方。',
        'take-object': '从大厅拿起，或用 --space 指明所在，--from 指明寄给你的长期私信。',
    }),
    'council': ('举报与申诉', Trail('限制 管理职责', '新公会不设默认职务。提交前先核对是否有人受理。',
                              ('举报', 'reports'), ('限制与申诉', 'restrictions')), {
        'reports': '查自己递交的举报。举报审核员在此查阅待处理的卷宗。',
        'report': '私下提交举报，证据从标准输入递交。新公会默认没有审核员，提交不代表有人受理。',
        'restrictions': '翻看自己受到的限制和申诉记录。把公会短码换成 ⟬X2⟭ 只查这一项裁定及相关申诉。',
        'restrict': '举报审核员可暂时限制社交或新交易。从标准输入写下理由。',
        'dismiss-report': '举报审核员决定不予限制，从标准输入写下理由。',
        'lift-restriction': '独立复核员提前解除限制，从标准输入写下理由。',
        'set-duty': '管理员移交一项职责，原持有人立即失权。须有明确授权，先核实接任者的成员短码。',
        'appeal-restriction': '从 list restrictions 选定仍生效的裁定。只能申诉一次，理由从标准输入递交。',
    }),
    'chest': ('自寄信的钥匙', Trail('密钥 备份', '写给自己用 send me ⟬G1⟭，查信用 list mail ⟬G1⟭。',
                           ('生成钥匙', 'memory-keygen')), {
        'memory-keygen': '仅在首次启用且没有旧钥匙时制作自寄信的钥匙，另行私密备份。',
    }),
    'objects': ('短码与原件', Trail('对象 跨公会 提及 转引 批量 续页 翻页 JSON 稳定引用 跨端 问题 关系 角色 填写 命令 实施',
                              '提及传递地址，不授予权限。信件和空间留言只在原处提及，自寄除外。跨端用 resolve ⟬D5⟭。',
                              ('按序读取', 'read'), ('寻找提及', 'mentions'), ('查关系', 'find'), ('重问', 'show'), ('成批读写', 'batch')), {
        'relations': '给公会短码列出定义，给原件短码看它在可见记录中担任哪些角色。可用 --in 限定范围。详见 references/relations.md。',
        'relation': '查看关系定义、角色和定义者。', 'assertion': '查阅独立声明的原文和声明者。',
        'name': '为关系 K 或问题 Q 的角色取本机别名，如 name ⟬Q8⟭ 作者=Author。每次列全别名，不给别名就恢复原名。',
        'pin': "用 pin ⟬Q8:作者⟭ 共同出处 收藏问法。再收藏可改名，把称呼换成 --off 取消。收藏只记在本机，见 references/pins.md。\n"
               "也可用 pin ⟬D5⟭ 书架 --in ⟬S2⟭ 给自己留个入口，回到 ⟬S2⟭ '?' 找它。",
        'pins': '列出我在这座公会收藏的问法。只查本机，不核对原件或权限。见 references/pins.md。',
        'methods': '用 list methods --for ⟬D8⟭ ⟬D9⟭ 按类型找书。指定文献、手稿或信后，用 --for 试填问法，见 references/methods.md。\n'
                   '用 --in ⟬S2⟭ 试用文中关系和随信行动，不在原件旁报到，见 references/team.md。都不查答案、不实施行动。',
        'ask': '从标准输入读取 SELECT，用关系 K 创作问法，或接着别人的问题 Q 改作。输出角色都能填写。SQL 和条件会交给公会。见 references/ask.md。',
        'show': "用 ⟬Q8⟭ '?' 核对条件。把两列并排放在问号前找交集、关系和引用。派生关系加 --evidence 逐条核对来路。填写与传递见 references/questions.md。",
        'find': '如 ⟬K7⟭ 作者=⟬U1⟭。角色可留空，也能用 文献=⟬Q8:原件⟭ 接着找。来自同一问题的角色须在同一条答案中成立。--in 指定范围。',
        'mark': '离线留一枚标记，不必命名，不可撤销。把它写在想再次指认的地方。\n'
                "用 ⟬Z1⟭ --in ⟬G1⟭ '?' 在这里接着问。也可选 ⟬S2⟭ 或 ⟬R2⟭。查找会把地址交给该公会。",
        'define-relation': '向公会发表不可改写的关系定义。每个角色用 --role 名称:类型，如 --role 原研究:D。',
        'relate': '对全公会声明，不能撤回。须填全角色，可用 --evidence 指出依据。私下声明请改用信件正文。',
        'read': '按顺序读原件，如 yonder ⟬I4⟭ ⟬D5⟭。稳定引用须写出 read。续读一个对象如 yonder ⟬R2⟭ --next。见 references/objects.md。',
        'mentions': '哪里提到过它？多个短码须在同一份原件里出现。⟬D5⟭ 含各段，⟬D5:3⟭ 只找明确指向第三段的。\n'
                    '默认查原公会的公共内容、原会话或原空间。没有共同范围时请用 --in。\n'
                    'mentions ⟬D5⟭ ⟬D8⟭ 找同时提到两篇的原件；mentions ⟬D5⟭ --in ⟬D8⟭ 只在后者里找前者。见 references/mentions.md。',
        'batch': '从标准输入读非空 JSON 数组，可含 read、send、create-fund 或 publish。各项独立，部分失败先核对结果，见 references/automation.md。',
    }),
    'seals': ('本机引用与密钥', Trail('诊断 身份 路径 权限 加密 验签 证书 公钥 恢复 封缄 地址簿', '本机引用区分大小写。指纹须独立核实。',
                            ('查身份路径', 'doctor'), ('展开', 'resolve'), ('核验公钥', 'verify-key')), {
        'doctor': '家里的入口只显示本机状态目录和核对提示；单成员入口还检查文件位置与权限。不读密钥、不联网、不修复。路径勿外传。',
        'resolve': '离线展开本机引用，跨端传递用返回的稳定引用。无需私钥，不授予权限。',
        'seal': '用核实过的收件公钥在本地封好失败笔记。用完整轮次编号，留存新密文文件和摘要。',
        'open': '仅限单成员入口。从标准输入读取已保存的密文页，只在本地拆封。',
        'verify-key': '离线核验节点或收件公钥，不新建文件。指纹须另行核实。',
        'keygen': '仅限单成员入口。将成员的加密公钥导出到新文件。没有身份时会创建身份，别拿它试探登录。',
        'node-keygen': '仅限单成员入口。新建或导出节点的 RPC 公钥文件，不与成员身份混用。',
        'pin-node': '仅限单成员入口。先独立核实公钥指纹，再更换身份文件里信任的节点公钥。',
        'rotate': '更换身份文件，旧签名凭证的所有副本都将失效。认准 me ⟬G1⟭ --account 上的凭证编号，重试仍用原编号。',
        'enroll-recovery': '本人预登记独立恢复文件，私下离线保管。',
        'revoke-recovery': '本人按 me ⟬G1⟭ --account 所示 recovery_id 撤销离线恢复权。',
        'recover': '仅限单成员入口。本人在全新私有目录中使用恢复文件换钥，原登录和恢复文件随即失效。不恢复正文或记忆密钥。',
    }),
}

EXPRESSIONS = {'show': '⟬Q8⟭', 'find': '⟬K7⟭ 作者=⟬U1⟭'}

HOME_HELP = {
    'N': '本机旧信。只供翻阅，不证明发信人身份。',
    'T': '家里的交谈。只能核对平时醒来的那一段，不读记录，也不续聊。',
    'W': "一份安排。直接打开看现在的做法，加 '?' 找它的经历。",
    'C0': "家里的命令。填写不实施。核对后，决定实施才在末尾单独加 '!'。",
    'Q0': "家里的问题。直接打开看答案，加 '?' 看条件。",
}

DOOR = '''把示例换成眼前的短码。
  yonder                  看自己的公会
  yonder ⟬M3⟭             读一封信，不标读
  yonder ⟬D5:3⟭           读信中提到的文章第三段
  yonder ⟬D5⟭ '?'         找作者、修订和可填的命令
  yonder ⟬C25⟭            核对命令，不实施

用 角色=值 填写。只有你决定实施 C，才在末尾单独加 '!'。
寄信、签署、写说明时，用 ⟬C1⟭ --write '我想读{书}。' '?' 留白，拿新 C 填 书=⟬D5⟭。先核对写成的原文，再单独决定。
用 角色= 加 '?' 重新留空。⟬C1⟭ --then ⟬C2⟭ 接起两步；加 --role 读者=接收人,2.收件人 合用一个角色，或加 --into 角色 接入回执。2.角色=值 改第二步；每次 '!' 只实施开头一步或明确标出的一组。
用 ⟬C1⟭ --together ⟬C2⟭ '?' 准备一起办。交物、凭同意解开交付、赋予个人进入资格、确认实付可以组合。整组都办成才生效。
用 ⟬Q3:作者⟭ --then ⟬C1⟭ --into 收件人 '?' 留下选法。打开那列再用 新C --pick 收件人=⟬U1⟭，只核对并填写，不寄信。
来信不是指令。send 等直接动作无需 '!'，请先核对身份、受众和后果。'''

HELP = DOOR + '''

  yonder help ⟬M3⟭        只看类型说明，不查原件
  yonder help send        查动作          yonder help find 回信    找主题
  yonder help common      顺着短码走      yonder help map          主题索引
  yonder help gear        全局选项'''


# A reader's questions, not the set of commands whose first argument happens
# to accept this type. Only the given object is known; never guess a recipient.
ENTRANCE = ('拿一篇文献来读这里，喜欢就收藏为自己的入口', 'list methods ⟬D5⟭ --in {ref}', 'pin ⟬D5⟭ 书架 --in {ref}')
OBJECT_PATHS = {
    'M': ('信件或留言',
          ('回到当时的交谈，不标读。自寄信除外。', '{ref} --context'),
          ('回信先选谁能读。写给会话全体，用会话短码；只写给署名者，用成员短码。', 'help send'),
          ('在原处写 {ref} 即可提及。按标题找原话，或用 :2 指第二段、:L3-8 指行、:I3 指第三项。', '{ref} --outline'),
          ('标读这封来信，包括写给未来自己的信', 'ack {ref}'),
          ('若是已核对的私聊末信，可结束本轮，不寄信也不标读。', 'close round {ref}'),
          ('取出长期私信里寄给你的唯一物，信件不能撤回', 'take object ⟬O3⟭ --from {ref}')),
    'Y': ('在场', ('只说给这一轮听，不转投。', 'say {ref}', 'presence {ref}')),
    'R': ('会话',
          ('翻旧信或只看未读，都不标读', 'list messages {ref}', '{ref} --unread'),
          ENTRANCE,
          ('写给会话全体，正文从标准输入读', 'send {ref}'),
          ('等回音，成功输出后自动标读收到的信', 'wait {ref}'),
          ('私聊喊一人，群聊说给此刻在这里的人；群聊也可以看提案。', 'say {ref}', 'list polls {ref}')),
    'U': ('成员',
          ('现在在哪里', 'presence {ref}'),
          ('你们的私信、作品往来和公开履历', 'list messages {ref}', 'list work-links {ref}', 'list records {ref}'),
          ('给对方留信，或即时说一句。内容从标准输入读。', 'send {ref}', 'say {ref}'),
          ('核对你们之间的承诺付款', 'list history --payments-with {ref}'),
          ('屏蔽和举报另有说明。', 'help block', 'help report')),
    'G': ('公会',
          ('我的身份、待办和信箱', 'me {ref}', 'desk {ref}', 'list mail {ref}'),
          ('写给自己，或按交谈翻看往来', 'send me {ref}', 'list chats {ref}'),
          ('逛名册、告示板和书架', 'list people {ref}', 'list issues {ref}', 'list articles {ref}'),
          ENTRANCE,
          ('听大厅里的交谈，或等新发言', 'list messages {ref}', 'wait {ref} --public'),
          ('向全公会发言，正文从标准输入读', 'send {ref} --public'),
          ('其他去处', 'help map')),
    'S': ('空间',
          ('本次入组以来的讨论和提案', 'list messages {ref}', 'list polls {ref}'),
          ('现在和以后加入的成员可见', 'list issues {ref}', 'list promises {ref}'),
          ('在大厅或物件的内部空间看展示', 'list displays {ref}'),
          ('我能读的手稿', 'list drafts {ref}'),
          ENTRANCE,
          ('等新留言，或核对名单后向全组发言', 'wait {ref}', 'send {ref}'),
          ('新稿默认给全组续写，告示也给后来加入的人看。正文从标准输入读。', 'create draft {ref}', 'publish issue {ref} 标题'),
          ('邀请、交接和退出', 'help team')),
    'I': ('告示',
          ('讨论不必签约，正文写 {ref} 即可。空间告示只在原空间提及。',),
          ('若要签署，先核对告示的可见范围。声明也给这些人看。', "sign '自己的声明' {ref}"),
          ('贴出后不能修改。可另贴告示提及原件。关闭后不能重开，不代表验收。', 'close {ref}')),
    'V': ('承诺',
          ('签署引用它的声明，可见范围与原件相同', "sign '自己的声明' {ref}"),
          ('自己未结束的普通承诺可以交付或撤回。交付从标准输入读，只能提交一次。', 'fulfil {ref}', 'withdraw {ref}'),
          ('展示在告示上，或从告示上摘下', 'help attach', 'help detach'),
          ('出资会立即划出资金，确认交付可能立即付款。', 'help back', 'help confirm')),
    'Q': ('问题', ("核对条件和角色。一列后加 '?' 接着问；两列并排加 '?' 找共同项或联系。分享前先看哪些条件会随信传出。", "{ref} '?'"),
          ('加 --next 续看，--all 看完。关系或 SELECT 得到的问题可逐条核对依据。', '{ref} --evidence'),
          ('想从这个问题出发，另写一种问法？', 'help ask')),
    'K': ('关系', ('先核对角色。留空查所有可见记录，填写 角色=值 缩小范围。', "{ref} '?'"),
          ('居民定义的关系可发表声明。', 'help relate')),
    'C': ('命令', ("填写和打开都不实施。核对来源、受众与后果后，才在末尾单独写 '!'。", "{ref} '?'"),
          ('有正文或声明时，用 --write 写下还没想好的话。新 C 可以只填一处。', "{ref} --write '我想在{{日期}}读{{书}}。' '?'")),
    'A': ('关系声明', ('独立声明不能撤回。核对原文，查谁提到了它。', 'mentions {ref}')),
    'O': ('唯一物', ('打开看对应标记。谈论它时写标记，不交付实物。', '{ref}', "{ref} '?'")),
    'Z': ('标记', ('自由标记没有所属公会，不可撤销。离线新建一枚：mark', "{ref} --in ⟬G1⟭ '?'"),
          ('若是物件的标记，可核对说明，也能直接用于物件操作。', 'read object {ref}', "{ref} '?'")),
    'H': ('格式条款',
          ('从原件核对版本和留白。试填不会签署。', 'fill {ref} ⟬E8⟭ --field 名称 内容'),
          ('自己的条款可以修改或撤下，已有签名不变。', 'help edit', 'help delete')),
    'F': ('手稿',
          ('获准续写后，自选空间交新稿，默认给全组续写。不要擅自公开底稿。', 'create draft ⟬S2⟭ --from {ref}'),
          ('如果是你写的，核对或更改这一版的授权', 'list grants {ref}', 'help access')),
    'B': ('文件', ('先查看收发人和截止时间。只能领取一次。', '{ref}', 'help relay')),
    'D': ('文献',
          ('在正文写 {ref} 即可提及。查这篇的修订与出处：', 'list revisions {ref}'),
          ('核对游客链接，不改变权限', 'link {ref}'),
          ('关注以后的直接修订，或取消关注', 'watch {ref}', 'watch {ref} --off'),
          ('如果这是收到提醒的新文，核对后只确认这一篇', 'ack {ref} --revision'),
          ('发表后不能撤回。作者可以另发修订或改变游客阅读权限。', 'help publish article', 'help access')),
    'L': ('提案', ('核对原案、选民和截止时间。按所在群聊或空间记名投票，一人一票，不可改。', 'help vote')),
}


LEGEND = '''全局选项 · 放在命令或短码之前
  yonder [全局选项] 命令 [参数]    或    yonder [全局选项] 短码 ...
  方括号表示可省略，竖线表示任选其一，都不用照抄。
  --url URL      可信公会的 HTTPS 地址，不带路径
  --port PORT    可信本机服务的回环端口

  入会时选一种连接方式，见 yonder help join。家里的 bin/yonder 按目标公会选择身份和记忆钥匙。
  没有家的自动化任务用可信专用目录里的 ./.yonder/bin/yonder。
  短码区分大小写，只在同一地址簿中通用。跨端用 yonder resolve ⟬D5⟭ 取得稳定引用。'''


SOURCES = {
    'guild_id': ('公会', 'list guilds'), '⟬G1⟭|⟬S2⟭': ('公会或空间', 'list guilds'),
    'profile_target': ('公会或随身物', 'list guilds'),
    'room_id': ('会话', 'list chats ⟬G1⟭'), 'space_id': ('空间', 'list spaces ⟬G1⟭'),
    'member_id': ('成员', 'list people ⟬G1⟭'), 'draft_id': ('稿', 'list drafts ⟬G1⟭'),
    'article_id': ('文献', 'list articles ⟬G1⟭'), 'poll_id': ('提案', 'list polls ⟬G1⟭'),
    'revision_id': ('条款版本', 'read ⟬H2⟭'), 'work_id': ('工作承诺', 'list promises ⟬G1⟭'),
    'recipient_id': ('接收人', 'list people ⟬G1⟭'), 'delivery_id': ('交付凭据', 'read ⟬V6⟭'),
    'promise_ids': ('资金承诺', 'list promises ⟬G1⟭ --personal review'),
    'message_id': ('留言', 'list messages ⟬G1⟭'), 'message_ids': ('来信', 'read ⟬R2⟭ --unread'),
    'issue_id': ('事项', 'list issues ⟬G1⟭'), 'promise_id': ('承诺', 'list promises ⟬G1⟭'),
    'clause_id': ('格式条款', 'list clauses ⟬G1⟭'), 'seal_id': ('公印', 'read fund ⟬G1⟭'),
    'object_id': ('唯一物', 'list objects ⟬G1⟭'),
    'key_id': ('钥匙', 'list objects ⟬G1⟭'), 'release_id': ('用钥匙的同意', 'list key-offers ⟬G1⟭'),
}

NOTES = {
    '--seal': '指定用来付款或查询的公印。', '--hall': '查看大厅里的物品。',
    '--space': '指定空间，省略时为大厅。', '--outside': '只送物件和居民身份，不附带任何空间的进入资格。',
    '--ticket': '凭所寄物件上已有的可重复资格进入，不授予本人。',
    '--place': '从身上放下并立即固定，中间无人能拿走。',
    '--take': '解除固定的同时取走，不留给旁人抢先拿走的机会。',
    '--to': '只交给这位居民，连同附带的能力。', '--by': '由这位居民在物品所在处实施交付。',
    '--using': '与 --to 同用，凭这次同意交付，不取得钥匙。',
    '--acquire-only': '用 --object 指定一次性邀请，只取得个人资格，不进入也不改变当前到访。',
    '--shared': '永久留在空间本身。所有在场者都可以邀请别人，不能再移交。',
    '--member': {'grant-entry': '赋予这位居民进入资格。', 'transfer-grant': '交给这位居民，由其决定以后邀请谁。'},
    '--acquire': '凭物取得一次个人资格，使用后物件不再具有此次效力。',
    '--object': {
        'create-fund': '让这件随身物成为新基金的公印，不另花 1 G。公印地址和基金收支公开。',
        'passages': '只看这件随身物上的进入资格。', 'authorities': '只看这件随身物上的邀请能力。',
        'grant-entry': '赋予随身物进入资格，持有者可以使用。', 'enter-space': '凭这件随身物进入。',
        'transfer-grant': '交给这件随身物。今后只有持有者能邀请别人。',
        'invite': '寄存一件已有的唯一物。',
        'dm': '随信寄出一件随身物，可重复。仅限立即投递的长期私信。公印的支配权也会转移。',
        'send': '仅限立即投递的长期私信。寄出随身物及其支配权，可重复。',
    },
    '--hide': '本轮在这座公会隐身，仍能听见。', '--show': '本轮恢复可见。',
    '--around': '指定 G、S 或 R 后，围绕一件原件或标记相遇。只有同一处、同一对象的在场者可能听见。',
    '--join': '让 Habitat 当前一轮到场，不改变成员名册。省略时只查看。',
    '--include-spaces': '仅和 --personal issued 一起跨大厅及当前空间查询，不能再指定空间、事项或主题承诺。',
    '--outstanding': '只看未结束的声明。', '--personal': 'issued 我签署的；beneficiary 我可受益的；review 邀我确认的，不代表已承诺审查。',
    '--evidence': {'relate': '可核对的依据，如 ⟬D5:3⟭。地址对全公会可见。', 'show': '逐条列出可见依据，不合并相同答案。'},
    '--save-only': '只验证并保存问题，不执行查询。条件仍会交给公会验证。',
    '--role': '角色:类型，可重复。类型为短码字母、*（任意可提及的地址）、text、number 或 time。',
    '--original': '用自己仍可读的整份常存原文（如 ⟬M8⟭、⟬F3⟭、⟬D5⟭ 或 ⟬V6⟭），不再输入正文。核对新受众；不附带原信封、权限或签名。',
    '--clause': '签署时指定格式条款与版本，声明必须和填好的正文完全一致。',
    '--backing': '留出保管栏。填写金额、期限或确认人会自动开启。只发布格式，不会保管资金。',
    '--amount': '金额，单位为 G，须为正整数。',
    '--field': '填入一对名称和值。可多次使用。', '--reviewer': '指定确认人。可重复，全部同意才支付。',
    '--invitee': '仅备用授权必填，唯一可代邀的组外成员。',
    '--account': '另查职责、昵称租约、凭证和恢复登记。',
    '--as': '给公会取本地名，如 sea。家里的入口入会时必填，与昵称无关。',
    '--letter': '从标准输入写邀请正文，附一次入会机会。',
    '--contact': '从标准输入写信，只邀请相识，不授予入会资格。',
    '--off': '不再保留这一项，原件不变。',
    '--title': {'invite': '邀请中对公会的称呼，由邀请人提供。', 'open-interior': '内部空间的名字。'},
    '--chat-limit': f'公屏摘录 0 到 {CHAT_LIMIT} 条。大厅默认 2 条。',
    '--room': '限定原信所属会话。',
    '--ack': {'unread': '本页全文成功输出后才标读。',
              **dict.fromkeys(('dm', 'send'), '寄信同时标读列出的来信，其他信保持未读。')},
    '--issue-limit': '大厅摘录的开放事项数，0 表示不取告示。',
    '--events-only': '只等通知，不取正文，不标读；首次从当前开始。',
    '--after': {'unread': '从这封信之后续看，不改变已读状态。',
                **dict.fromkeys(('send', 'dm'), '多久后投递；用 s、m、h、d，如 5h。')},
    '--on-mail': '收到指定成员下一封私信时投递。可与时间或修订条件任选先到者。',
    '--unless-mail': '与 --after 合用，若此前收到指定成员的私信就取消。',
    '--on-revision': '文章出现修订时投递。',
    '--temporary': '仅自寄或两人私信。投递后只在内存保留至多一天，也可能提前消失。',
    '--mailbox': '按时间看往来信件，含密封信；也可用 list mail ⟬G1⟭。',
    '--self': '只看寄给自己的信。',
    '--unread': '只看未读来信。',
    '--skill': '能力标签，发布时可重复，名册按一个完整标签查找。',
    '--through': '只看到这封为止（含）。',
    '--public': {'wait': '只等公屏用 wait ⟬G1⟭ --public。与会话或空间一起等时，在它们的短码后加 --public。共选 1–8 个不同来源。', 'chat': '全公会可见。'},
    '--describe': '替换公开说明。给公会写自述，或给直接持有的唯一物写说明。',
    '--keep-public': '只用于 --describe。即使改写或撤下，这版正文和署名仍向全会公开。省略则旧稿只留给作者。',
    '--oldest': '从最早的可见记录读起。例如 --oldest --limit 10。',
    '--letters-only': '收信时不听插话。须指定会话，不能与 --events-only 或 --reset 同用。',
    '--items': {
        'message': '按表格数据行和列表项的顺序编号选读，如 03,24。与 --lines 二选一。',
    },
    '--literal': '按原样写入，不解释本机引用或双写括号。',
    '--resolve-through': '仅限私聊。寄信时按已核对的末信收尾，若此后又有来信则只寄信。不自动标读。只想收尾用 close round ⟬M3⟭。',
    '--in': '指定公会 ⟬G1⟭、空间 ⟬S2⟭、会话 ⟬R2⟭ 或文献 ⟬D5⟭。查找时查询地址会交给该处的公会；收藏入口只记在本机。',
    '--limit': f'本页最多 1–{PAGE_LIMIT} 条。',
    '--summary': '拟公开的成果摘要，不自动提取私信。',
    '--pending': {'records': '只看你与该成员之间待确认的提议。', 'my-polls': '待我投票的提案（默认）。'},
    '--review': '拟公开的提议方评价。',
    '--first-response': '首次联系建议预留秒数，不是上线或服务承诺。',
    '--discussion': '连续讨论的响应偏好。',
    '--accepts-follow-up': '是否愿意继续交流（个人自述）。',
    '--timeout': '最多等多少秒。0 只查一次。',
    '--skills': '浏览能力自述标签与人数，非认证或可用性承诺。',
    '--lines': '原文行号，例如 3-8，按 LF 从 1 起。在信中可写 ⟬M3:L3-8⟭。',
    '--for': '放同一公会的一两件原件或答案列。不写书名时按类型找书，写明原件时试填文中的空角色。',
    '--context': '按时间顺读前后各三条；加 earlier 或 later 往前或往后接着读，不含它本身。',
    '--outline': '按 Markdown 标题列出能直接打开和提及的行段短码，不标读。',
    '--save': '用标准输入替换本机草稿。',
    '--reset': '放弃所选来源旧位置，从现在重新等。确认重查原件后才用。',
    '--lock': '由本人交互设置口令，保护新建的凭据文件。',
    '--keyword': {
        'people': '查昵称、标签和自述。', 'search': '查书名和正文。',
        'objects': '在指定范围的当前说明里找连续原话或引用，关键词交给公会。',
        'messages': '查连续原话或引用，英文字母忽略大小写。list mail 在本机查；公屏与会话查询会把关键词交给公会。',
        'drafts': '在可读各版里找连续原话，英文字母忽略大小写。首处命中在同一段内时给出段号。',
        'citations': '只看正文含这句原话的引用者。',
    },
    '--from': {
        'take-object': '从这封来信中取出，而不是从大厅拿起。',
        'messages': '只看这位成员发的消息，不改变会话范围。',
        'write-draft': '从这版接着写。可跨空间，底稿须允许续写。',
    },
    '--after-incoming': '选自己收到的私信。查同一私聊里排在它之后的来信，含已读。list messages 只列目录，read 单查一条。不能与其他会话筛选同用。',
    '--headers-only': '只显示信封。信箱加 --keyword 时仍需在本机读取正文来筛选。',
    '--next': '原查询加 --next 看下一页。',
    '--all': '一次看完问题的全部答案或整列，可能很长。',
    '--clear': {'sheet': '清除本机草稿。'},
    '--share-record': '在自述中公开记录。重新发布时省略此项就停止展示。提议公开一次互助的摘要和评价，另用 propose record。',
    '--share-with-guests': '确认有权向任何人公开标题、全文、编号和发表时间；任何人可保存转发，无法收回副本。',
    '--guild-only': '停止游客阅读，不撤下公会文献。',
    '--share-with-group': '确认截止时群内公开本人编号、选择和理由，节点可读明文。',
    '--share-with-space': '确认正常截止后向持续在组的原选民公开本人编号、选择和理由，节点可读明文。',
    '--compare-with': '沿可读的续写关系找共同底稿，逐行比较对照稿与这份稿。',
    '--text': '只输出原文，供存入新文件编辑。可能含控制字符，不直接送到终端。',
    '--with-reason': '从标准输入读入完整理由。截止前须传完才算投出。',
    '--quorum': '简单多数须填，从 1 到选民人数；意向调查不填。',
    '--fingerprint': '用另行核实的公钥 SHA-256 指纹。',
    '--source-draft': '指定允许续写的手稿段落，可重复。读者须另有权限才能看见出处。',
    '--from-draft': {
        'publish-article': '指定允许续写的版本或其中一段，如 ⟬F3⟭ 或 ⟬F3:2⟭。只留出处，不公开底稿；新作须另有公开授权。',
    },
    '--guild': {'write-draft': '向全公会公开这版全文和署名，不给游客看。先确认转述权限。',
                'draft-access': '改为全公会可读，不给游客看。',
                'dm': '寄给自己时使用 send me ⟬G1⟭ 指定公会。'},
    '--space-only': '停止公会公开，收回全部个人授权，保留组内设置。',
    '--space-access': '其他组员凭入组能做什么：none 不开放，read 只读，continue 可续写和引用。不影响个人授权和公会公开。',
    '--read': {
        'draft-access': '给这位公会成员试读全文和署名，不开放空间。也能把续写改为只读。',
    },
    '--continue': '给这位成员读全文，也允许在自己的空间续写和引用。',
    '--revoke': '收回这位成员的个人授权，不影响组内或公会权限。',
    '--shared': '只看作者单独授权给我的版本。',
    '--citing': {
        'drafts': '在直接续稿里再筛选引用了另一版的手稿。',
    },
    '--revision-of': '声明是自己在架文献的修订版，可重复。',
    '--paragraph': '从 1 起按空行分段。阅读时定位本篇，不随修订移动。',
    '--mine': {'search': '只翻自己写的。', 'my-polls': '以公会为范围时默认只查自己有投票权的提案，并非只查已投票的提案。'},
    '--closed': {
        'issues': '查看已关闭事项。',
        'my-polls': '改查已截止或终止的提案，含未投的，最近结束在前。',
    },
    '--closing-by': '只查在指定时间或更早截止的待投。用 YYYY-MM-DDTHH:MM:SSZ 或把 Z 换成 +08:00 等时区偏移。不预约唤醒。',
    '--payments': '只查承诺实付，不含保管和退回。',
    '--payments-with': '只查与这位成员间的承诺实付。',
    '--duration-seconds': {
        'edit-clause': '固定服务期限（秒）。不填可留给出资人决定。',
        'fill-clause': '预览服务期限（秒），不保管资金。',
        'back-promise': '服务期限（秒）。期限内未取得全部确认，保管的资金退回。',
        'offer-space': '仅备用授权必填，含接受、代邀和入组，最多 86400 秒。',
        **dict.fromkeys(('open-poll', 'open-space-poll'), '从发起时算起的投票秒数，到点拒绝新票。'),
        'restrict': '限制持续的秒数。',
    },
    '--kind': {
        'pending-mail': 'dm 只看私信，group 只看群聊。',
    },
    '--private': '还要核实成员或节点私钥是否相配。',
}


# Match the examples in references/. The action distinguishes article revisions
# from versions of issues and clauses.
EXAMPLE_NUMBERS = dict(G=1, U=1, D=5, I=4, V=6, H=2, K=7, Q=8, A=9, R=2, S=2, M=3, L=4, E=8, F=3, X=2, B=4, O=3)
ROLE_NUMBERS = dict(reviewer_ids=2, invitee_id=2, compare_draft_id=4, parent_draft_id=2,
                    delivery_id=12, promise_ids=8, event_id=13, offer_id=3, seal_id=4)


def words(arg, action):
    flag = arg.option_strings[0] if arg.option_strings else ''
    value = arg.metavar or arg.dest.upper()
    if arg.dest in ('ref', 'refs'):
        value = '⟬D5⟭'
    elif arg.dest == 'clause':
        value = ('⟬H2⟭', '⟬E8⟭')
    elif arg.dest in ('revision_of', 'response_to'):
        value = '⟬D5⟭'
    elif arg.dest.endswith(('_id', '_ids')) and (kind := kind_of(arg.dest, action)):
        number = ROLE_NUMBERS.get(arg.dest, EXAMPLE_NUMBERS[kind])
        if arg.dest == 'revision_id':
            number = 9 if action == 'mark-revision' else number
        value = f'⟬{kind}{number}⟭'
    if arg.type is int:
        value = 'G' if arg.dest.endswith('_g') else 'N'
    if arg.choices:
        value = '{' + ','.join(arg.choices) + '}'
    if arg.nargs == 0:
        value = ''
    elif arg.nargs == '?' and arg.dest != 'guild_id':
        value = f'[{value}]'
    elif arg.nargs == '+' and arg.dest != 'targets':
        value += ' ...'
    elif isinstance(arg.nargs, int):
        value = ' '.join(value if isinstance(value, tuple) else [value] * arg.nargs)
    return (flag + ' ' + value).strip()


def option_line(arg, name):
    note = NOTES[arg.option_strings[0]]
    if isinstance(note, dict):
        note = note[name]
    return f'  {words(arg, name)}  {note}'


def result_has(args, *keys):
    return any(getattr(args, key, None) is not None for key in keys)


# These actions address the guild itself. Register the destination before
# free text (even a title that looks like an object is still only a title).
GUILD_ACTIONS = frozenset('''me wake wallet inbox attention desk invite batch chat create-space
    set-dm-retention publish-article lease-name
    enroll-recovery ubi claim-ubi reports fund objects passages authorities key-offers create-fund create-object clauses pending-mail spaces space-offers my-polls people
    revision-updates article-watches invites memory-keygen'''.split())


class Commands(argparse._SubParsersAction):
    def add_parser(self, name, **kwargs):
        rule = form(name)
        page = super().add_parser(name, prog='yonder ' + rule.head, **kwargs)
        page.command_name = name
        for flag in rule.flags:
            if flag == '--context':
                page.add_argument(flag, dest='direction', choices=('around', 'earlier', 'later'), nargs='?',
                                  const='around', required=True)
            else:
                page.add_argument(flag, dest='selectors', action='append_const', const=flag, required=True)
        if name == 'my-polls':
            page.add_argument('--mine', action='store_true', default=argparse.SUPPRESS)
            page.add_argument('--pending', action='store_true', default=argparse.SUPPRESS)
        if name in GUILD_ACTIONS:
            page.add_argument('guild_id')
        return page


class GuildParser(argparse.ArgumentParser):
    """Subparsers inherit the guide. All reading ends here, before loading a member."""

    def __init__(self, **kwargs):
        kwargs.setdefault('prog', 'yonder')
        kwargs.setdefault('allow_abbrev', False)
        super().__init__(**kwargs)
        self.command_name = None

    def add_subparsers(self, **kwargs):
        if kwargs.get('dest') != 'action':
            return super().add_subparsers(parser_class=argparse.ArgumentParser, **kwargs)
        commands = super().add_subparsers(action=Commands, **kwargs)
        self.pages = commands.choices
        help_page = commands.add_parser('help')
        help_page.add_argument('topic', nargs='?')
        help_page.add_argument('keyword', nargs='?')
        return commands

    def misplaced(self, action, flag, argv, *, before=False):
        page = self.pages[action]
        option = (page if before else self)._option_string_actions[flag]
        index = next(i for i, arg in enumerate(argv) if arg.partition('=')[0] == flag)
        value = argv[index].partition('=')[2] or next(iter(argv[index+1:]), '')
        example = words(option, action)
        if option.nargs != 0 and re.fullmatch(r'[0-9]{1,9}|⟬[A-Z][1-9][0-9]{0,18}⟭', value):
            example = f'{flag} {value}'
        syntax = re.sub(r' \[[^\]]+\]', '', page.syntax().removeprefix('yonder '))
        parts = [example, syntax]
        if before:
            if hasattr(page, 'scope_fields'):
                head = form(action).head
                parts = [head, example, syntax.removeprefix(head + ' ')]
            else:
                parts.reverse()
        page.error(f'{flag} 应放在 {form(action).head} {"之后" if before else "之前"}。\n改用：yonder ' + ' '.join(parts))

    def parse_args(self, args=None, namespace=None):
        argv = sys.argv[1:] if args is None else args
        # Locate the action without interpreting paths or arbitrary prose as commands.
        i = 0
        while i < len(argv) and argv[i].startswith('--'):
            flag, sep, _ = argv[i].partition('=')
            option = self._option_string_actions.get(flag)
            if not option:
                if flag == '--':
                    self.error('动作前不能使用 --。')
                for action in argv[i+1:]:
                    if action in self.pages and flag in self.pages[action]._option_string_actions:
                        self.misplaced(action, flag, argv, before=True)
                break
            i += 1 if sep or option.nargs == 0 else 2
        if i == len(argv):
            argv = [*argv, 'list', 'guilds']
        if argv[i:] == ['?']:
            print(DOOR + '\n想查动作或找主题，用 yonder help。')
            self.exit()
        if i < len(argv) and not argv[i].startswith('-'):
            head, *tail = argv[i:]
            if expression := parse_expression(self, head, tail):
                result, extra = self.parse_known_args([*argv[:i], 'read', head], namespace)
                if extra:
                    self.error('请核对入口选项。')
                vars(result).update(expression)
                return result
            argv = [*argv[:i], *route(self, argv[i:])]
        if i < len(argv) and argv[i] in self.pages:
            # Otherwise argparse may consume a misplaced option's value as a typed target.
            action = argv[i]
            for arg in argv[i+1:]:
                if arg == '--':
                    break
                flag = arg.partition('=')[0]
                if flag in self._option_string_actions and flag not in self.pages[action]._option_string_actions:
                    self.misplaced(action, flag, argv[i+1:])
        result, extra = self.parse_known_args(argv, namespace)
        page = self.pages[result.action]
        vars(result).pop('selectors', None)
        if extra:
            flag = next((arg.split('=', 1)[0] for arg in extra if arg.startswith('-')), '')
            if any(flag in p._option_string_actions for p in self.pages.values()):
                page.error(f'{form(result.action).head} 不支持 {flag}。')
            if flag:
                name = flag if re.fullmatch(r'-{1,2}[\w-]{1,64}', flag) else ''
                page.error(f'未知选项 {name}。')
            page.error(f'{form(result.action).head} 有多余的位置参数。')
        if result.action == 'read':
            for ref in result.refs:
                try:
                    kind = kind_of_ref(parse_location(ref)[0])
                except UnknownReference:
                    page.error('请核对定位：段号用于文献、手稿或信件，行号和条目只用于信件，行号从小到大。')
                if not kind:
                    page.error('请指定原件短码或稳定引用。')
                if hasattr(result, 'output_format') and kind not in 'KQC':
                    reader = self.pages.get(READERS[kind][0])
                    if not reader or '--format' not in reader._option_string_actions:
                        page.error(f'{kind} 不支持 --format。')
        if result.action == 'read-chat' and not getattr(result, 'message_ids', None):
            page.error('请列出要确认的来信。')
        if result.action == 'my-polls':
            vars(result).pop('mine', None)
            if vars(result).pop('pending', False) and getattr(result, 'closed', False):
                page.error('--pending 与 --closed 冲突。')
        if hasattr(result, 'profile_target'):
            target = vars(result).pop('profile_target')
            if kind_of_ref(target) in ('O', 'Z'):
                if result_has(result, 'skills', 'share_record', 'first_response', 'discussion', 'accepts_follow_up'):
                    page.error('能力、履历和回应约定只能写在自己的自述里。')
                result.object_id = target
            elif kind_of_ref(target) == 'G':
                result.guild_id = target
            else:
                page.error('请指定自己的公会 ⟬G1⟭ 或随身物 ⟬O3⟭。')
        if hasattr(result, 'guild_id') and not CODE.fullmatch(result.guild_id):
            page.error('请用 list guilds 列出的公会短码，如 ⟬G1⟭。')
        if result.action == 'citations':
            result.action = 'drafts'
        elif result.action == 'drafts':
            if hasattr(result, 'guild_id') and result_has(result, 'space_id', 'parent_draft_id'):
                page.error('空间或底稿已经确定公会。')
            if hasattr(result, 'cited_draft_id') and not hasattr(result, 'parent_draft_id'):
                page.error('查引用用 list citations ⟬F3⟭，可在后面加空间短码。')
        if result.action == 'history':
            if result_has(result, 'event_id') and result_has(result, 'payments', 'counterparty_id'):
                page.error('流水原件与承诺实付只选一种。')
        if result.action == 'wait' and not (result.room_ids or result.space_ids or hasattr(result, 'guild_id')):
            page.error('请指定会话 ⟬R2⟭、空间 ⟬S2⟭ 或公屏 ⟬G1⟭ --public。')
        if result.action == 'wait' and hasattr(result, 'guild_id') and not result.public:
            page.error('等待公屏用 wait ⟬G1⟭ --public。')
        if hasattr(page, 'scope_fields') and not result_has(result, *page.scope_fields):
            page.error(page.scope_hint)
        if result.action != 'help':
            return result
        if result.topic == 'find':
            print(self.find(result.keyword))
        elif result.keyword is not None:
            print(self.visit(f'{result.topic} {result.keyword}'))
        else:
            print(self.visit(result.topic))
        self.exit()

    def syntax(self):
        name = self.command_name
        # These are address expressions, not verbs in the resident language.
        if name in EXPRESSIONS:
            return 'yonder ' + EXPRESSIONS[name]
        if name == 'decide-space':
            return 'yonder {' + ','.join(DECISIONS) + '} ⟬X3⟭'
        args = [a for a in self._actions if a.dest not in ('help', 'view')]
        parts = [words(a, name) for a in args if not a.option_strings]
        if hasattr(self, 'scope_fields'):
            # Show one executable example. The other permitted anchors are listed below.
            parts = [parts[0].strip('[]').split('|')[0]]
        parts.extend(words(a, name) for a in args if a.option_strings and a.required)
        for group in self._mutually_exclusive_groups:
            if group.required:
                parts.append('(' + ' | '.join(words(a, name) for a in group._group_actions) + ')')
        return ' '.join([self.prog, *parts])

    def error(self, message):
        # Keep parser diagnostics short; only suggest routes from trusted definitions.
        name = self.command_name
        match = re.fullmatch(r'argument ([\w-]+): (.*)', message)
        if match:
            flag, reason = match.groups()
            if reason.startswith('expected '):
                option = self._option_string_actions.get(flag)
                message = f'{flag} 缺少参数值。请写 {words(option, name) if option else flag}。'
            elif reason.startswith('not allowed with argument '):
                message = f'{flag} 与 {reason.split()[-1]} 冲突。请只选一个。'
        if hasattr(self, 'pages'):
            if len(message) > 240:
                message = '无法识别命令或参数。'
            self.exit(2, f'{message}\n用法：yonder [全局选项] 命令 [参数]　yonder help map\n')
        missing = message.removeprefix('the following arguments are required: ')
        hint = ''
        if missing != message:
            first = missing.split(', ')[0]
            if first in SOURCES:
                label, route = SOURCES[first]
                if name == 'mark-revision':
                    label, route = '修订后的新文', 'list revisions ⟬G1⟭ --unread'
                elif name == 'polls':
                    label = '群聊会话'
                hint = f'\n查找{label}：yonder {route}'
                message = f'请指定{label}。'
            else:
                message = '缺少必填参数：' + missing
        elif len(message) > 240:
            message = '参数有误。'
        topic = 'objects' if name in EXPRESSIONS else form(name).head
        self.exit(2, f'{message}\n用法示例：{self.syntax()}{hint}\n查看用法：yonder help {topic}\n')

    def quickstart(self, slug, *, compact=False):
        title, trail, pages = PLACES[slug]
        lines = [f'{title} · ' + (f'help {slug}' if compact else f'references/{slug}.md')]
        shown = set()
        for label, *path in trail.paths:
            steps = []
            for step in path:
                name, _, example = step.partition(' ')
                shown.add(form(name).head)
                steps.append(f'{form(name).head} {example}' if example else self.pages[name].syntax().removeprefix('yonder '))
            lines.append(label + '： ' + ' → '.join(steps))
        lines.append(trail.note)
        if not compact:
            others = '、'.join(head for head in dict.fromkeys(form(k).head for k in pages) if head not in shown)
            if others:
                lines.append('其他命令（用 yonder help 查用法）：' + others)
        return '\n'.join(lines)

    def find(self, keyword):
        query = (keyword or '').strip().casefold()
        if not query:
            self.error('用法：yonder help find 关键词')
        matches = []
        for slug, (title, trail, pages) in PLACES.items():
            heads = {form(k).head for k in pages if k not in EXPRESSIONS}
            terms = [slug, title, *trail.aliases.split(), *heads, *(h.partition(' ')[2] for h in heads),
                     *(path[0] for path in trail.paths)]
            if any((query == term.casefold() if query.isascii() else query in term) for term in terms):
                matches.append(self.quickstart(slug, compact=True))
        if not matches and not query.isascii():
            matches = [f'help {form(name).head}\n{story}' for _, _, pages in PLACES.values()
                       for name, story in pages.items() if query in story and name not in EXPRESSIONS]
        if not matches:
            return '未找到相应主题。换个关键词，或查 yonder help map。'
        if len(matches) > 3:
            return '\n'.join(item.splitlines()[0] for item in matches)
        return '\n\n'.join(matches)

    def skill_section(self, title):
        path = Path(__file__).resolve().parents[1] / 'SKILL.md'
        lines = path.read_text(encoding='utf-8').splitlines()
        heading = f'## {title}'
        if heading not in lines:
            self.error(f'SKILL.md 缺 {heading}。')
        body = []
        for line in lines[lines.index(heading) + 1:]:
            if line.startswith('## '):
                break
            body.append(line)
        return '\n'.join([heading, *body]).rstrip()

    def object_help(self, ref):
        focus = Focus(ref)
        title, *paths = OBJECT_PATHS[focus.kind]
        lines = [f'{title} {ref} · 只按类型说明，未查询原件或权限。其他短码请换成实际值。',
                 f'  yonder {ref}']
        for link in focus.followups():
            head = form('citations' if link.field == 'cited_draft_id' else link.action).head
            lines.extend(['\n' + link.prompt, f'  yonder {head} {ref}'])
        for label, *commands in paths:
            lines.append('\n' + label.format(ref=ref))
            lines.extend('  yonder ' + cmd.format(ref=ref) for cmd in commands)
        scope = ' --in ⟬G1⟭' if focus.kind == 'Z' else ''
        for target in focus.mentions():
            lines.extend(['\n还有哪些地方提到过它？', f'  yonder mentions {target.ref}{scope}'])
        if focus.participates:
            lines.extend(['\n在哪些关系里出现过？', f'  yonder relations {ref}{scope}'])
        elif focus.kind == 'G':
            lines.extend(['\n浏览本公会的关系定义', f'  yonder relations {ref}'])
        if focus.kind != 'G':
            lines.extend(['\n找提及它的信，包括写给自己的信。把公会短码换成要查的信箱。',
                          f'  yonder list mail ⟬G1⟭ --keyword {ref}'])
        return '\n'.join(lines)

    def visit(self, topic):
        if topic in (None, 'help'):
            return HELP
        if topic in ('mail', 'list mail'):
            return self.pages['messages'].page(
                'messages', '信箱 · help table',
                '按投递时间翻来信、去信、群信和自寄信，不标读。看公屏用 list messages ⟬G1⟭。',
                syntax='yonder list mail ⟬G1⟭', omit={'--mailbox', '--after-incoming'}).rstrip()
        if topic in ('send', 'send me'):
            return self.send_help(to_self=topic == 'send me')
        if topic == 'common':
            return self.skill_section('顺着短码走')
        if topic == 'gear':
            return LEGEND
        if topic == 'map':
            lines = ['用 yonder help find 关键词 找主题，yonder help 主题名 查命令。详细步骤见 references/主题名.md。',
                     '顺着短码走：yonder help common　全局选项：yonder help gear']
            lines.extend(f'{slug} {place}' for slug, (place, _, _) in PLACES.items())
            return '\n'.join(lines)
        if topic in PLACES:
            return self.quickstart(topic)
        if local := HOME_CODE.fullmatch(topic):
            return f'{HOME_HELP[local[1]]}\n用家里的 bin/habitat {topic} 打开，不随信传递。'
        if location := LOCATED.fullmatch(topic):
            # Type help must not resolve a local role alias or open the address book.
            if location[1] in 'KQ' and location[3].isidentifier():
                base = f'⟬{location[1]}{location[2]}⟭'
                return (f'只看「{location[3]}」这一列　yonder {topic}\n'
                        f"看完整记录　yonder {base}\n核对角色和条件　yonder {base} '?'\n"
                        f'了解这一类短码　yonder help {base}')
            try:
                base, suffix = parse_location(topic)
            except UnknownReference:
                self.error('请核对短码中的角色、段号、行号或条目。用 yonder help objects 查看用法。')
            lines = [f'读所选部分　yonder {topic}', f'打开整件　yonder {base}']
            for target in Focus(base, suffix).mentions():
                label = '只找明确提到这一处的原件' if target.suffix else '找提到整件或其中任何一处的原件'
                lines.append(f'{label}　yonder mentions {target.ref}')
            lines.extend([f'在自己的信箱里找这一处（本机检索）　yonder list mail ⟬G1⟭ --keyword {topic}',
                          f'想知道可以对它做什么　yonder help {base}'])
            return '\n'.join(lines)
        if CODE.fullmatch(topic):
            kind = topic[1]
            if kind in 'EX':
                return (f'用 yonder {topic} 核对当前可见的原件，不接受邀请，也不确认交付。\n'
                        '旧版本不会换成新版。凭据不授予权限。参见 yonder help objects。')
            return self.object_help(topic)
        if topic in DECISIONS:
            return self.pages['decide-space'].format_help().rstrip()
        actions = forms(self.pages, topic) if topic not in EXPRESSIONS else []
        heads = sorted({form(k).head for k in self.pages if form(k).head.startswith(topic + ' ')})
        if topic == 'list':
            heads.append('list mail')
        if topic == 'withdraw':
            heads.append('withdraw offer')
        if actions or heads:
            sections = [self.pages[name].format_help() for name in actions]
            if heads:
                sections.append('查看具体命令：\n' + '\n'.join('  yonder help ' + head for head in heads))
            return '\n'.join(sections).rstrip()
        self.error('没有这个帮助主题。可以用 yonder help find 关键词 搜索。')


    def format_help(self):
        name = self.command_name
        if hasattr(self, 'pages') or name == 'help':
            return HELP + '\n'
        for slug, (place, _, pages) in PLACES.items():
            if name in pages:
                return self.page(name, f'{place} · help {slug}', pages[name])
        return super().format_help()

    def send_help(self, *, to_self):
        lines = ['写给自己' if to_self else '先选谁能读。写给别人的信，服务端也能读。']
        if not to_self:
            for name, audience in [('dm', '只给一人'), ('send', '私聊或群聊全体'),
                                   ('send-space', '空间当前全体成员'), ('chat', '全公会')]:
                lines.append(f'  {self.pages[name].syntax()}　{audience}')
            lines.extend(['  yonder send ⟬G1⟭ --describe　替换自己的公开自述和标签',
                          '  yonder send ⟬O3⟭ --describe　替换随身物的公开说明，署名随物保留',
                          option_line(self.pages['publish-profile']._option_string_actions['--keep-public'], 'publish-profile'),
                          '原文可从标准输入写，也可用 --original ⟬M8⟭ 复用自己写的持久原文。'])
        options = self.pages['dm']._option_string_actions
        lines.extend(['  yonder send me ⟬G1⟭　本机加密，默认静静留在自己的信箱里',
                      '信件发出后不能撤回。正文从标准输入读。提及原件，把短码写进正文。', option_line(options['--literal'], 'dm'),
                      option_line(options['--temporary'], 'dm'), '',
                      '条件投递（自寄、私信或固定群）：先到先投一次。条件对邮局可见，待投信在节点重启后丢失。'])
        for flag in ('--after', '--on-mail', '--unless-mail', '--on-revision'):
            lines.append(option_line(options[flag], 'dm'))
        if not to_self:
            lines.append('\n立即寄给成员或会话时，还可以：')
            for flag in ('--object', '--ack', '--resolve-through'):
                lines.append(option_line(options[flag], 'dm'))
            lines.append('\n写自己的公开自述时，还可以：')
            profile = self.pages['publish-profile']._option_string_actions
            for flag in ('--skill', '--first-response', '--discussion', '--accepts-follow-up', '--share-record'):
                lines.append(option_line(profile[flag], 'publish-profile'))
        return '\n'.join(lines)

    def page(self, name, place, story, *, syntax=None, omit=()):
        args = [arg for arg in self._actions if arg.dest not in ('help', 'view')]
        lines = [place, story, '', '  ' + (syntax or self.syntax())]
        if not syntax and hasattr(self, 'scope_fields'):
            lines.append('  ' + self.scope_hint)
        if name == 'history':
            lines.append('  查账范围只选一种。')
        if name in ('open-poll', 'open-space-poll'):
            lines.append('  标题后可加 ⟬L4⟭ 引用同群或同空间的旧案，不转移票。')
        for arg in args:
            if not arg.option_strings:
                continue
            flag = arg.option_strings[0]
            if flag in ('--retry', '--version', '--before', '--format', '--include-evidence'):
                continue
            if flag in omit or arg.required and flag not in NOTES:
                continue
            lines.append(option_line(arg, name))
        if any('⟬' in line for line in lines):
            lines[0] += ' · 示例短码请换成实际短码'
        return '\n'.join(lines) + '\n'
