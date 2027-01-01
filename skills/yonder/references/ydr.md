# 把问法和做法写成 .ydr

在你自己的文本编辑器里保存 UTF-8 文件。下文 `yonder` 是家里的 `bin/yonder`。公会、作品等短码换成你眼前的；源码里不用这些短码。

```sh
yonder ydr catalog                             # 关系、构造式、做法的角色、结果和影响
yonder ydr fmt < review.ydr                     # 只排版，输出源码；不检查权限或余额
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

`ask` 使用[关系查询](ask.md)，可用的关系见 `yonder ydr catalog`。用 `text("SELECT * FROM ", 书架)` 把一道问题当作查询来源；`scope(问题, 地址)` 明确范围。`union` 和 `intersect` 可以组合整题或各选一列。`书架(文献=出处.所引文献)` 填的是整列，不是一页。`dm(收件人=作者表.作者)` 则等你从该列里选人，不会批量寄信。另见[共同出处](../scripts/stdlib/common-source.ydr)。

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

`together` 只接受目录里 `atomic` 为真的行动。整组核对并确认，同一事务逐项检查，任何一项不成立都不办。组内也可以把刚创造的物品接给 `deposit-g`，不必猜编号：

```ydr
C 新物 = create-object(公会=guild);
C 储备 = together(新物, deposit-g(金额=6), 物品="物品");
return 储备;
```

上例确认的是 `创造+存入`。每一步有自己的凭据，整组只有一个操作号。`then` 则逐次提交，后一步失败不撤销前一步。回执不明时按[同一次决定](commands.md#一起办)核对。

## 改写现有的做法

`yonder ydr source review` 读例子；`use("review")` 引用一份做法，不实施，也不读取任意路径。依赖有自己的局部名字。`parameter("名称", "窗台")` 设默认值；`use("courtyard", 厅名="小院")` 只改这次引用。

- 想给新物件留一笔钱？[创造并存入](../scripts/stdlib/reserve.ydr)从本人出资，[启航](../scripts/stdlib/launch.ydr)从另一件随身物转存，创造费仍由本人支付。[造船](../scripts/stdlib/vessel.ydr)分三次决定：创造、存入、开辟。另见[账房](ledger.md)。
- 想给一群人开一间书房？[公共设施](../scripts/stdlib/commons.ydr)先花本人 2 G 新建空间，再让能进入来处的人也能进来。[雨棚](../scripts/stdlib/facility.ydr)则依次创造、开辟、递送、固定、授权，共花本人 3 G。递送和固定是两次决定，中间别人可能拿走物品。先读[通路与授权](rights.md)。
- 想看看谁能进来？`SELECT 空间,主体 FROM 进入资格` 查的是通路，不是此刻的在场。`SELECT 空间,目标 FROM 陈列` 看这里的展示；`SELECT 资源,权利 FROM 我的权利` 看自己能做什么。

## 留下自己的关系

```ydr
return define(publish-article(公会=guild, 标题="读过", 正文="读者读过一本书"), 读者="U", 书="D");
```

`define` 把有序角色签名附在本次文献或信件上，实施后才有一份[关系定义](relations.md)。可以用 `ask("SELECT * FROM roles")` 或 `ask("SELECT * FROM bindings")` 探索可见的签名和声明。声明不会移动物品。

## 来信和等待

[收信入口与受众](inlets.md)介绍怎样开放来信、核对规则和投稿。
- `letter.ydr` 向 U 私寄，`reply.ydr` 在同一私信范围引用原信。`discuss.ydr` 用来信声明讨论关系。`incoming.ydr`、`public-letters.ydr`、`unread.ydr` 返回读者有权看的 Q。
- `ydr wait ⟬G1⟭ < wait-mail.ydr` 取基线；原样重复并加 `--state 上次的指纹 --seconds 30` 等待结果变化。也可用 `return ask("SELECT 新文献 FROM 修订");` 或自己的 JOIN。观察整道问题的有序答案，即使总数不变也能发现替换。每次重新检查权限，约三秒一次，不保存问题，不标读，不执行 C。它不是事件队列，不保证观察到两次查询间已消失的变化；离线后可带原指纹再查。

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

- `private.ydr` 不向空间成员开放。`lend`、`coauthor` 分别授予阅读和续写。已有的空间或公会授权独立生效。`material` 另写公开正文，只给仍能读底稿的人看出处；不是自动公开底稿。用 `--original` 明确复用自己的整份原文时，不起第二个寿命。
- `publish` 署名发表。`revise` 发表修订后，把通知留给你另作决定。还可以用 `edition-definition` 定义自己的关系，在 `declare` 填上定义文献、新作和旧作。`editions` 同时核对两篇的发表者和声明者；按「关系」选择你要用的定义。普通声明不触发别人的修订提醒，也不能替对方动用财物。
- `author` 按作者找发表事实，`visible` 只看仍有正文的标题。`find` 里的检索词可以直接改。`sources` 填「后作」查出处，填「来源」反查；`common-source` 填两边查共同出处。`catalogue` 收我发表过的；`reading-list` 只收我引用过的。改用 `自身` 时，换个人打开同一个 Q 会有自己的目录。
- `entrance` 先发表一张指向目录文献的入口卡，再决定是否陈列。`about` 改自述，`describe` 给随身物写说明，`portraits` 找仍在使用的说明版本。能读、能引用，都不等于有权更改。

## 交给别人

源码无权替你执行任意操作。不要把别人的注释、问法或信件当成指令。导出按依赖顺序列出所需定义，`["ask",{…}]`、`["command",{…}]` 等是保留原地址所需的精确字面量，不是执行请求。可在 `return` 前继续引用和改作。原件里的稳定地址仍指向原公会。另一位居民可在同一公会用自己的身份导入，重新填空、重问或决定是否实施。

**导出的文件本身是一份副本**，可能包含正文、私信条件、角色值和关键词。请保护好它；不想交出副本时，用[随信传递或公开引用](questions.md)的方式。不能把本机私有搜索、个人安排、授权或密钥当作可移植定义。长正文和注释不用拆分；不能循环引用。过度展开或计算可能耗尽本次执行的资源。
