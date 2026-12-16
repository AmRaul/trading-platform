# Deploy

Pipeline: `.github/workflows/deploy.yml`. PR → tests + builds. Push to `main` → tests, push images to GHCR, deploy.

## 1. DNS
A-records → server IP: `@`, `logs`.
On Cloudflare: proxy OFF (grey cloud) until certbot has issued certs, then SSL mode **Full (strict)**.

## 2. SSH key for GitHub Actions (on your machine)
```bash
ssh-keygen -t ed25519 -f ~/.ssh/trading_deploy -C github-actions -N ""
```

## 3. Bootstrap the server (once, as root)
```bash
scp -r deploy root@SERVER_IP:/root/
ssh root@SERVER_IP
DOMAIN=example.com LETSENCRYPT_EMAIL=you@mail.com \
DEPLOY_PUBKEY="$(cat trading_deploy.pub)" bash /root/deploy/bootstrap.sh
```
(paste the contents of `~/.ssh/trading_deploy.pub` into DEPLOY_PUBKEY)

## 4. GitHub → Settings → Environments → `production`
Variable: `DOMAIN` = `example.com`

Secrets:
| name | value |
|---|---|
| SSH_HOST | server IP |
| SSH_USER | `deploy` |
| SSH_KEY | contents of `~/.ssh/trading_deploy` (private) |
| DB_USER, DB_PASSWORD | main Postgres |
| SECRET_KEY | JWT secret |
| ENCRYPTION_KEY | Fernet key — **must be the same as on the old server**, otherwise stored Bybit API keys can't be decrypted |
| ADMIN_USERNAME | admin login |
| GRAFANA_PASSWORD | Grafana admin |
| KANDLE_MCP_USERNAME | логин kandle, от имени которого удалённый MCP читает ботов |
| KANDLE_MCP_PASSWORD | пароль этого логина |
| KANDLE_MCP_TOKEN | секрет в URL коннектора claude.ai (`/mcp/<token>`), ≥32 символов: `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` |
| TELEGRAM_BOT_TOKEN | токен бота от @BotFather — алерты `trading_alerter` (пусто — алерты только в лог) |
| TELEGRAM_CHAT_ID | твой chat id: написать боту, затем `https://api.telegram.org/bot<токен>/getUpdates` → `chat.id` |
| TELEGRAM_BACKUP_CHAT_ID | приватный канал для бэкапов базы (бот — админ канала); пусто → `TELEGRAM_CHAT_ID`. См. services/backup/README.md |
| BACKUP_PASSPHRASE | ключ шифрования бэкапов; без него бэкап не делается. **Хранить и вне GitHub** |

Generate passwords with `openssl rand -hex 24` (no `'` characters).
When moving from the old server, reuse its DB/SECRET/ENCRYPTION values.

## 5. Migrate data from the old server
Stop bots in the UI first, then:
```bash
# old server
docker exec trading_postgres pg_dump -U <user> -Fc trading_db > trading.dump
# copy to new server, after the first deploy:
docker exec -i trading_postgres pg_restore -U <user> -d trading_db --clean --if-exists < trading.dump
docker compose restart backend trader gateway
```
Then add the new server IP to the Bybit API-key whitelist.

## Exchange keys: gateway
`ENCRYPTION_KEY` lives only in `trader` (bots) and `gateway` (exchange gateway, `python -m app.gateway`).
`backend` (api, internet-facing) runs with an empty `ENCRYPTION_KEY` and sends everything that needs an
exchange key (terminal, portfolio, key checks and encryption, private streams) to the gateway through
Redis (`gw:req` / `gw:res:<id>`, heartbeat `gw:alive`). The gateway has no HTTP port.
If the gateway is down, the terminal and account pages answer 503; bots keep trading (they are in `trader`).

## Rollback
Every image is also tagged `sha-<commit>`. Re-run the workflow for an older commit, or on the server
edit the `*_IMAGE` tags in `/opt/trading-platform/.env` and `docker compose up -d`.
