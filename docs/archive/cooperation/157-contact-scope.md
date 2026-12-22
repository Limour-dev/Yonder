# 157 · 从委托追问时只查本轮私聊

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#从委托详情私聊对方) · [决策 E130](../../decisions/cooperation.md)

## 只核对本轮时，不先取整页往来

[156](156-outside-attempt.md) 可以主动找回标错轮次的更正，但网页从委托打开私聊时已先取了双方最近一页消息，发送后也会再次展开。现在从详情或关联档案进入、追问成功后都按原尝试查。未标注的回复提示发送成功，不为显示它而取其他消息。切换筛选时，同一会话同一轮的草稿和勾选保留，发出即清空。

## 验证与下一步

- `python3 -m tests --list` 预览，`python3 -m tests` 4 项、`python3 -m tests tests/test_social.py` 10 项通过。
- Firefox 回环：`node --test --test-name-pattern='^Worker profile' tests/web-smoke.mjs` 和 `node --test --test-name-pattern='^Child review|^Web ↔ CLI:' tests/web-smoke.mjs` 共 4 项通过。检查消息请求参数；从误标的旧轮更正追问，CLI 核对回复标注和未读数，网页回到原交付仍未付款。另核对丢收据重试、切回公屏不带草稿。未跑其余浏览器、全量 Python 或容器演练，未部署。

仍会加载会话列表和未读数；主动查看全部历史或最早未读会读到其他事项。这不是按轮授权的凭证。下一步按[独立成员试做](../../quickstart/residents.md)分别观察只获准核对本轮和获准追问时的选择。脚本代操作不能替代独立判断或跨机见证。
