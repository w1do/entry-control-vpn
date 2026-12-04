# DEPLOY-AGENT — развернуть панель на новом хосте

Runbook для ИИ-агента (и человека), который поднимает панель на чистом Linux-хосте
или переносит её с другой машины. Все команды можно выполнять как есть; после
каждого блока указано, что должно получиться.

> Для агента: не коммитьте `deploy/.env`, `*.db` и файлы бэкапа. Не запускайте две
> панели с туннелями одновременно. Не удаляйте старую панель, пока новая не прошла
> проверку из §6.

## 0. TL;DR — перенос существующей панели

```bash
git clone git@github.com:w1do/entry-control-vpn.git /opt/entry-control-panel
cd /opt/entry-control-panel
./deploy/standalone/migrate.sh /path/to/vpn-panel-backup.json   # спросит BACKUP_PASSPHRASE
# проверить: /healthz, серверы online, GET /api/v1/tunnels → state=up
```

Дальше: `ssh -L 8010:127.0.0.1:8010 user@host`, вход **паролем из бэкапа**.
Подробности, ожидаемые ответы и разбор ошибок — §3 и §7.

## 1. Как устроено

- Панель — один контейнер: FastAPI + собранный SPA, SQLite на томе `/data`.
- Узлы (entry/exit) запускают `vpn-agent`, который ходит к панели по адресу из
  `PUBLIC_BASE_URL`. В режиме туннелей это `http://127.0.0.1:18080` — на каждом узле
  этот адрес поднимает обратный SSH-туннель.
- **Туннели открывает сама панель** (`PANEL_TUNNELS_ENABLED=true`): она берёт
  SSH-креды узлов из БД, расшифровывает их своим `ENCRYPTION_KEY` и держит
  `node:18080 → panel:8000`. Отдельный скрипт и SSH-ключ на хосте не нужны.
- `deploy/standalone/migrate.sh` поднимает панель «под ключ» и импортирует бэкап.

Текущая боевая топология (пример, без секретов):

| Роль | Имя | Адрес |
|---|---|---|
| entry (LV) | `lv-entry` | `168.222.255.63` |
| exit (US) | `us-den` | `45.66.164.33` |
| exit (US) | `us-vlad` | `45.66.164.9` |

Клиенты: `Den` → выход `us-den`, `VladUSA` → выход `us-vlad`. Вход у обоих — `lv-entry`.

Текущая панель (до переезда) работает на WSL с внешними туннелями
(`start-panel.sh`). На новом Linux-хосте используется автономный стек
`deploy/standalone/`, где туннели держит сама панель.

## 2. Требования

- Linux x86_64, Docker 24+ с плагином `compose`, `curl`, `openssl`.
- 1 vCPU / 1 GB RAM / 10 GB диска достаточно для панели.
- Исходящий SSH (порт 22) с панели до узлов — для провижининга и туннелей.
- Доступ к репозиторию `git@github.com:w1do/entry-control-vpn.git` (ключ владельца).
- Для переноса: файл бэкапа и `BACKUP_PASSPHRASE`.

Проверка:

```bash
docker compose version
curl --version | head -1
openssl version
```

## 3. Сценарий A — перенос существующей панели (рекомендуется)

### A1. На старой машине: сделать бэкап

1. UI → Настройки → «Резервная копия» → **Скачать backup**.
2. Взять `BACKUP_PASSPHRASE` из `deploy/.env`.
3. Погасить старые туннели, иначе они будут отбирать порт 18080 у новой панели:

```bash
pkill -f 'tunnel-supervisor' || true
pkill -f 'ssh -N -R 127.0.0.1:18080' || true
```

Старую панель можно не выключать до проверки новой.

### A2. На новой машине: клонировать и запустить

```bash
git clone git@github.com:w1do/entry-control-vpn.git /opt/entry-control-panel
cd /opt/entry-control-panel
chmod +x deploy/standalone/migrate.sh
./deploy/standalone/migrate.sh /path/to/vpn-panel-backup.json
```

Скрипт спросит `BACKUP_PASSPHRASE` и:

1. создаст `deploy/.env` (новые `SECRET_KEY`/`ENCRYPTION_KEY`, временный пароль,
   `PUBLIC_BASE_URL=http://127.0.0.1:18080`, `SESSION_COOKIE_SECURE=false`);
2. соберёт и поднимет `deploy/standalone/docker-compose.yml`;
3. дождётся `http://127.0.0.1:8010/healthz`;
4. залогинится и импортирует бэкап;
5. напишет адрес панели и временный пароль.

Ожидаемый результат: JSON с `counts` (servers/exits/clients/…) и
`"routing_applied": true`.

### A3. Войти

```bash
ssh -L 8010:127.0.0.1:8010 user@new-host
# http://127.0.0.1:8010
```

Логин — **пароль из бэкапа** (текущий, не временный). Временный после импорта
недействителен.

### A4. Проверить, что узлы поднялись

Туннели панель открывает сама в течение ~5 секунд после рестарта/импорта, агенты
регистрируются в течение ~30 секунд.

```bash
# сессия: логин и cookie (креды — из бэкапа)
PANEL_ADMIN='<email админа из бэкапа>'
PANEL_PASSWORD='<пароль из бэкапа>'
curl -s -c /tmp/panel.jar -H 'Content-Type: application/json' \
  -d "{\"email\":\"$PANEL_ADMIN\",\"password\":\"$PANEL_PASSWORD\"}" \
  http://127.0.0.1:8010/api/v1/auth/login >/dev/null

curl -s -b /tmp/panel.jar http://127.0.0.1:8010/api/v1/servers \
  | python3 -c 'import json,sys; [print(s["name"], s["status"]) for s in json.load(sys.stdin)]'

curl -s -b /tmp/panel.jar http://127.0.0.1:8010/api/v1/tunnels | python3 -m json.tool
```

Ожидаемо: все серверы `online`, у каждого туннеля `"state": "up"`.

## 4. Сценарий B — развернуть с нуля (без бэкапа)

```bash
git clone git@github.com:w1do/entry-control-vpn.git /opt/entry-control-panel
cd /opt/entry-control-panel
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

Заполнить `deploy/.env` (генерация — в комментариях файла):

```dotenv
ADMIN=admin@example.com
PASSWORD=<strong password, min 12 chars>
SECRET_KEY=<openssl rand -hex 32>
ENCRYPTION_KEY=<python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
BACKUP_PASSPHRASE=<openssl rand -base64 24>
PUBLIC_BASE_URL=http://127.0.0.1:18080
SESSION_COOKIE_SECURE=false
DATABASE_URL=sqlite+aiosqlite:////data/app.db
TZ=UTC
```

Запустить:

```bash
docker compose -f deploy/standalone/docker-compose.yml up -d --build
curl -fsS http://127.0.0.1:8010/healthz
```

Дальше — UI: войти, сменить пароль, добавить узлы (роли entry/exit/both),
создать выходы, правила и клиентов. Подробные шаги и проверки — `SETUP.md`
§9–§12. Артефакты узлов (Xray, vpn-agent, geodata) уже внутри образа и
копируются в `/data/artifacts` при первом старте.

## 5. Туннели: что происходит внутри

- `PANEL_TUNNELS_ENABLED=true` (задан в `deploy/standalone/docker-compose.yml`).
- `PANEL_TUNNELS_REMOTE_PORT` (по умолчанию 18080) — порт на узле, куда смотрит агент.
- `PANEL_LISTEN_PORT` (по умолчанию 8000) — порт uvicorn, куда форвардит туннель.
- Менеджер читает `servers` из БД, расшифровывает `secret_enc` (пароль или ключ
  SSH), подключается по SSH, убивает зависший 18080 на узле и открывает
  `127.0.0.1:18080 → 127.0.0.1:<PANEL_LISTEN_PORT>`.
- Обрыв → переподключение с backoff до 60 с; рестарт панели → туннели
  переоткрываются автоматически.
- Статус: `GET /api/v1/tunnels` (нужна сессия). Если фича выключена, вернёт
  `"enabled": false`.
- Внешний `deploy/standalone/tunnels.sh` нужен только при
  `PANEL_TUNNELS_ENABLED=false` (например, локальный стенд `start-panel.sh`).

Откуда SSH-креды: при добавлении узла панель сохраняет их в БД. Бэкап выгружает
их в зашифрованный блок `secrets` (парольная фраза), restore перешифровывает под
`ENCRYPTION_KEY` новой панели. Отдельный ключевой файл не переносится.

## 6. Чеклист приёмки

```bash
set -e
curl -fsS http://127.0.0.1:8010/healthz
docker compose -f deploy/standalone/docker-compose.yml ps
docker compose -f deploy/standalone/docker-compose.yml logs --tail=50 app | tail -5
```

1. `/healthz` → `{"status":"ok","db":"ok",...}`.
2. В UI все серверы `online`, ревизия применилась (`Servers` → ревизия).
3. `GET /api/v1/tunnels` → у каждого сервера `state: "up"`.
4. Выходы `up`, клиентские ссылки указывают на entry-узел.
5. Опционально: `scripts/verify-client.py --client <id> --speed` с машины, где
   есть Python и Xray; exit IP должен совпадать с ожидаемым выходом.

## 7. Типовые ошибки

| Симптом | Причина | Что делать |
|---|---|---|
| `invalid_backup` при импорте | неверный `BACKUP_PASSPHRASE` | взять фразу, с которой делали экспорт |
| Узлы `offline`, туннелей нет | старые туннели держат 18080 | погасить их на старой машине (A1.3), подождать 30–60 с |
| `remote port forwarding failed` в логах | sshd узла не отпустил порт | менеджер сам чистит порт; проверить `ss -lntp \| grep 18080` на узле |
| `port is already allocated` | занят 8010 | `--port 8011` и проброс по SSH |
| Контейнер не стартует | нет `.env`/битый ключ | `docker compose ... logs app`, проверить `SECRET_KEY`/`ENCRYPTION_KEY` |
| Панель есть, узлы нет | нет SSH с панели до узла | `ssh root@<node> 'echo ok'` с хоста панели |
| Повторный `migrate.sh` | `deploy/.env` уже существует | скрипт не перезаписывает; для чистого старта `down -v` (удалит БД) |

## 8. Обновление и откат

Обновление (том `/data` сохраняется):

```bash
cd /opt/entry-control-panel
git pull
docker compose -f deploy/standalone/docker-compose.yml up -d --build
curl -fsS http://127.0.0.1:8010/healthz
```

Перед обновлением сделайте бэкап (UI). Откат — на предыдущий коммит/тег:

```bash
git checkout <previous-commit>
docker compose -f deploy/standalone/docker-compose.yml up -d --build
```

Если миграция БД несовместима — restore из бэкапа (см. `docs/MIGRATION.md`).

## 9. Безопасность

- `deploy/.env` — `chmod 600`, не в git; содержит `SECRET_KEY`, `ENCRYPTION_KEY`,
  `BACKUP_PASSPHRASE`.
- Файл бэкапа содержит SSH-креды и REALITY-ключи в зашифрованном виде; хранить
  отдельно от парольной фразы.
- Панель публикуется только на `127.0.0.1`; наружу — через SSH-проброс или
  reverse-proxy с TLS.
- Не запускать две панели, которые держат туннели к одним узлам.
- `PANEL_TUNNELS_ENABLED=false` — единственный случай, когда нужен внешний
  `tunnels.sh` и ключ.

## 10. Куда смотреть дальше

| Файл | Что внутри |
|---|---|
| `docs/MIGRATION.md` | перенос панели, детали backup/restore |
| `SETUP.md` | развёртывание с нуля: VPS, DNS, узлы, выходы, правила |
| `docs/RUNBOOK.md` | деградации, ротация ключей, откат |
| `docs/ARCHITECTURE.md` | компоненты, потоки данных, компилятор |
| `deploy/README.md` | файлы deploy/, артефакты, приёмка |
| `deploy/standalone/docker-compose.yml` | автономный стек |
| `deploy/standalone/migrate.sh` | перенос одним запуском |
| `backend/app/services/tunnels.py` | менеджер обратных туннелей |
