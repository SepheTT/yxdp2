# Ubuntu 服务器上线清单

日期：2026-03-23

适用范围：

- Ubuntu 24.04 LTS / 22.04 LTS
- 单机部署
- 首发生产环境
- 当前仓库部署方案：`docker-compose.prod.yml` + `.env.production`

说明：

- 本文按 Ubuntu 服务器实际执行顺序整理，尽量做到“逐条执行”。
- Docker 安装步骤按 Docker 官方 Ubuntu 安装文档核对。
- 防火墙示例按 Ubuntu 官方 `ufw` 文档整理。

## 0. 以可 sudo 用户登录服务器

```bash
ssh <your-user>@<server-ip>
```

建议先切到一个固定工作目录，例如：

```bash
mkdir -p ~/apps
cd ~/apps
```

## 1. 更新系统并安装基础工具

```bash
sudo apt update
sudo apt install -y ca-certificates curl git python3 python3-venv tar gzip unzip
```

确认版本：

```bash
git --version
python3 --version
curl --version | head -n 1
```

## 2. 安装 Docker Engine 和 Docker Compose Plugin

如果机器以前装过 Ubuntu 自带 Docker 包，先移除冲突包：

```bash
sudo apt remove -y docker.io docker-compose docker-compose-v2 docker-doc podman-docker containerd runc || true
```

添加 Docker 官方仓库：

```bash
sudo apt update
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
```

安装 Docker：

```bash
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

验证 Docker：

```bash
sudo systemctl enable --now docker
sudo systemctl status docker --no-pager
sudo docker run --rm hello-world
sudo docker compose version
```

可选：把当前用户加入 `docker` 组，避免后续每条命令都写 `sudo`：

```bash
sudo usermod -aG docker "$USER"
newgrp docker
docker --version
docker compose version
```

如果 `newgrp docker` 后当前 shell 表现不稳定，退出重新登录一次再继续。

## 3. 基础防火墙配置

如果服务器启用了 `ufw`，建议至少放行 SSH 和 HTTP：

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
```

如果后续要在这台机器上直接终止 HTTPS，再加：

```bash
sudo ufw allow 443/tcp
```

查看状态：

```bash
sudo ufw status verbose
```

注意：

- 当前生产编排默认由 `nginx` 暴露 `80` 端口。
- Docker 官方文档提醒：容器端口映射和主机防火墙存在交互限制。如果后续新增额外对外暴露端口，需要单独复核 Docker 与防火墙规则。

## 4. 检查磁盘和内存

```bash
df -h /
free -h
```

要求至少保留 50GB 可用磁盘。

## 5. 拉代码

把下面两个变量替换成你的真实值：

```bash
export APP_DIR="/opt/medai/yxdp2-deploy"
export REPO_URL="<repo-url>"
export BRANCH="feat/deployment"
```

执行：

```bash
sudo mkdir -p /opt/medai
sudo chown -R "$USER":"$USER" /opt/medai
git clone -b "$BRANCH" "$REPO_URL" "$APP_DIR"
cd "$APP_DIR"
```

确认分支和提交：

```bash
git branch --show-current
git rev-parse --short HEAD
```

## 6. 生成生产配置文件

```bash
cp .env.production.template .env.production
vi .env.production
```

至少要填这些值：

```text
DOMAIN_NAME
JWT_SECRET
INITIAL_ADMIN_PASSWORD
POSTGRES_PASSWORD
REDIS_PASSWORD
LLM_API_BASE
LLM_API_KEY
LLM_MODEL_NAME
EMBEDDING_API_BASE
EMBEDDING_API_KEY
EMBEDDING_MODEL_NAME
EMBEDDING_DIM
```

这些值必须保持为部署方案要求：

```text
AUTH_DEBUG_MODE=false
LLM_MOCK_MODE=false
SANDBOX_BACKEND=docker
SANDBOX_IMAGE=skill-runtime:latest
NEXT_PUBLIC_API_BASE_URL=/api/v1
API_INTERNAL_URL=http://backend:8000/api/v1
```

离线 Linux 额外配置：

```text
OFFLINE_DEPLOY_MODE=true
IMAGE_PULL_POLICY=never
IMAGE_TAG=latest
```

其中 `IMAGE_TAG` 必须和你导入到服务器的业务镜像 tag 一致。

## 7. 检查 `.env.production` 是否还留有占位值

```bash
rg -n 'REPLACE_ME|^DOMAIN_NAME=$|^JWT_SECRET=$|^INITIAL_ADMIN_PASSWORD=$|^POSTGRES_PASSWORD=$|^REDIS_PASSWORD=$|^LLM_API_KEY=$|^EMBEDDING_API_KEY=$' .env.production
```

如果没有输出，就说明关键字段至少不是空值或占位符。

## 8. 部署前静态检查

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production config >/tmp/medai-compose-check.yml
bash -n scripts/deploy.sh
bash -n scripts/backup.sh
bash -n scripts/restore.sh
```

可选：先预构建 sandbox 运行时镜像：

```bash
./scripts/build-skill-runtime.sh
```

如果不手工执行，上线脚本也会在镜像缺失时自动构建。

## 9. 正式首发部署

```bash
./scripts/deploy.sh deploy
```

如果服务器没有外网，请不要在离线机重建镜像。离线模式会自动跳过 `build`，并在启动前校验本地镜像是否齐全。

脚本会自动执行：

- 目录初始化
- `skill-runtime:latest` 检查与构建
- 业务镜像构建
- 启动 `postgres`、`redis`、`qdrant`、`backend`、`frontend`、`worker`、`kb-worker`、`nginx`
- 自动验收 `/health`、`/api/v1/features`、管理员登录、前端首页
- 空库首启时自动 seed 默认管理员账号与 4 个默认 skills

注意：如果要把你现有数据库中的账号、自定义 skills、KB 文档一并带到线上，需要用备份恢复，不是靠空库启动自动补齐。

## 10. 部署后验收

查看整体状态：

```bash
./scripts/deploy.sh status
```

执行更完整的部署后验收：

```bash
./scripts/post-deploy-check.sh
```

检查本机健康接口：

```bash
curl -fsS http://127.0.0.1/health
curl -fsS http://127.0.0.1/api/v1/features
```

如果服务器已绑定公网 IP 或域名，也可以从外部机器验证：

```bash
curl -fsS http://<your-domain-or-ip>/health
curl -fsS http://<your-domain-or-ip>/api/v1/features
```

最后用浏览器打开：

```text
http://<your-domain-or-ip>/
```

使用：

- 用户名：`admin`
- 密码：`.env.production` 中的 `INITIAL_ADMIN_PASSWORD`

完成一次实际登录。

## 11. 首发完成后立刻做一次备份

```bash
./scripts/backup.sh
```

只做数据库备份：

```bash
./scripts/backup.sh --db-only
```

## 12. 常用运维命令

查看状态：

```bash
./scripts/deploy.sh status
```

更新到当前分支最新代码：

```bash
git checkout "$BRANCH"
git pull --ff-only
./scripts/deploy.sh update
```

回滚到上一成功版本：

```bash
./scripts/deploy.sh rollback
```

恢复最近一次备份：

```bash
./scripts/restore.sh --latest
```

恢复指定备份目录：

```bash
./scripts/restore.sh backups/YYYY-MM-DD_HHMMSS
```

## 13. 首发当天建议额外记录

建议把这些信息记到运维交接记录里：

- 服务器公网 IP / 域名
- Ubuntu 版本
- `docker --version`
- `docker compose version`
- 当前部署分支
- 当前部署提交 SHA
- `.env.production` 的保管位置
- 管理员初始密码是否已改密
- 首次备份目录路径

## 14. 常见卡点

### `docker compose` 不存在

执行：

```bash
docker compose version
```

如果报错，通常是没装 `docker-compose-plugin`，回到第 2 步重新安装。

### `deploy.sh` 提示 Linux 以外系统不支持

这说明你不是在 Ubuntu 服务器上执行，而是在本地 macOS 或其他非 Linux 环境执行。请回到目标 Ubuntu 服务器执行。

### 登录验收失败

优先检查：

- `.env.production` 里的 `INITIAL_ADMIN_PASSWORD`
- 是否已经人工改过管理员密码但没有同步更新 `.env.production`

### 外网访问不到页面

优先检查：

- 服务器安全组 / 云防火墙
- `ufw` 是否放行 `80`
- 域名解析是否正确指向服务器

## 参考来源

- Docker Ubuntu 安装文档：
  https://docs.docker.com/engine/install/ubuntu/
- Ubuntu Server 防火墙文档：
  https://ubuntu.com/server/docs/how-to/security/firewalls/
