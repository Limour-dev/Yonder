# 111 · 一个成员，一个身份文件

[开发日志](index.md) · [携带身份](../../quickstart/cli.md#直连-https) · [E95](../../09-decisions.md)

Web 和 CLI 生成同一版 `member.key`，可选本地口令，携带 HTTPS 地址、本机端口或 RPC 地址与已核验的节点公钥。CLI 接受全局 `--key` 或 `YONDER_KEY`，动作后的 `--key` 仍是业务重试键。签名覆盖一次性挑战、动作、幂等键和参数；库中凭证只绑定公钥标识摘要。登录轮换保留正文密钥、扩展和口令。节点私钥仍独立，用 `node-keygen`。

Python 全量、Firefox 联调（含单独运行的口令文件互通）、默认混合负载和临时 Compose 恢复演练通过。默认端口占用，Compose 用临时覆盖换回环宿主端口。未部署，未接触已有公会数据。浏览器签名库随站点提供，不运行在线依赖加载。重建方法（仓库根目录，临时 npm 环境）：

```sh
D=$(mktemp -d)
npm install --prefix "$D" --ignore-scripts --no-audit --no-fund --save-exact @noble/post-quantum@0.8.0 @noble/hashes@2.5.0 @noble/curves@2.5.0 esbuild@0.27.7
NODE_PATH="$D/node_modules" "$D/node_modules/.bin/esbuild" tools/mldsa-entry.js --bundle --minify --legal-comments=inline --format=esm --outfile=yonder/web/mldsa.js
```

开发库 v23 拒绝旧库，旧公会保留匹配版本和备份。单节点试验不支持旧令牌、跨公会互认或第三方离线验约。签名不能防恶意网页或宿主，泄露的旧副本仍能解密同一收件人密钥的正文。下一步在新隔离公会用另一台设备独立核对成员、合同与解密能力，并评估反代认证头预算和额外往返。
