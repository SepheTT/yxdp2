# 院内 API_BASE 与 TLS 一页纸（运维向）

> 适用：院内离线部署（`docker-compose.prod.yml` + 平台内置 nginx）。
> 配套：`docs/hospital-offline-deployment-runbook-2026-06-09.md` §5（hospital.env）、§7（预期状态）。

## 1. 平台内置 nginx 负责什么

代码事实（`infra/nginx/conf.d/default.conf`、`docker-compose.prod.yml:449-462`）：

- 只监听 **80 端口**（`listen 80;`，compose 映射 `"80:80"`），`server_name _`（接受任意 Host）。
- **没有任何 TLS 配置**：不监听 443、不配证书、不做 https 跳转。
- 路由：`/api/` → backend（容器 `backend:8000`）、`/health` → backend、其余 `/` → frontend（容器 `frontend:3000`）。
- 透传 `X-Forwarded-For` 等头；`X-Forwarded-Proto` 仅保留前置反代明确传入的单值
  `https`，否则回退为当前连接协议，便于前置反代叠加且不把普通 HTTP 请求误判为 HTTPS。

它解决的是"容器编排内部的统一入口"，不解决 HTTPS。

## 2. 院内前置反代负责什么

HTTPS / 证书 / 域名解析**完全由院内前置反代**（医院自己的 nginx / F5 / 应用网关）负责：

- 在前置层终止 TLS，然后以 **HTTP** 转发到平台服务器的 80 端口（平台内置 nginx）。
- 域名解析（院内 DNS 把 `medai.hospital.local` 之类指到前置反代或平台服务器）也在院方侧。
- 平台侧不需要为 HTTPS 改任何容器配置。

## 3. DOMAIN_NAME 与 server_name 的关系

- `DOMAIN_NAME` 是 `hospital.env` 必填项（`scripts/deploy.sh:150` 强校验、
  `scripts/hospital-offline-check-env.sh:73`），值为院内访问 IP 或域名。
- 它用于**部署侧展示与派生**（runbook 的预期状态 `http://<DOMAIN_NAME>/`、
  `scripts/healthcheck.sh:246` 的 env 必填项存在性检查清单等），**不会**被写进内置 nginx 的
  `server_name`——后者固定为 `_`，改 `DOMAIN_NAME` 不需要重配 nginx。

## 4. 调用方 API_BASE 如何确定

```
API_BASE = http(s)://<院内访问地址>/api/v1
```

- `<院内访问地址>` = 调用方实际访问到平台的地址（直连平台服务器则是
  `http://<DOMAIN_NAME>`；经前置反代则是反代对外地址）。
- external API 路径与 `external_skill_id`（如 `chart_qc_0519.v1`、`chart_qc_0603.v1`）
  **不随部署地址变化**，换医院/换域名只换 base。
- Web 前端不需要单独配置 API 地址：生产镜像默认
  `NEXT_PUBLIC_API_BASE_URL=/api/v1`（相对路径，`frontend/Dockerfile:16-17`、
  `docker-compose.prod.yml:338`），浏览器自动使用当前访问 origin。

**验收句：base URL 不会"自动变成院内地址"——它由院内实际部署地址和前置反代配置决定；
调用方只需要知道 `http(s)://<院内地址>/api/v1`，不需要知道任何内部容器端口（8000/3000 均不对外）。**

## 5. http 还是 https

| 场景 | 选择 |
|---|---|
| 封闭内网、医院无强制加密要求 | 直接 `http://<DOMAIN_NAME>/api/v1`，零额外配置 |
| 医院要求 HTTPS（等保/院内规范） | 前置反代终止 TLS，调用方用 `https://<反代地址>/api/v1`，反代以 HTTP 回源平台 80 |

平台侧两种场景配置完全相同。

## 6. 证书来源（三种）

1. **院内 CA 签发**：医院内部 CA 给前置反代签证书，调用方机器信任院内 CA（医院已有体系时首选）。
2. **自签证书**：前置反代用自签证书，调用方需显式信任该证书（或在受控脚本里固定指纹）；只适合调用方可控且数量少的场景。
3. **前置网关统一终止**：医院已有统一应用网关/F5 托管证书，平台只作为网关的一个 HTTP upstream（平台完全无感）。

## 7. 若医院要求 HTTPS，运维需要提供什么

- 一个前置反代（或现有网关上的一条转发规则）：监听 443，证书 + 私钥，转发到平台服务器 80。
- 院内 DNS：把对外域名指向前置反代。
- 转发时保留 `Host` 并明确设置 `X-Forwarded-Proto: https`（平台内置 nginx 会保留该
  `https` 标记；未携带标记的 HTTP 请求仍按 HTTP 处理）。
- 平台 80 端口应只允许前置反代访问；不要把可由任意客户端自定义转发头的入口直接暴露到不可信网络。
- 通知调用方新的 base：`https://<域名>/api/v1`；`Authorization: Bearer <token>` 与
  `external_skill_id` 均不变。
- 平台侧无须改动；改完后照常跑 `./verify.sh`（其本机检查走 `http://127.0.0.1/health`，
  与前置反代无关，见 `scripts/hospital-offline-verify.sh`）。
