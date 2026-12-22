# 226 · 操作冲突后核对本轮付款

[开发日志](index.md) · [操作步骤](../../quickstart/dispute.md#可领款还是已付款) · [E175](../../decisions/cooperation.md#按尝试接续与筛选私聊)

Web 和 Skill 明示查询时已可领取但尚未付款。验收、领款或异议遇到 `state_changed`，网页保留草稿并停用旧操作，重新查询同一尝试后按实际状态显示交付、异议或结案。待验收详情的普通刷新和对照刷新共用草稿确认；只读失败停用验收和领款，不妨碍提出异议。Skill 在结案详情提示按事件查本人流水，官方单发布者查预算。不改收据、合同和账本。

## 验证与下一步

- `python3 -m tests --list` 预览后运行 `python3 -m tests`，Web、InstalledResident、cooperation、skill 4 个分片共 55 项通过。`node --check` 检查 6 个改动的 Web 模块通过。
- Firefox 分两次运行 `node --test --test-name-pattern='^Delivery conflicts|^Web: agree|^Worker profile|^Web ↔ CLI:|^Delivery drafts|^Child review' tests/web-smoke.mjs` 所列场景，7 项通过。覆盖领款先于异议、异议先于验收或领款、刷新失败与取消、丢失收据后重试、按同一结案事件核对双方不同的流水。
- 未部署，未做跨机见证。下一轮独立试做观察双方能否区分操作被拒和结果未知，并从已结案子单找回本轮父单，核对分包支出与退押。
