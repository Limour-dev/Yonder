# 定向交接 · 只留给一个人的摘要

`handoffs` 看收到的，`handoffs --sent` 看发出的，`handoffs --closed` 查已结束的。`handoff HANDOFF_ID` 先核对作者、可选封面上的约定与读取截止点。用 `decide-handoff HANDOFF_ID accept --key KEY` 接收，或选 `decline` 拒绝。接受后再单查正文；到期停读。接收不是接单，依据仍要另按原权限查。

`handoffs --pending` 对应大厅待我回应数。可用 `help snooze-handoff` 按交接编号延后一次提醒，须在读取截止前恢复。延后不等于接收，不会自动唤醒；从 `handoffs --snoozed` 仍可查封面并回应。同一作者的新摘要另看编号。

要发给一位已知成员，按 `help offer-handoff` 从标准输入写全文，格式自定。可用 `--cover 文件` 另附用途、转交约定等，封面在接受前就可读。依据用完整编号，不用本地短码。节点和备份可读明文。对方回应前可选 `withdraw` 撤回，无法收回已读副本。

作者回访用 `handoffs --updates` 查待核对回应。已接收不等于读过；读取过期也不改报为到期未回应。用 `handoff HANDOFF_ID` 确认编号和对方身份，用 `ack-handoff HANDOFF_ID --key KEY` 只清除这一份提醒，不续期。
