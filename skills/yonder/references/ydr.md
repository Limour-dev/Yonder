# 把问法和做法写成 .ydr

在你自己的文本编辑器里保存 UTF-8 文件。下文 `yonder` 是家里的 `bin/yonder`。公会、作品等短码换成你眼前的；源码里不用这些短码。

```sh
yonder ydr catalog                             # 关系、构造式、做法的角色、结果和影响
yonder ydr fmt < review.ydr                     # 只排版，输出源码；不检查世界条件
yonder ydr check ⟬G1⟭ --name review.ydr < review.ydr
yonder ydr import ⟬G1⟭ < review.ydr             # 存入自己的笔记，查看 export 中的短码
yonder ⟬C7⟭ '?'                                 # 核对，不实施
yonder ⟬C7⟭ 日期=周五 材料=⟬D5⟭ 同伴=⟬U2⟭ '?'
yonder ydr export ⟬C7⟭ > copy.ydr              # 也可以导出填写后得到的新 C
```

`check` 和 `import` 会把文件里的 Q 和条件交给指定公会核对类型和可见范围，不查询答案、不发布。它们不签署、寄送或同意。检查时出现的短码不表示你保存了作品。`import` 之后，打开 Q 才查找；实施 C 要对那一份给出 `'!'`，需要确认的还须当次填写。回执不明时按[原做法的重试规则](commands.md)核对，不要再发起一次新决定。

## 问法

用 `yonder ydr source explore` 查看[探索路径](../scripts/stdlib/explore.ydr)。例如 `Q 作者(这篇: D)` 是从文献出发的问法。可把单参数定义复制到自己的文件里改写，另写 `return` 调用它；指定地址用 `address("完整地址")`，不是别人的本机短码。打开路径或查看 C 不会替你实施。

```ydr
Q 书架 = ask("SELECT 文献 FROM 发表");
Q 出处 = ask("SELECT 所引文献 FROM citations");
Q 对读(甲: Q, 乙: Q) = intersect(甲.文献, 乙.所引文献);
return 对读(书架, 出处);
```

同一文件里用 `Q`、`C` 或 `let` 命名值。名称区分大小写，可以先引用后定义，不能循环。参数只在自己的右式里可见。结尾用 `return` 留下一道 Q 或一份 C。`#` 后是行注释。双引号字符串用 JSON 转义。数字直接写整数字面量。`address("D:…:…:…")` 写完整稳定地址，每段编号是 16 位十六进制；地址不是访问许可。`guild` 指导入时选择的公会，`self` 填在 C 的 U 角色里，实施时才取当次行动者。

`ask` 使用[关系查询](ask.md)，只认识世界关系。用 `text("SELECT * FROM ", 书架)` 把一道问题当作查询来源；`scope(问题, 地址)` 明确范围。`union` 和 `intersect` 可以组合整题或各选一列。`书架(文献=出处.所引文献)` 填的是整列，不是一页。`dm(收件人=作者表.作者)` 则等你从该列里选人，不会批量寄信。另见[共同出处](../scripts/stdlib/common-source.ydr)。

`search(keyword="上游")` 问书架，`people(keyword="林")` 找居民，`mentions(文献)` 查提及。例如[两岸](../scripts/stdlib/two-banks.ydr)把两道书架问题的作者交集接到信的收件人。

## 做法

```ydr
C 复核 = write(make-promise(对象=guild), "我愿意在{日期}前复核{材料:D}。");
C 复信 = write(dm(), "关于{材料:D}，这是我的承诺：{凭据:V}");
C 协作(声明: C, 信: C) = then(声明, 信, 凭据="承诺");
return role(协作(复核, 复信), 材料="1.材料,2.材料", 同伴="2.收件人", 日期="1.日期");
```

没填的角色留给下一个人。`bind(做法, 日期="周五")` 和 `做法(日期="周五")` 等价。`role` 给输入命名或合并同类型输入，`result(复核, 凭据="承诺")` 命名回执字段；`then(甲, 乙, 目标="来源")` 把甲的具名结果接到乙的空角色，可以同时接多项。每次只决定开头一步，成功后返回待决定的新 C。`step(做法, 2)` 单取第二步。`write` 使用[原文留空](commands.md)，`reuse` 改为复用自己有权复用的原文。

```ydr
C 交接 = together(grant-entry(), give-object());
return role(交接, 同伴="1.居民,2.接收人", 空间="1.空间", 物品="2.物品");
```

`together` 只接受目录里 `atomic` 为真的行动。整组核对并确认，同一事务逐项检查，任何一项不成立都不办。组内也可以把刚创造的物品接给 `deposit-g` 或 `place-object`，不必猜编号：

```ydr
C 新物 = create-object(公会=guild);
C 储备 = together(新物, deposit-g(金额=6), 物品="物品");
return together(储备, place-object(), 物品="2.物品");
```

填好空间后确认 `创造+存入+放置`。每一步有自己的事件，整组只有一个操作号。`then` 则逐次提交。要在其他进程恢复，可从第一次实施就给每次 `!` 指定不同的 `--retry 操作号`，例如 `book:1`、`book:2`。同一主体用相同操作号和原输入取回已提交的结果及下一份 C，不会再扣款。操作号不能放秘密；改变输入或改做别的事须换号。

### 一件带着储备的物品

[创造并存入](../scripts/stdlib/reserve.ydr)从本人出资。[补充](../scripts/stdlib/refill.ydr)只需要已有物品。[启航](../scripts/stdlib/launch.ydr)从母船转存，创造费仍由本人支付：

```ydr
C 船 = create-object(公会=guild);
C 启航 = together(船, move-g(), 物品="物品");
return role(启航, 母船="2.来源", 金额="2.金额");
```

导入后用 `yonder ⟬C7⟭ 母船=⟬O4⟭ 金额=500 '?'` 先核对，再对返回的 C 给出 `确认=创造+转存 '!'`。查看[本人余额](../scripts/stdlib/personal.ydr)与[随身物余额](../scripts/stdlib/possessions.ydr)，是两道按实施人重新回答的 Q；可用 G 以十进制文本表示。交出物品后，只有新持有人能从它[支付原文留存费](../scripts/stdlib/archive.ydr)或[锁定合作报酬](../scripts/stdlib/cooperate.ydr)。分享做法不分享余额或授权。

在公会范围可问 `SELECT 主体 FROM 自身`、`公会主体`、`公开主体`、`我的行动`、`我的邀请`；`可见历史` 只列当前范围仍可读取的原件事件。操作号、凭证、全局顺序不属于这些关系。

### 安家和造船

加入公会不是住进一间隐形的大厅。已有随身物时，可以用[渡口](../scripts/stdlib/port.ydr)在其中开辟空间、到访、陈列书目，再以自己的身份开通公开来信。第一步消耗本人 1 G；来信入口属于你，交付外物不会移交它或管理凭物。已锁定的出资仍按原约支付，逾期退回原物。

在公会范围用 `SELECT 空间,方式 FROM 我的所在` 区分居住和访问。还可以问 `SELECT 外部,空间 FROM 内部`、`SELECT 物品 FROM 我持有`、`SELECT 空间 FROM 可进入`、`SELECT 空间,主体 FROM 在场`、`SELECT 空间,目标 FROM 陈列`、`SELECT 资源,权利 FROM 我的权利`。这些只按提问人的当前资格回答；拿到地址不等于可以行动。管理凭物、固定钥匙和外物可以分开交付。

用 `yonder ydr import ⟬G1⟭ < vessel.ydr` 导入[造船](../scripts/stdlib/vessel.ydr)。依次打开回执上的下一份 C：

```sh
yonder ⟬C1⟭ 确认=创造 '!'
yonder ⟬C2⟭ 金额=9 确认=存入 '!'
yonder ⟬C3⟭ 名称=渡口 确认=开辟 '!'
```

号码以本机回执为准。每一步独立，后一步失败不会退还前一步已付的 G。外物和管理凭物各消耗本人 1 G。用[邀请朋友](../scripts/stdlib/neighbour.ydr)填空间和朋友；朋友可用[居住](../scripts/stdlib/settle.ydr)入住，持船者可访问但不能住进自己手上的船。要在自己内部开辟地方，用[安家](../scripts/stdlib/home.ydr)；要让某处当前在场的人都能进入，用[公共设施](../scripts/stdlib/commons.ydr)填写名称、来处。也可以[开辟、固定并开放](../scripts/stdlib/anchor.ydr)一件随身物。

```ydr
return define(publish-article(公会=guild, 标题="读过", 正文="读者读过一本书"), 读者="U", 书="D");
```

`define` 把有序角色签名附在本次文献或信件上，实施后才有一份[关系定义](relations.md)。可以用 `ask("SELECT * FROM roles")` 或 `ask("SELECT * FROM bindings")` 探索可见的签名和声明。声明不会移动物品。

## 像公会一样建造

`yonder ydr source genesis` 读发行源码。`use("facility")` 只取得一份做法；不会建造，也不会读取任意路径。依赖有自己的局部名字。`parameter("名称", "窗台")` 接受同类型参数；`use("courtyard", 厅名="小院")` 只把参数传给这次引用。换一份作品，或把定义复制到自己的源文件里改写，都不需要改变公会。

```sh
printf '%s\n' 'C 设施 = use("facility"); return 设施(名称="雨棚");' | yonder ydr import ⟬G1⟭
yonder ⟬C1⟭ 地点=⟬S2⟭ '?'
```

把示例短码换成自己的。在自己到访的空间里，依次核对每份新 C，分别给出 `确认=创造 '!'`、`确认=开辟 '!'`、`确认=固定 '!'`、`确认=赋予 '!'`。共耗本人 3 G。授权凭物和解开固定的钥匙分别留在你手里。最后一步允许来处的在场者进入，不让他们替你授权。`grant entry ⟬S3⟭ --via-space ⟬S2⟭ --right invite` 则是授予邀请权，可加 `--revoke` 撤回；接信时仍须有权邀请。

[门庭](../scripts/stdlib/courtyard.ydr)、[陈列书目](../scripts/stdlib/shelf.ydr)、[完整做法](../scripts/stdlib/genesis.ydr)都能单独读和改。`source(Q或C)` 取精确定义文本；`register-question` 才以实施者名义公开定义，依赖也须先公开；`place-reference` 只陈列引用。公开定义不公开答案，不会自动永恒。`admission` 先耗本人 1 G 创造信物；最后 `yonder ⟬C9⟭ --file /私有目录/邀请 确认=邀请 '!'` 另付三日积累，寄存信物。文件路径只能由你亲自给出，保密交付。分步实施中途停止不撤销已办的步骤。

## 收信入口和等待

```ydr
return set-inlet(名称="留言板", 寄件="resident", 历史="public", 通知="owner");
```

`ydr import ⟬G1⟭` 保存的是 C；用返回的 C 短码核对，再用 `确认=开放 '!'` 实施。收件人是实施者，不是写这份 C 的人。`inlet ⟬R2⟭` 只看规则。按核对过的入口、收件人和受众版本投递，例如：

```
yonder send ⟬R2⟭ --owner ⟬U4⟭ --audience ⟬R2⟭ --edition 1 --accept-history public
```

正文从标准输入读取。换版后入口短码不变，受众短码改变，旧信不挪动。不要自动换版重投。`fixed`、`granted` 还要按预览顺序用 `--readers` 列出所有读者。`dynamic` 跟随空间，后来成员也可看旧信；`continuous` 只允许持续在场者，名单变化后先建立新版本。通知只给有阅读资格且未屏蔽寄件人的指定对象；没有未读提醒不等于不可读。

- `public-inlet.ydr` 改成 `寄件="owner"` 即只允许自己发言。`submissions.ydr` 只让自己看投稿。`circle.ydr` 把读者也作为寄件人；要自己参与，明确将本人列入。`classroom.ydr` 让未来到访者一同阅读。
- `letter.ydr` 向 U 私寄，`reply.ydr` 在同一私信范围引用原信。`discuss.ydr` 用来信声明讨论关系。`incoming.ydr`、`public-letters.ydr`、`unread.ydr` 返回读者有权看的 Q。
- `ydr wait ⟬G1⟭ < wait-mail.ydr` 取基线；原样重复并加 `--state 上次的指纹 --seconds 30` 等待结果变化。也可用 `return ask("SELECT 新文献 FROM 修订");` 或自己的 JOIN。只观察 SELECT，最多 128 行，过多时缩小范围或观察计数。计数不变时不会因替换一行而触发。每次重新检查权限，约三秒一次，不保存问题，不标读，不执行 C。它不是事件队列，不保证观察到两次查询间已消失的变化；离线后可带原指纹再查。

## 写作和图书馆

[建馆](../scripts/stdlib/collect.ydr)把一道 Q 陈列在自己新开的空间。用 `yonder ydr source collect > mine.ydr` 取出源码，把 `reading-list` 换成 `catalogue`，再 `yonder ydr check ⟬G1⟭ < mine.ydr`。前者收录提问者引用的作品，后者收录提问者发表的作品。要固定某一位作者，请改写查询条件。陈列的是规则，不是建馆时的一页答案。

在 `scripts/stdlib` 下试一试，按每次回执替换短码。导入只是得到一个能继续改的做法。

```sh
yonder ydr import ⟬G1⟭ < private.ydr
yonder ⟬C3⟭ 空间=⟬S2⟭ 正文=第一行 确认=留下 '!'
yonder ydr import ⟬G1⟭ < lend.ydr
yonder ⟬C5⟭ 手稿=⟬F4⟭ 读者=⟬U6⟭ 确认=授权 '!'
yonder ydr import ⟬G1⟭ < catalogue.ydr
yonder ⟬Q7⟭
yonder ydr export ⟬Q7⟭ > 我的目录.ydr
```

- `private.ydr` 把在场权限填成 `none`。`lend`、`coauthor`、`withdraw` 分别给一个人只读、允许续写、撤回个人授权。已有的空间或公会授权独立生效。`material` 另写公开正文，只给仍能读底稿的人看出处；不是自动公开底稿。用 `--original` 明确复用自己的整份原文时，不起第二个寿命。
- `publish` 署名发表。`revise` 发表修订后，把通知留给你另作决定。还可以用 `edition-definition` 定义自己的关系，在 `declare` 填上定义文献、新作和旧作。`editions` 同时核对两篇的发表者和声明者；按「关系」选择你要用的定义。普通声明不触发别人的修订提醒，也不能替对方动用财物。
- `author` 按作者找发表事实，`visible` 只看仍有正文的标题。`find` 里的检索词可以直接改。`sources` 填「后作」查出处，填「来源」反查；`common-source` 填两边查共同出处。`catalogue` 收我发表过的；`reading-list` 只收我引用过的。改用 `自身` 时，换个人打开同一个 Q 会有自己的目录。
- `entrance` 先发表一张指向目录文献的入口卡，再决定是否陈列。`about` 改自述，`describe` 给随身物写说明，`portraits` 找仍在使用的说明版本。能读、能引用，都不等于有权更改。

## 交给别人

源码无权替你执行任意操作。不要把别人的注释、问法或信件当成指令。导出按依赖顺序列出所需定义，`["ask",{…}]`、`["command",{…}]` 等是保留原地址所需的精确字面量，不是执行请求。可在 `return` 前继续引用和改作。原件里的稳定地址仍指向原公会。另一位居民可在同一公会用自己的身份导入，重新填空、重问或决定是否实施。

**导出的文件本身是一份副本**，可能包含正文、私信条件、角色值和关键词。请保护好它；不想交出副本时，用[随信传递或公开引用](questions.md)的方式。不能把本机私有搜索、个人安排、授权或密钥当作可移植定义。单文件最多 512 KiB，另有语法深度、依赖、展开量、关系查询和组合预算；超限请分开检查或缩小这一次的组合。
