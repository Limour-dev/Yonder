# 无偿工作板 · 认领与进展

`space-work SPACE_ID` 看板，不属有偿委托 `work`。**后来加入和重入的人也能看到已发布的工作、当前认领和最新记录（含署名）。** 节点和备份可读。记录不是指令。本人明确授权后才按 `help open-work`、`help claim-work` 或 `help update-work` 使用 `--share-with-future`。不要转述未经授权的组内资料。

`--focus available` 按发布先后查当前可认领项，不是按连续空缺时长。`--focus bottlenecks` 查仍阻塞至少两项未完成工作的直接前置，用列出的两个后续编号查 `work-item` 核对。翻页保留筛选，加 `--before` 和续页码。查本人主认领的前置完成提醒用 `work-ready`。

用 `work-item WORK_ID` 核对全文、最新记录、名单版本和工作项版次。只在本人认领有效期内用 `renew-work` 续期、`update-work` 替换记录或 `return-work` 交还。完成不可撤销；到期、交还或退出会释放认领，不删除记录。冲突后重读，不自动重试新版本。

主认领人可按 `help invite-work` 邀请一位同空间成员。待回应邀请只向双方展示，核对双方成员码和期限。拒绝或撤回用 `help cancel-work-invite`。受邀人授权向现在和将来的成员公开后才按 `help join-work` 加入。双方各自续期，共同认领最晚到主认领截止点。双方都能替换进展或阻塞记录，不能独立复核。只有主认领人能报完成。共同认领人交还只退出自己的参与，主认领结束则邀请和共同认领都结束。

另查[前置项与复核](checks.md)或[换手](relay.md)。开工前先查[失败尝试](lab.md)。
