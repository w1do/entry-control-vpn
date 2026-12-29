# VPN Control Panel

Self-hosted панель управления VPN на **Xray-core (VLESS + XTLS-Vision + REALITY)** для одного
администратора. Панель добавляет VPS по SSH и сама разворачивает на них узлы, ведёт реестр
выходов (exit-узлов и резидентских прокси), маршрутизирует сайты по allowlist с принципом
**fail-closed**, российский трафик не проксирует и раздаёт клиентам VLESS-ссылки/QR.

Панель — единственная точка настройки: маршрутизация, выходы, клиенты и конфиги генерируются
на бэкенде из БД и применяются на узлах атомарно (validate → swap → restart → health-check →
rollback). Узлы автономны: при недоступности панели Xray продолжает работать на последней
применённой конфигурации.

> **Развёртывание «от нуля до рабочего VPN»** — в [SETUP.md](SETUP.md). Это самодостаточный
> runbook: что купить, как настроить Dokploy/TLS, сгенерировать секреты, добавить узлы,
> настроить Anthropic-allowlist, выпустить клиентам QR и проверить fail-closed.
> Эксплуатация (деградации, откаты, бэкапы) — [docs/RUNBOOK.md](docs/RUNBOOK.md).
> Устройство системы — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Возможности

| Возможность | Что делает |
|---|---|
| Добавление серверов по SSH | preflight (ОС/архитектура/sudo/порты), установка Xray и vpn-agent, systemd-юниты, firewall, регистрация в панели — одной операцией с SSE-прогрессом |
| Роли узлов | `entry` (клиентский VLESS+REALITY inbound 443/tcp), `exit` (interconnect 18443/tcp), `both` |
| Выходы | exit-узлы и внешние резидентские прокси (HTTP CONNECT / SOCKS5), health-check по фактическому exit-IP, бюджет трафика |
| Группы настроек | папки клиентов с тегами и цепочкой entry → выходы (например NL → US); клиенты группы маршрутизируются через её выходы, а не через global default |
| Правила сайтов | домены/geosite → упорядоченный allowlist выходов; недоступность всех разрешённых = `block` (fail-closed), без «попробуем другой» и без direct |
| RU-direct | российские домены и IP всегда напрямую: в умном профиле — с устройства, в полном туннеле — с entry, но никогда через выход |
| Клиенты | VLESS-uuid, QR, `vless://`-ссылка, умный профиль (sing-box / Clash Meta) с RU-bypass, подписка `/sub/{token}`, лимиты трафика |
| Туннели (Cloudflare) | публикация локального порта сервера постоянным HTTPS-адресом `<slug>.<домен>`: установка `cloudflared` по SSH, один сервис и один туннель на сервер, pause/resume/stop, удаление с полной очисткой и повтором при частичном сбое |
| Наблюдаемость | трафик по узлам/клиентам, соединения, ошибки routing_blocked/protocol_rejected/xray_error, uptime, инциденты, Prometheus `/metrics` |
| MCP-сервер | Streamable HTTP `/mcp` с ключами и scopes: агент читает состояние и управляет панелью инструментами; опасные действия — с `confirm: true`, создание — с `idempotency_key`, изменения — в аудит; каталог и подключение — [docs/MCP.md](docs/MCP.md) |
| Единственный админ | bootstrap из `.env`, Argon2id, opaque cookie-сессии, CSRF, rate limit, журнал безопасности |

Раздел «Туннели» требует одного API-токена Cloudflare (Account → Cloudflare Tunnel: Edit,
Zone → DNS: Edit, Zone → Zone: Read) и SSH-доступа к серверу с root/`sudo -n` и исходящим
HTTPS на GitHub и Cloudflare. Публикуемый сервис получает постоянный публичный адрес **без
аутентификации** — выбирайте только нужные порты. Процедуры — [docs/RUNBOOK.md](docs/RUNBOOK.md) §9.

## Как это выглядит

```
                Браузер админа
                     │ HTTPS (Traefik, Let's Encrypt)
┌────────────────────▼─────────────────────────────────────────────┐
│ Dokploy: один контейнер app                                      │
│   FastAPI (/api/v1, /agent/v1, /mcp, /sub, /healthz, /metrics)   │
│   + собранный React SPA + SQLite на томе /data                   │
└───────┬───────────────────────────────┬──────────────────────────┘
        │ SSH (провижининг)             │ HTTPS исходящими (агенты)
┌───────▼─────────┐  VLESS+REALITY  ┌────▼─────────────┐
│ entry-узел      │ ──────────────▶ │ exit-узел        │ ──▶ интернет
│ xray + agent    │  18443/tcp      │ xray + agent     │     (SG/US/…)
└───────┬─────────┘                 └──────────────────┘
        │ VLESS+REALITY 443/tcp
┌───────▼─────────┐
│ клиент (телефон)│  RU-сайты → direct с устройства (умный профиль)
└─────────────────┘
```

Подробная схема и потоки данных — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Технологический стек

| Слой | Технологии |
|---|---|
| Backend | Python 3.12, FastAPI 0.162, Pydantic v2, SQLAlchemy 2.1 (async) + Alembic, APScheduler 3.11, asyncssh 2.24, SSE (sse-starlette) |
| БД | SQLite (`sqlite+aiosqlite`, по умолчанию, том `/data`) или PostgreSQL 18 (опция, profile `postgres`) |
| Frontend | React 19, Vite 8, TypeScript 5.9, TanStack Router/Query, Tailwind v4, shadcn/ui (Radix), Recharts, qrcode.react |
| Data plane | Xray-core 26.11.9 (VLESS+REALITY, StatsService, balancers/observatory) |
| Agent | Go 1.23, только stdlib, статический бинарник linux/amd64 + linux/arm64, systemd |
| Deploy | Docker (multi-stage), docker compose, Dokploy + Traefik + Let's Encrypt |
| Тесты | pytest (+ pytest-asyncio), golden-тесты компилятора Xray, `xray run -test`, go test |

## Структура репозитория

```
backend/            FastAPI: api/, core/, models/, schemas/, services/, compiler/, mcp/, alembic/, tests/
frontend/           React SPA: src/routes, src/pages, src/components, src/lib
agent/              vpn-agent (Go): cmd/vpn-agent, internal/, packaging/
deploy/             Dockerfile, docker-compose.yml, entrypoint.sh, .env.example, secret-scan.sh, scripts/
docs/               INTERFACES.md (контракт), ARCHITECTURE.md, RUNBOOK.md, PANEL-ACCESS.md
scripts/            verify-client.py (сквозная проверка клиента), legacy/
openspec/           спецификации и проектные решения (proposal/design/specs)
SETUP.md            пошаговое развёртывание до рабочего VPN
Makefile            dev/test/lint/build/agent/up/down/secret-scan
.github/workflows/  CI (ruff+pytest, tsc+build, go test+build, secret-scan, compose config)
```

## Быстрый старт разработчика

### Предварительные требования

- Python **3.12+** (проект проверяется на 3.12; локально допускается 3.13/3.14);
- Node.js **22+** (сборка — Node 24 в CI/образе), npm;
- Go **1.23+** — для агента;
- Docker + Docker Compose v2 — для локального стенда и проверки compose;
- (опционально) бинарник Xray 26.11.9 и geodata — только для golden-тестов `xray run -test`.

В окружении разработки WSL без прямого интернета пакеты ставятся через Windows-сторону
(см. docs/INTERFACES.md §0), а сборка агента и npm выполняются там, где есть сеть.

### 1. Backend

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/pip install pytest pytest-asyncio httpx ruff   # dev-инструменты

# миграции (нужны переменные окружения; для локальной разработки — фейковые)
cd backend
ADMIN=admin@localhost PASSWORD=dev-password-placeholder-1234 \
SECRET_KEY=dev-secret-key-placeholder-0123456789abcdef \
ENCRYPTION_KEY="$(../.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
DATABASE_URL="sqlite+aiosqlite:///./dev.db" ../.venv/bin/alembic upgrade head
```

Запуск с autoreload (сам подставляет dev-переменные и генерирует Fernet-ключ):

```bash
make dev          # http://127.0.0.1:8000, БД backend/dev.db
```

Альтернатива — `AUTO_CREATE_SCHEMA=true` (создать схему без Alembic; только для разработки).

### 2. Frontend

```bash
cd frontend
npm ci            # или npm install, если package-lock.json ещё не создан
npm run dev       # Vite dev server; /api проксируется на 127.0.0.1:8000
```

Production-сборка кладётся в `frontend/dist`; в Docker-образе её раздаёт FastAPI
(`backend/app/static` + SPA-fallback).

### 3. Агент

```bash
cd agent
go test ./...
go build ./cmd/vpn-agent
# или сразу оба таргета в agent/bin/:
make agent
```

### 4. Артефакты узлов (для провижининга)

Провижининг раздаёт узлам Xray, vpn-agent и geodata из каталога /data/artifacts.
Подготовка — make artifacts, проверка — make artifacts-check, заливка в контейнер —
make artifacts-copy. Подробности — deploy/README.md и SETUP.md §8.

## Docker

Production-образ — multi-stage (deploy/Dockerfile): Node собирает SPA, Python 3.12-slim
запускает FastAPI с миграциями Alembic. Один контейнер отдаёт и API, и интерфейс.

    make image                        # docker build -f deploy/Dockerfile -t entry-control-vpn:latest .
    # или
    docker build -f deploy/Dockerfile -t entry-control-vpn:latest .

    cp deploy/.env.example deploy/.env   # заполнить ADMIN/PASSWORD/SECRET_KEY/ENCRYPTION_KEY
    docker run -d --name vpn-panel -p 8080:8000 --env-file deploy/.env       -e SESSION_COOKIE_SECURE=false -v panel-data:/data entry-control-vpn:latest
    # UI/API: http://127.0.0.1:8080

Для боевого деплоя используется deploy/docker-compose.yml (Dokploy + Traefik + TLS,
том /data, healthcheck) — см. SETUP.md. На каждый push в main CI
(.github/workflows/ci.yml) собирает образ и публикует его в
ghcr.io/w1do/entry-control-vpn:latest.

### Перенос панели на другой хост

```bash
git clone git@github.com:w1do/entry-control-vpn.git /opt/entry-control-panel
cd /opt/entry-control-panel
./deploy/standalone/migrate.sh /path/to/vpn-panel-backup.json   # спросит BACKUP_PASSPHRASE
# проверить: /healthz, серверы online, GET /api/v1/tunnels → state=up
```

`migrate.sh` сам создаёт `.env`, поднимает `deploy/standalone/docker-compose.yml`
и импортирует бэкап; обратные SSH-туннели к узлам панель открывает сама. Вход —
паролем из бэкапа. Подробности: [docs/DEPLOY-AGENT.md](docs/DEPLOY-AGENT.md) и
[docs/MIGRATION.md](docs/MIGRATION.md).

### 5. Проверки и линт

```bash
make test          # pytest backend + go test agent
make lint          # ruff check backend + go vet agent
make secret-scan   # поиск утёкших секретов (deploy/.env не читается)
```

### 6. Локальный Docker-стенд

```bash
cp deploy/.env.example deploy/.env
# заполните ADMIN/PASSWORD/SECRET_KEY/ENCRYPTION_KEY (команды генерации — в файле)
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
curl -fsS http://127.0.0.1:8000/healthz   # {"status":"ok","db":"ok","version":"0.1.0"}
```

Для локального `http://` (без TLS) поставьте `SESSION_COOKIE_SECURE=false`, иначе браузер
не сохранит cookie сессии. Порт наружу опубликован не будет — для доступа с хоста
используйте `docker compose port`/SSH-туннель или добавьте временный `ports:` только локально.

## Работа агента с сервисом

Раздел для ИИ-агента (и человека), который эксплуатирует панель: где лежит состояние, как
обращаться к API, как доставляется конфигурация и как проверить, что изменения реально
работают. Устройство системы — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), контракт
backend/compiler/agent — [docs/INTERFACES.md](docs/INTERFACES.md), аварийные сценарии —
[docs/RUNBOOK.md](docs/RUNBOOK.md). Краткие правила для агента — [AGENTS.md](AGENTS.md).

### 1. Источники истины

| Что | Где | Правило |
|---|---|---|
| Серверы, группы, выходы, правила, клиенты, ревизии | БД панели: `backend/panel-local.db` (локальный стенд) или том `/data/app.db` (контейнер) | Менять только через API панели: она валидирует и публикует ревизию |
| Конфиг Xray на узле | `<base>/etc/xray.json` (`/root/config/vpn/etc/xray.json`) | Генерируется компилятором; правка руками затирается при следующем применении |
| Факт применения | `<base>/state/state.json`, `<base>/state/apply.log` | `revision`, `sha256`, результат apply |
| Код и документация | git `main` → `origin` | Коммит = изменение кода/доков, не состояния |

Если БД и узел расходятся — истина в БД, узел догоняет при следующем опросе (по умолчанию
через 10 с). Обратное неверно: «поправить xray.json на узле» ничего не исправит в панели.

### 2. Локальный стенд

| Что | Значение |
|---|---|
| Панель | `http://127.0.0.1:8010` (API `/api/v1`, агенты `/agent/v1`) |
| Запуск / остановка | `wsl -d Ubuntu -- bash /home/dev/vpn/start-panel.sh` / `stop-panel.sh` |
| Лог, env, pid | `/tmp/local-panel.log`, `/tmp/panel-local.env`, `/tmp/panel-local.pid` |
| БД | `/home/dev/vpn/backend/panel-local.db` |
| Python | `/home/dev/vpn/.venv/bin/python` (тесты: `.venv/bin/pytest`, линт: `.venv/bin/ruff`) |
| Артефакты узлов | `/home/dev/vpn/artifacts/` (`xray-linux-amd64`, `vpn-agent-linux-amd64`, `geoip.dat`, `geosite.dat`) |
| Xray для проверок | `/home/dev/vpn/artifacts/xray-linux-amd64` |

`start-panel.sh` поднимает панель и обратные SSH-туннели `127.0.0.1:18080` на каждый узел:
агенты ходят в панель только через них, поэтому «узел online, но конфиг не приезжает» почти
всегда означает упавший туннель (`/tmp/tunnel-<имя>.log`). Скрипт сам освобождает занятый
18080 на узле перед повторной попыткой; вручную это делает `.tmp/fix-tunnels.sh`.

Особенности окружения (WSL + PowerShell 5.1):

- прямого интернета из WSL нет, пакеты/артефакты готовятся на стороне Windows или в CI;
- PowerShell ломает кавычки и `&&` — длинные команды пишите в `.tmp/*.sh` и запускайте
  `wsl -d Ubuntu -- bash /home/dev/vpn/.tmp/xxx.sh`; короткие — `wsl -d Ubuntu -- <команда>`;
- `deploy/.env` не читать и не логировать: в локальном стенде он устарел, живой конфиг —
  `/tmp/panel-local.env` (его пишет `start-panel.sh` из `deploy/.env` + локальные оверрайды).

### 3. Доступ к API

Панель — cookie-сессия + CSRF. Логин публичный, все мутации требуют `X-CSRF-Token`.

```bash
BASE=http://127.0.0.1:8010
J=/tmp/panel-cookies.txt

curl -s -c "$J" -H 'Content-Type: application/json' \
  --data-binary "{\"email\":\"$PANEL_EMAIL\",\"password\":\"$PANEL_PASSWORD\"}" \
  "$BASE/api/v1/auth/login"

CSRF=$(curl -s -b "$J" "$BASE/api/v1/auth/me" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')

# чтение
curl -s -b "$J" "$BASE/api/v1/servers"

# мутация
curl -s -b "$J" -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -X PATCH "$BASE/api/v1/groups/1" -d '{"exit_ids":[2]}'
```

Логин/пароль берите из окружения (`PANEL_EMAIL`/`PANEL_PASSWORD`), не вписывайте в файлы
репозитория. Ошибки API всегда `{"error":{"code","message","details?"}}` — ориентируйтесь на
`code`, а не на текст.

### 3.1 MCP-доступ

Для агента панель предоставляет MCP-сервер: Streamable HTTP `/mcp` в том же FastAPI-приложении,
аутентификация — `Authorization: Bearer mcp_<key_id>_<secret>` (без валидного ключа — 401).
Ключ выдаётся и отзывается только через CLI в окружении панели:

```bash
cd backend
python -m app.mcp.keys create --name "agent" --scopes "servers:read,clients:write"   # по умолчанию *:read
python -m app.mcp.keys list
python -m app.mcp.keys revoke --id 3
```

Полный каталог инструментов (scope, аргументы, опасность/`confirm`), контракт ошибок, scopes,
пагинация и асинхронность описаны в [docs/MCP.md](docs/MCP.md). Каждая новая функция панели
должна появляться в сервисе, REST и MCP-инструменте; фича готова только с MCP-инструментом,
pytest-тестом `tools/call` и строкой в `docs/MCP.md`.

### 4. Как доставляется конфигурация (главное)

1. Любое изменение маршрутизации превращается в **ревизию**: `routing_revisions` + по одному
   детерминированному `config_json` на узел (`server_configs`, sha256).
2. `POST /api/v1/routing/apply` (и авто-применение) **только записывают** конфиг в БД. Job
   завершается сразу со статусом `succeeded`/`dispatched` — это не значит «узел применил».
3. Агент опрашивает `GET /agent/v1/config?revision=N` каждые 10 с. При новой ревизии:
   `xray.json.new` → `xray run -test` → backup → rename → `systemctl restart xray` → проверка
   `is-active` + health → `POST /agent/v1/apply-result`. При ошибке — rollback и `failed`.
4. Поэтому после apply нужно **подождать 10–30 с** и проверить `servers[].revision_id`,
   `server_configs.result` в БД и `state/state.json` на узле.

Авто-применение (без явного `POST /routing/apply`) срабатывает при изменении групп, клиентов
и при восстановлении бэкапа. Для **правил сайтов, выходов и профиля** (`PUT /routing/profile`)
явный `POST /api/v1/routing/apply` обязателен.

Порядок правил entry-конфига фиксирован и fail-closed: private/metadata → block, правила
сайтов (allowlist, иначе block), `geosite:category-ru` → direct, `geoip:ru` → direct, группы,
catch-all по default-выходам, финальный block (подробно — `docs/INTERFACES.md` §3).

### 5. Рецепты операций

**Добавить узел.** `POST /api/v1/servers/preflight` → `POST /api/v1/servers`
(`{name,host,port,user,auth_type:"password"|"key",password|private_key,roles:"entry"|"exit"|"both",region}`)
→ `{server_id, job_id}` → прогресс `GET /api/v1/jobs/{job_id}/stream` (SSE) → `status:"online"`.
Провижининг ставит Xray + vpn-agent, генерирует REALITY-ключи, открывает 443/2096/2053/8443/18443
и создаёт бэкап-конфиг. Без файлов в `artifacts/` job падает на шаге `artifacts`.

**Сменить вход/выход группы.** `PATCH /api/v1/groups/{id}` с `{"entry_server_id":5,"exit_ids":[2]}`
(плюс `server_ids`, если меняется состав). Публикуется автоматически. `entry_server_id` должен
иметь роль `entry`/`both`, `exit_ids` — существующие выходы. После — дождаться ревизии и
проверить `GET /api/v1/clients/{id}/connection` (там же `default_exits` и `group`).

**Сменить выход по умолчанию.** `PUT /api/v1/routing/profile {"default_exit_ids":[2]}` →
`POST /api/v1/routing/apply`.

**Выдать клиенту доступ.** `GET /api/v1/clients/{id}/link` (одна ссылка), `/qr.svg`,
`/connection` (все транспорты: `tcp-vision` 443, `tcp` 2096, `xhttp` 2053, `grpc` 8443),
`/profile?mode=smart|vless`, подписка `/sub/{token}` (формат по User-Agent). Транспорт выбирает
`pick_variant`: preferred-вариант, пока его порт отвечает, иначе первый живой резервный — поэтому
ссылки могут измениться без правок в БД, если порт перестал пробоваться.

**Изменить правила сайтов.** `GET /api/v1/sites`, `PATCH /api/v1/sites/{id}`
(`{"allowed_exit_ids":[...]}`) → **обязательно** `POST /api/v1/routing/apply`.

**Удалить выход или узел.** Выход, на который ссылаются правила или группы, удалить нельзя:
`409 exit_in_use`. Сначала переназначьте правила (`PATCH /api/v1/sites/{id}`) и группы.
Сервер: `DELETE /api/v1/servers/{id}` с `{"confirm_name":"<name>"}`, принудительно —
`?force=true` (сносит xray/agent и каталог узла).

**Действия на узле.** `POST /api/v1/servers/{id}/actions {"action":"reapply"|"restart"|"reinstall"|"diagnose"}`
→ `{job_id}`; `diagnose` складывает отчёт в `GET /api/v1/servers/{id}/diagnostics`.

### 6. Как проверить результат

Три уровня, от дешёвого к честному:

1. **Панель:** `GET /healthz`, `GET /api/v1/servers` (`status`, `revision_id`), `GET /api/v1/jobs/{id}`.
2. **Узел:** `systemctl is-active xray vpn-agent`; ревизия в `<base>/state/state.json`;
   `xray run -test -c <base>/etc/xray.json`; хвост `<base>/state/apply.log` и
   `<base>/log/xray-error.log`.
3. **Сквозняком (обязательно):** собрать конфиг из реальной ссылки клиента, поднять локальный
   Xray и посмотреть, какой IP отдаёт выход:

   ```bash
   PANEL_PASSWORD=... python3 scripts/verify-client.py --client 2 --speed
   # client   : 2 (Den)
   # variant  : tcp-vision -> 1.2.3.4:443
   # exit ip  : 193.233.87.246
   # speed    : 2.62 MB/s (21 Mbit/s, 5.0 MB за 1.9s)
   ```

   `scripts/verify-client.py` берёт `/connection` из панели, поднимает SOCKS-инбаунд на
   свободном порту, печатает exit IP и (с `--speed`) скорость. Только это доказывает цепочку
   «клиент → вход → выход»; статус `online` и номер ревизии этого не доказывают.

Для регрессий без VPS есть стенды: `make e2e-node` (агент ↔ панель), `make e2e-provisioning`
(SSH-провижининг в sandbox), `make e2e-dataplane` (реальный Xray client→entry→exit на loopback).

### 7. Типовые ошибки

| Симптом | Причина | Что делать |
|---|---|---|
| `400 routing_not_ready`, `site_rule_unknown_exit` | правило ссылается на удалённый выход | перевести правило на живой выход или удалить правило |
| `409 exit_in_use` | выход используется правилами/группами | переназначить ссылки, затем удалять |
| Узел `online`, `revision_id` не растёт | упал туннель 18080 или агент не достучался | `/tmp/tunnel-*.log`, `bash .tmp/fix-tunnels.sh`, затем `reapply` |
| `remote port forwarding failed for listen port 18080` | sshd на узле держит порт после обрыва | `start-panel.sh` освобождает порт сам; вручную — `ss -lntp` + `kill` |
| `GET /agent/v1/config` → `204` | у агента уже эта ревизия | норма, не ошибка |
| apply `failed`, откат | `xray -test` или health-check не прошли | `state/apply.log`, `log/xray-error.log`; конфиг уже откатан |
| provision `failed` на шаге artifacts | нет `artifacts/*` | `make artifacts` (+ `make artifacts-copy` для контейнера) |
| `Connection timed out during banner exchange` | сеть/DPI до узла | повторить; для заблокированного :22 — jump-хост в `start-panel.sh` |
| Клиент подключается, но exit IP не тот | группа/профиль указывают на другой выход | `/connection` → `group`, `default_exits`; проверить `exit_ids` группы |
| Ссылка не подключается, порт «мёртв» | DPI режет пару IP:порт | `preferred_variant` на живой порт (`PATCH /servers/{id}`) или новый IP |

### 8. Секреты и безопасность

- SSH-пароли, REALITY-ключи и agent-токены шифруются Fernet и не отдаются API; не вытаскивайте
  их из БД без необходимости и никогда не выводите в чат/логи/файлы репозитория.
- Временные файлы — только `.tmp/` (в `.gitignore`), после работы удаляйте; пароли в скрипты
  не хардкодьте, передавайте через окружение.
- На узлах работайте по SSH-ключу; при задачах «только посмотреть» ограничьтесь чтением
  (`systemctl status`, `state/state.json`, логи) — не перезапускайте сервисы без причины.
- Узлы не открывают лишних портов: entry — 443/2096/2053/8443, interconnect — 18443.

### 9. Git

- Сообщения коммитов — как в истории: `fix(ops): ...`, `feat(panel): ...`, тема + тело.
- Не коммитить: `.tmp/`, `artifacts/`, `*.db`, `.env*`, `.idea/`, `__pycache__/`.
- Перед коммитом: `make lint` (ruff + `go vet`), при изменениях компилятора/агента — `make test`.
- Пуш в `origin` (`git@github.com:w1do/entry-control-vpn.git`); доступ к репозиторию
  согласуется с владельцем (deploy key с правом записи или его личный ключ).

## Конфигурация

Все переменные окружения — в [deploy/.env.example](deploy/.env.example) с комментариями и
командами генерации. Обязательные: `ADMIN`, `PASSWORD`, `SECRET_KEY`, `ENCRYPTION_KEY`;
остальные имеют безопасные значения по умолчанию. Секреты проверяются при старте:
некорректный `ENCRYPTION_KEY` или плейсхолдер в `SECRET_KEY` не дадут приложению подняться.

Ключи для production:

```bash
openssl rand -hex 32                                                     # SECRET_KEY
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # ENCRYPTION_KEY
openssl rand -hex 32                                                     # METRICS_TOKEN
```

`ENCRYPTION_KEY` — единственный ключ, без которого нельзя расшифровать сохранённые
SSH/REALITY-секреты. Храните его отдельно от резервных копий БД.

Параметры MCP-сервера (`Settings`): `MCP_RATE_LIMIT_REQUESTS` (по умолчанию 120),
`MCP_RATE_LIMIT_WINDOW_SECONDS` (60), `MCP_STATELESS` (false — сессии Streamable HTTP),
`CORS_ORIGINS` (origin через запятую или JSON-массив, только `http://`/`https://`, `*`
запрещён). Подробности — [docs/MCP.md](docs/MCP.md).

## Тесты и качество

- `backend/tests` — auth/bootstrap, healthz, agent API, компилятор Xray (golden: порядок правил,
  RU-direct, allowlist, fail-closed, детерминизм).
- `agent/internal/*` — протокол агента, дельта-метрики, атомарное применение с rollback,
  uninstall-guard.
- CI (.github/workflows/ci.yml): backend (ruff + pytest, mypy информационно), frontend
  (typecheck + build), agent (go vet/test + сборка linux/amd64 и linux/arm64), secret-scan,
  `docker compose config`.
- `deploy/secret-scan.sh` — регулярные выражения (PEM, AWS/GitHub/OpenAI/Slack-токены,
  присвоения секретных переменных) + проверка `.gitignore`. Значения в лог не выводятся.
- `deploy/scripts/acceptance.sh` — приёмочный smoke-тест **запущенной** панели
- make e2e-node — E2E связки «реальная панель ↔ реальный vpn-agent» на локальном стенде (Xray и systemd заменены fake-скриптами, VPS не нужен): register → heartbeat → config poll → атомарное применение → apply-result → метрики-дельты → diagnose-команда → command-result. 11 проверок.
- make e2e-provisioning — E2E SSH-провижининга: панель через реальный asyncssh разворачивает узла в sandbox (артефакты, конфиг, юниты, xray -test), затем загруженный агент регистрируется. 20 проверок.
- make e2e-dataplane — E2E data plane без VPS: реальный Xray client→entry→exit на loopback, трафик и маршрутизация (default / site rule / RU-direct / fail-closed), 10 проверок.
  (`BASE_URL`/`ADMIN`/`PASSWORD`, опционально `METRICS_TOKEN`): healthz/openapi/metrics,
  auth+CSRF, серверы и uptime_24h_pct, events/incidents, выходы/сайты/routing
  (check + apply + ревизия), клиенты/QR/подписки в форматах sing-box/clash/v2ray,
  agent-auth. Печатает PASS/FAIL/SKIP, exit 1 при FAIL; временные ресурсы удаляет, профиль
  маршрутизации восстанавливает. Подробности — SETUP.md §14.0.

## Безопасность (кратко)

- Один админ, регистрации нет; bootstrap-пароль действует только при пустой БД.
- Пароли — Argon2id; сессии — opaque-токены в HttpOnly-cookie `__Host-vpn_session`,
  CSRF-заголовок `X-CSRF-Token` для мутаций; rate limit на login.
- SSH-креды, REALITY-ключи и agent-токены шифруются Fernet в БД и не отдаются API/логам.
- MCP-ключи хранятся только как sha256, действуют в пределах scopes и rate limit на ключ;
  опасные действия требуют `confirm: true`, изменения пишутся в аудит `mcp.<tool>`.
- Наружу только 80/443 через Traefik; БД и порт 8000 не публикуются, внутренняя сеть
  `internal`; контейнер — non-root, `no-new-privileges`, без Docker socket.
- Узлы: exit-порт 18443 доступен только IP entry-узлов; агент не открывает входящих портов;
  systemd-hardening (`NoNewPrivileges`, `ProtectSystem=strict`, `ReadWritePaths`).
- Маршрутизация fail-closed: первый outbound — blackhole, у балансировщиков
  `fallbackTag: block`, финальное правило — block.

## Ограничения (MVP)

- Один администратор, без ролей и мультитенантности.
- Узлы только Linux (systemd, root/sudo).
- Клиентские приложения не входят в поставку — используются штатные VLESS-клиенты
  (sing-box/Hiddify/Clash Meta/v2rayTun и т.п.) по ссылке/QR/подписке.
- Автоматическая покупка VPS/прокси не поддерживается.

## Документация

| Документ | Назначение |
|---|---|
| [SETUP.md](SETUP.md) | пошагово: покупка серверов → DNS → Dokploy → секреты → узлы → выходы → правила → клиенты → проверки |
| [docs/DEPLOY-AGENT.md](docs/DEPLOY-AGENT.md) | runbook для агента: развернуть/перенести панель на новом хосте, туннели, проверка, типовые ошибки |
| [docs/MIGRATION.md](docs/MIGRATION.md) | перенос панели через backup/restore |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | компоненты, потоки данных, маршрутизация, БД, безопасность |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | деградации, откат релиза, бэкап/восстановление, «узел не удалился», ротация ключей, Cloudflare-туннели |
| [docs/MCP.md](docs/MCP.md) | MCP-сервер `/mcp`: подключение, выдача/отзыв ключей, scopes, контракт ошибок, каталог инструментов |
| [docs/INTERFACES.md](docs/INTERFACES.md) | контракт между backend/compiler/agent/frontend/deploy (зона Lead) |
| [openspec/](openspec/) | proposal, design, capability-спеки, research |

## Лицензия

Приватный проект для личного использования; публикация и перераспределение — по решению владельца.
