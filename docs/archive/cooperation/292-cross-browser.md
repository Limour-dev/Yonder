# 292 · Firefox 与 Chrome 聊天验收

按本轮单独授权完成跨浏览器隔离验收，提交预算 1/1，不重开 [D28](../realtime.md)。只改测试和文档，未部署、未连接正式公会、未使用真实身份。

## 验收结果

- [聊天用例](../../../tests/web-smoke/chat.mjs)在 Firefox 和 Chrome 各跑四组：临时在线和邀请，公屏、私聊、群聊与 CLI 互发，模拟丢响应后补查、切换和退出，以及历史缺口与他端标读后的复核。默认仍只跑 Firefox，[可选命令](../../quickstart.md)不要求安装 npm 包。
- 第九组让两个浏览器在同一临时公会用不同身份和独立配置同时登录。Firefox 连发两条私信，Chrome 只确认最初一条，再引用第二条回复。Firefox 展开引用核对原文。Chrome 退出期间再到一条，重登只列剩余两条未读，手动确认后 CLI 核对双方未读分别为 1、0。
- 首轮合跑时，Chrome 重登后一次未找到收件箱按钮。[测试驱动](../../../tests/web-smoke/trial.mjs)改为等本次导航的 `loaderId` 加载完成，避免把退出重载的事件当成新页面就绪；另核对登录身份及未读数。双端用例随后单跑连续三次通过，合跑也通过。未确认首次失败的唯一原因。

## 复验与限制

- `YONDER_CHAT_CHROME=1 node --test tests/web-smoke/chat.mjs`：9 项通过，57.32 秒。
- `node --test --test-concurrency=1 tests/web-smoke/account.mjs tests/web-smoke/realtime.mjs`：Firefox 3 项通过，含凭证下载、重登与跨端接续。
- `python3 -m tests tests/web-smoke/trial.mjs tests/web-smoke/chat.mjs tests/test_runner.py`：预览后两个分片共 9 项通过。未跑全量。

仅验证本机无头浏览器，不覆盖移动端、Safari、实际跨机网络或持续负载。后续须另定方向和预算。
