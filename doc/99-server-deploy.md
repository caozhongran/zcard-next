# 99 服务器部署

此 Compose 文件只启动 ZCard。MySQL 容器 `mobile-manage-mysql` 和 Redis 容器 `xianyu-redis-99` 须已运行，并分别接入 `mobile-manage_mobile-manage` 和 `xianyu-infra_default`。

## 创建 MySQL 数据库

在 99 服务器上进入现有 MySQL 容器的客户端，并输入该实例的 root 密码。

```bash
docker exec -it mobile-manage-mysql mysql -u root -p
```

将示例密码替换为独立的强密码，再执行以下 SQL。应用账号只需要访问 `zcard_next`，安装和升级会使用该账号执行库内迁移。

```sql
CREATE DATABASE IF NOT EXISTS zcard_next CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'zcard_next'@'%' IDENTIFIED BY 'REPLACE_WITH_A_STRONG_PASSWORD';
GRANT ALL PRIVILEGES ON zcard_next.* TO 'zcard_next'@'%';
```

## 构建并启动

在仓库根目录将 `deploy/.env.99-server.example` 复制为 `.env`。若已有 `.env`，将所需变量合并进去。分别为四个密钥生成独立的值，每个值可用 `openssl rand -hex 32` 生成。保留密钥和 `.env`，升级时沿用原值。

```bash
docker compose -f deploy/docker-compose.99-server.yml up -d --build
```

打开 `http://<99服务器地址>:8099` 完成安装向导，选用以下连接信息。向导将数据库与 Redis 配置写入持久化的 `/app`。

| 设置 | 值 |
| --- | --- |
| 数据库类型 | MySQL |
| MySQL 主机与端口 | `mobile-manage-mysql`，`3306` |
| MySQL 数据库和用户名 | `zcard_next` |
| MySQL 密码 | 上一步创建应用账号时设置的密码 |
| Redis 地址 | `xianyu-redis-99:6379` |
| Redis 密码 | 现有 Redis 密码。如实例无需认证，留空。 |

## 启用微信扫码收款

在后台的支付渠道页面添加并启用「微信扫码收款（人工核销）」。可填写收款码图片地址和付款说明，留空使用店铺内置收款码和默认说明。顾客发起支付后，超级管理员在订单详情核对微信到账金额及转账备注中的订单号，再点击「确认微信收款」。订单确认后进入正常履约流程。

## 合并上游更新

在 `main` 分支备份数据库和应用卷后执行以下命令。若尚未配置 `upstream`，先运行 `git remote add upstream https://github.com/NovaWorks/zcard-next.git`。

```bash
git fetch upstream && git merge upstream/main
docker compose -f deploy/docker-compose.99-server.yml up -d --build
```
