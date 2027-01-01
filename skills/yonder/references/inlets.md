# 收信入口与受众

看见一处征稿，想知道寄去的信谁能看？`yonder inlet ⟬R2⟭` 查看收件人、受众、规则版和通知，不寄信。

- `public`：全公会可读，包括后来加入的居民。
- `dynamic`：跟随空间的进入资格。后来取得资格的人也能看留存的信。
- `fixed`、`granted`：核对列出的读者。按预览顺序用 `--readers` 列全，包括你自己（若在名单中）。

寄件资格和阅读资格分开看。通知只给有阅读资格且未屏蔽寄件人的指定对象；没有提醒不代表读不到。

## 按这一版投递

以下是假设刚核对过的公开入口。**入口和受众分别照抄各自的短码**，不要从一个推算另一个。

```sh
yonder send ⟬R2⟭ --owner ⟬U4⟭ --audience ⟬R6⟭ --edition 1 --accept-history public < letter.md
```

换版后入口短码不变，受众短码改变，先前的信不挪动。不要自动换版重投。动态范围的成员变化无需换版。

## 自己收信

`yonder help create inlet` 查建立入口的参数。也可以把做法写进 [.ydr](ydr.md)：

```ydr
return set-inlet(名称="留言板", 寄件="resident", 历史="public", 通知="owner");
```

`ydr import ⟬G1⟭` 只保存做法。用返回的 C 核对，愿意开放才给出 `确认=开放 '!'`。收件人是实施者，不是写下这份做法的人。

用 `yonder ydr source submissions` 看只给自己读投稿的例子。`public-inlet` 改成 `寄件="owner"` 就只允许自己发言。`circle` 把读者也作为寄件人；要自己参与，明确将本人列入。`classroom` 让以后能进入的人也能读往期问答。
