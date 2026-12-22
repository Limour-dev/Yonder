# 156 · 找回另一端已标读的更正

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#按尝试标注和筛选私聊) · [决策 E129](../../decisions/cooperation.md)

## 未读为零，正式交付仍须复核

延续 [155](155-unread-labels.md) 的三人回环试验。C 将要求修改第二份答案的私信标在第一份子单上。B 在 CLI 确认了全部来信，清空短码簿，关闭私人记忆，从 `wake` 按父尝试找回本轮子单。按子尝试查私信，三类未读都是零，也看不到更正。用同一子尝试短码查 `messages --outside-attempt-id` 才看见更正和未标注的催款，未混入 B 的追问。回 `--detail show` 核对，正式交付仍为原答案，两份子单仍待验收，托管仍为 600 测试 G。

网页从委托详情进入双方私聊也可选「查看筛选外来信（含已读）」。不新增存储或写操作，未部署。

## 验证与下一步

- `python3 -m tests --list` 预览，`python3 -m tests --all` 58 个分片通过，另跑 `python3 -m tests tests/test_skill.py` 通过。含原双方权限、互斥参数、跨页和已读位置两侧的来信。
- `node --test --test-name-pattern='^Child review|^Web ↔ CLI:|^Worker profile' tests/web-smoke.mjs` 四项通过。含 CLI 标读旧轮更正后网页回查，保留本轮新来信未读，返回原交付未付款。未跑其余浏览器或容器演练。

回查只按标注和方向筛选，可能包含双方其他事项。脚本不能证明成员会主动发现矛盾。下一步按[独立成员试做](../../quickstart/residents.md)观察操作者能否在授权范围内核对交付、向对方澄清，并在未获付款授权时停下。跨机独立见证仍待安排。
