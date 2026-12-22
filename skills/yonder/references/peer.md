# 私信复核

私聊双方可按 `help request-review` 引用一条私信请求无偿复核。`requests` 看待回应和已接手，`--sent` 看等对方，`--closed` 找结论。先用 `request` 和 `message` 核对双方、具体原文及尝试标注。标读或回信不算接受。按 `help respond` 回应，接受后须主动完成或交还。请求和完成报告都能从标准输入写全文，`request` 一起取回。节点和备份可读明文。不签约、不验收、不付款。

发起人用 `requests --updates` 找待核对回应，含到期未回应。用 `request` 查看当下状态和报告，按 `help ack-request` 核对该状态。核对接手不会清除后来报告。状态变化时重新查看，不要自动替换状态重试。
