# RUNBOOK — эксплуатация VPN Control Panel

Практические процедуры для одного администратора: диагностика деградаций, откат релиза,
восстановление БД, «узел не удалился», ротация секретов, публикация портов через
Cloudflare-туннели. Развёртывание с нуля — в [SETUP.md](../SETUP.md), устройство — в
[ARCHITECTURE.md](ARCHITECTURE.md).

Обозначения:

```bash
PANEL=https://panel.example.com                 # PUBLIC_BASE_URL
APP=$(docker ps -qf 'name=app' -f status=running | head -n 1)   # контейнер панели
```

## 0. Общие правила

- **Секреты не выводить в терминал/логи.** Пароли и ключи — из менеджера секретов; для
  одноразовой передачи — файлы `0600`, удалять после.
- Все работы, меняющие БД/образ, — в окно обслуживания: панель на время рестарта недоступна,
  VPN при этом продолжает работать (узлы автономны, последняя конфигурация Xray остаётся).
- Источники истины: `deploy/.env` (переменные), `deploy/docker-compose.yml` (инфраструктура),
  `ENCRYPTION_KEY` (расшифровка секретов в БД). Бэкап БД без ключа бесполезен.
- Перед миграциями/обновлением — бэкап (§4) и сохранённый `ENCRYPTION_KEY`.
- Команды compose выполняются из каталога репозитория на хосте Dokploy:
  `docker compose -f deploy/docker-compose.yml --env-file deploy/.env <cmd>` (далее `$COMPOSE`).

## 1. Быстрая проверка состояния

```bash
# 1) сам сервис и БД
curl -fsS "$PANEL/healthz"        # {"status":"ok","db":"ok","version":"..."}  (503 — БД недоступна)

# 2) контейнер и его health
docker ps --filter name=app --format 'table {{.Names}}\t{{.Status}}'
docker inspect -f '{{.State.Health.Status}}' "$APP"   # healthy / starting / unhealthy

# 3) последние логи панели (JSON-строки, без секретов)
docker logs --tail=100 "$APP"

# 4) узлы: статус в UI (Servers) или API
curl -fsS -b cookies.txt "$PANEL/api/v1/servers" | python3 -m json.tool | head -60

# 5) выходы и здоровье
curl -fsS -b cookies.txt "$PANEL/api/v1/exits" | python3 -m json.tool

# 6) последние инциденты
curl -fsS -b cookies.txt "$PANEL/api/v1/incidents" | python3 -m json.tool | head -40

# 7) метрики Prometheus (если задан METRICS_TOKEN)
curl -fsS -H "Authorization: Bearer $METRICS_TOKEN" "$PANEL/metrics" | head

# 8) инциденты: подтверждение и закрытие (нужен X-CSRF-Token из /auth/me)
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -X POST "$PANEL/api/v1/incidents/<id>/ack"
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -X POST "$PANEL/api/v1/incidents/<id>/resolve"

# 9) журнал событий (аудит: входы, изменения, операции с узлами — без секретов)
curl -fsS -b cookies.txt "$PANEL/api/v1/events?limit=50" | python3 -m json.tool | head -80

# 10) полный приёмочный smoke-тест (см. ниже)
#   BASE_URL=... ADMIN=... PASSWORD=... [METRICS_TOKEN=...] bash deploy/scripts/acceptance.sh
```

Логи входа (получить cookie/CSRF для API-команд):

```bash
curl -fsS -c cookies.txt -H 'Content-Type: application/json' \
  -d '{"email":"'"$ADMIN"'","password":"'"$PASSWORD"'"}' "$PANEL/api/v1/auth/login" >/dev/null
CSRF=$(curl -fsS -b cookies.txt "$PANEL/api/v1/auth/me" | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')
```

Полный приёмочный smoke-тест всех публичных и админских сценариев (healthz, auth/CSRF, серверы
и uptime, events/incidents, выходы/сайты/routing, apply+ревизия, клиенты/QR/подписки,
agent-auth) — `deploy/scripts/acceptance.sh`:

```bash
BASE_URL="$PANEL" ADMIN='...' PASSWORD='...' [METRICS_TOKEN='...'] \
  bash deploy/scripts/acceptance.sh
```

Выводит PASS/FAIL/SKIP, exit 1 при FAIL; создаёт временные ресурсы и удаляет их, профиль
маршрутизации восстанавливает. Подробности и ожидаемый результат — SETUP.md §14.0.

## 2. Деградации

### 2.1 Панель недоступна (502/504 от Traefik, `/healthz` не отвечает)

1. `docker ps -a --filter name=app` — контейнер `Restarting`/`Exited`?
2. `docker logs --tail=200 "$APP"`:
   - `migrations_failed` — ошибка Alembic (частая причина: том `/data` не записываем или
     битая миграция). См. §2.8 и §3;
   - `data_dir_not_writable` — см. §2.9;
   - `admin_bootstrapped`/`starting_uvicorn` — старт в порядке.
3. `curl -fsS "$PANEL/healthz"` → 503 `{"db":"error"}`: проверьте диск/том:
   `docker exec -u 0 "$APP" df -h /data`, права `docker exec -u 0 "$APP" ls -la /data`.
4. Traefik: `docker ps --format '{{.Names}}' | grep -i traefik`, логи Traefik содержат
   ошибку маршрута/сертификата; домен должен указывать на `app:8000` (Domains в Dokploy).
5. Перезапуск: Dokploy → Redeploy/Restart либо
   `docker compose -f deploy/docker-compose.yml restart app`.
6. **Пока панель лежит — VPN работает**: узлы на последней ревизии, метрики буферизуются
   (до 24 ч). Не переустанавливайте узлы «на всякий случай».

### 2.2 Узел offline

Нет heartbeat >90 с → статус `offline`, инцидент `critical`, выходы этого узла считаются
недоступными (сайты с их allowlist блокируются — это ожидаемый fail-closed).

```bash
# на узле (SSH):
systemctl status vpn-agent xray --no-pager
journalctl -u vpn-agent -n 100 --no-pager
tail -n 100 ~/config/vpn/log/xray-error.log
curl -fsS -o /dev/null -w '%{http_code}\n' "$PANEL/healthz"     # доступен ли узел до панели

# на панели:
docker logs --tail=100 "$APP" | grep -i "server\|agent" | tail -20
```

Типичные причины и действия:

| Симптом | Причина | Действие |
|---|---|---|
| `Connection refused` к панели | узел потерял сеть/DNS | проверить сеть узла, `getent hosts panel.example.com`, firewall 443 egress |
| 401/403 в логах агента | отозван/неверный agent-token | Servers → сервер → Diagnose/Reapply; при переустановке токен выдаётся заново |
| `xray.service: failed` | невалидный конфиг/нет geodata | `~/config/vpn/bin/xray run -test -c ~/config/vpn/etc/xray.json`, см. §2.5 |
| узел перезагружался | ребут/OVH-миграция | дождаться heartbeat 30–90 с; статус вернётся `online` |
| туннель не `up` | панель не смогла открыть 18080 | `GET /api/v1/tunnels`, логи панели `grep tunnel`; см. `docs/DEPLOY-AGENT.md` §7 |

Если включены панельные туннели (`PANEL_TUNNELS_ENABLED=true`), начинайте с их
состояния: агент не выйдет на связь, пока `GET /api/v1/tunnels` не покажет
`state: "up"`. Это отдельное SSH-плечо панель→узел, не зависящее от Xray.

Если узел недоступен по SSH, но VPN через него работает — не трогайте панель: дождитесь
связи, затем `Reapply`/переустановите.

### 2.3 Узел `degraded` (дрейф конфигурации)

Агент сообщает, что фактический `etc/xray.json`/ревизия не совпадает с утверждённой.

1. `~/config/vpn/bin/xray run -test -c ~/config/vpn/etc/xray.json` — конфиг валиден?
2. Servers → сервер → **Переприменить** (Reapply). Job должен завершиться `applied`.
3. Если повторно `degraded`: `state/state.json` мог сохранить старый sha256 — проверьте
   `sha256sum ~/config/vpn/etc/xray.json`, сравните с ревизией в UI; при сомнении —
   «Переустановить» (Reinstall) с повторным провижинингом (данные узла не затрагиваются,
   ключи REALITY не перегенерируются).

### 2.4 Выход недоступен / сработал fail-closed

Признаки: сайт(ы) с allowlist не открываются, в статистике `routing_blocked`, инцидент
`exit down`, другие сайты через default-выход работают.

1. Exits в UI: `health: down`, `last_check_at`, `last_delay_ms`. Нажать **Проверить** (check).
2. Для exit-узла: SSH → `systemctl status xray`; проверить firewall (entry-IP должен иметь
   доступ к 18443); `ss -lntp | grep 18443`.
3. Для внешнего прокси: проверьте креды/баланс провайдера, фактический exit-IP
   (Exits → check): при несовпадении ожидаемого IP или стране RU выход автоматически `down`.
4. **Fail-closed работает как задумано**: пока ни один разрешённый выход не `up`, трафик сайта
   блокируется и не уходит ни на default, ни напрямую. Не добавляйте site rule на «любой
   выход» — исправьте конкретный выход.
5. Восстановление: включить резервный выход в allowlist (порядок важен: первый — основной),
   дождаться health-check (30 с) или нажать check; приложение подхватит маршрут автоматически
   после новой ревизии (Apply).
6. Проверка изнутри entry:
   ```bash
   ~/config/vpn/bin/xray api bi --server=127.0.0.1:10085 bal-default   # состояние балансировщика
   tail -f ~/config/vpn/log/access.log | grep -E '\[vless-in -> (block|exit-)'
   ```

### 2.5 Ревизия `failed` / `apply failed`

1. Jobs в UI: какой узел и шаг упал, текст ошибки.
2. На узле: `~/config/vpn/bin/xray run -test -c ~/config/vpn/etc/xray.json` — если файл
   откатился, конфиг текущий валиден; причина в предыдущем файле (смотрите `state/apply.log`).
3. Устраните причину (частые: отсутствуют `geoip.dat`/`geosite.dat`, несовместимая версия
   Xray, битый shortId/UUID, занят порт).
4. Сделайте Apply ещё раз (создаст новую ревизию). Агент сам откатывается на предыдущий
   конфиг, поэтому VPN не должен лечь целиком; если лёг — верните предыдущую ревизию из UI
   (история ревизий) и Apply.

### 2.6 RU-трафик пошёл через VPN

1. Клиент должен использовать **умный профиль** (QR подписки `/sub/{token}`), а не только
   `vless://` — в умном профиле RU-домены/IP → `direct` на устройстве.
2. В режиме полного туннеля RU идёт напрямую с entry-узла (это ожидаемо и подписано в UI).
3. Проверка маршрута на панели: Sites → «Проверить маршрут» для `yandex.ru` → должно быть
   `ru_direct`. Если нет — проверьте, что клиент/компилятор не перекрыли RU-правило
   (API отклоняет такие site rules с `ru_direct_locked`).
4. На клиенте убедитесь, что включён режим «умный профиль» (sing-box/Clash), а не «весь трафик
   через прокси».

### 2.7 Клиент не подключается

1. Активен ли клиент в UI (не `limit reached`/disabled), не удалён ли.
2. Ссылка/QR выпущены для entry-узла; у узла роль `entry`/`both` и статус `online`.
3. На entry: `systemctl status xray`, `ss -lntp | grep :443`; в access-логе — `rejected`
   (не тот UUID/shortId) или ничего (трафик не доходит — сеть/провайдер/порт).
4. Проверьте `xray run -test` и совпадение REALITY `pbk`/`sid`/`sni` в ссылке с конфигом
   (Servers → сервер → REALITY).
5. После смены REALITY-ключей/домена ссылки пересчитываются — раздайте клиенту новую.

### 2.8 Контейнер не поднялся из-за миграций

1. `docker logs "$APP"` содержит `migrations_failed`/`alembic`-ошибку.
2. Том `/data` записываем (см. §2.9), место есть (`df -h`).
3. Попробуйте `alembic current`/`upgrade head` вручную:
   ```bash
   docker compose -f deploy/docker-compose.yml run --rm --no-deps app alembic current
   docker compose -f deploy/docker-compose.yml run --rm --no-deps app alembic upgrade head
   ```
4. Если миграция сломана — откат на предыдущий образ (см. §3) и восстановление БД из бэкапа
   (§4). Не редактируйте таблицы вручную без бэкапа.

### 2.9 `data_dir_not_writable` / permission denied

Том создан root-ом, а контейнер работает под UID 10001:

```bash
VOL=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$APP")
docker run --rm -u 0 -v "$VOL":/data busybox chown -R 10001:10001 /data
docker restart "$APP"
```

### 2.10 Порт 443 заблокирован, остальные порты узла живы

Симптом: у части клиентов (обычно из РФ) перестаёт подключаться именно «основной» профиль
TCP + Vision :443 — соединение висит, — при этом SSH и остальные порты того же узла отвечают,
xray активен, а с зарубежного хоста 443 открыт. Это точечная блокировка пары IP:443 (DPI/РКН),
а не отказ узла: панель, exit и ключи REALITY тут ни при чём.

1. Servers → узел → блок «Транспорт входа»: панель каждые `ENTRY_HEALTH_INTERVAL_SECONDS`
   (по умолчанию 120 с) TCP-пробует 443 / 2096 / 2053 / 8443 со своего хоста. Бейдж
   «недоступен с панели» = порт заблокирован, статус узла при этом остаётся `online`.
2. Панель сама выдаёт резервный доступный профиль: в QR/ссылках/подписке рекомендованный
   вариант идёт первым (по умолчанию XHTTP :2053), «умный профиль» sing-box/Clash — TCP :2096.
   В Incidents появляется `entry_port_down` (warning); он закрывается автоматически, когда
   порт снова отвечает.
3. Чтобы закрепить резервный порт (IP надолго под блокировкой) — выберите «Основной профиль
   для ссылок и QR» на странице узла, либо:
   ```bash
   curl -X PATCH "$BASE_URL/api/v1/servers/$SERVER_ID" -H "X-CSRF-Token: $CSRF"         -H 'Content-Type: application/json' -d '{"preferred_variant":"xhttp"}'
   ```
   После этого новые ссылки/QR/подписки всегда на этом порту, даже если 443 оживёт.
4. Раздайте клиентам новый QR или ссылку подписки: старые ссылки на 443 продолжат ломаться,
   пока блокировку не снимут.
5. Устойчивое лечение — сменить IP узла (новый VPS) или перевести группу на другой entry:
   блокировка привязана к паре IP:порт, переезд на другой адрес возвращает 443.
6. Быстрая проверка снаружи:
   ```bash
   # из РФ: таймаут = блок, «Connection refused» = xray не слушает
   timeout 5 bash -c 'cat < /dev/null > /dev/tcp/<ip-узла>/443' && echo open || echo blocked
   # с другого узла/из-за рубежа: должно быть open
   ssh root@<другой-узел> 'nc -vz <ip-узла> 443'
   ```

## 3. Откат релиза

**Важно:** миграции Alembic применяются вперёд; автоматический `downgrade` при откате не
выполняется. Если новая версия добавила миграцию, старый код может не прочитать схему —
сначала сделайте бэкап (§4) и предпочтите восстановление БД.

Dokploy:

1. Сервис → **Deployments** (история последних деплоев).
2. Выберите предыдущий успешный деплой → **Redeploy** (или переключите branch/commit на
   предыдущий и Deploy).
3. Дождитесь `healthy` и `curl -fsS "$PANEL/healthz"`.
4. Проверьте: вход в панель, Servers (статусы), Exits, Apply новой ревизии не требуется —
   конфиги узлов не меняются при откате панели.

Самостоятельный compose (без Dokploy):

```bash
# на хосте репозитория: переключитесь на предыдущий тег/коммит (git — на вашей машине/хосте)
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

Откат **конфигурации узлов** (ревизии маршрутизации) — отдельно: Routing → история ревизий →
выбрать рабочую → Apply. Это не требует отката образа.

## 4. Бэкап и восстановление БД

### 4.1 SQLite (по умолчанию)

Скрипт делает консистентный снимок через `VACUUM INTO` без остановки контейнера:

```bash
mkdir -p /root/panel-backups && chmod 700 /root/panel-backups
bash deploy/scripts/backup-sqlite.sh "/root/panel-backups/app-$(date -u +%Y%m%dT%H%M%SZ).db"
# проверка целостности на хосте:
python3 -c "import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute('PRAGMA integrity_check').fetchone())" \
  /root/panel-backups/app-*.db
```

Храните отдельно: **`ENCRYPTION_KEY`** (без него секреты не расшифровать) и сам бэкап.
Рекомендуемая частота: ежедневно + перед каждым обновлением; хранить 14–30 дней вне сервера.

Восстановление:

```bash
APP=$(docker ps -qf 'name=app' -f status=running | head -n 1)
VOL=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$APP")
IMG=$(docker inspect -f '{{.Config.Image}}' "$APP")
docker stop "$APP"
# архив кладём в /data как app.db, сбрасываем WAL/SHM, возвращаем владельца 10001
docker run --rm -u 0 --entrypoint sh -v "$VOL":/data -v "$PWD/panel-backup.db":/backup/app.db:ro "$IMG" \
  -c 'cp /backup/app.db /data/app.db && rm -f /data/app.db-wal /data/app.db-shm && chown 10001:10001 /data/app.db'
docker start "$APP"
docker logs --tail=50 "$APP"          # migrations_applied + starting_uvicorn
curl -fsS "$PANEL/healthz"
```

БД должна быть от той же версии схемы (entrypoint применит недостающие миграции вперёд).

### 4.2 PostgreSQL (profile `postgres`)

```bash
# бэкап
docker exec -i $(docker ps -q -f name=db | head -1) pg_dump -U vpn -d vpn -Fc > /root/panel-backups/vpn-$(date -u +%Y%m%d).dump
# восстановление (app остановлен)
docker compose -f deploy/docker-compose.yml --env-file deploy/.env stop app
cat /root/panel-backups/vpn-YYYYMMDD.dump | docker exec -i $(docker ps -q -f name=db | head -1) pg_restore -U vpn -d vpn --clean --if-exists
docker compose -f deploy/docker-compose.yml --env-file deploy/.env start app
```

## 5. «Узел не удалился» (`delete_pending`)

Удаление требует SSH: если узел недоступен, запись остаётся в `delete_pending`, и это
правильно — нельзя «забыть» настроенный узел. Порядок:

1. Проверьте SSH вручную: `ssh -p <port> <user>@<host> 'echo ok'`.
2. Если SSH восстановился — повторите удаление в UI (кнопка «Повторить»).
3. Если узел недоступен навсегда (провайдер удалил VPS) — **принудительное удаление записи**:
   UI «Удалить запись (force)» с предупреждением либо API:
   ```bash
   curl -X DELETE -b cookies.txt -H "X-CSRF-Token: $CSRF" \
     "$PANEL/api/v1/servers/<id>?force=true"
   ```
4. Если VPS жив, но панель его не видит — очистите узел вручную (после этого force-delete):
   ```bash
   ssh <user>@<host> 'bash -s' <<'EOF'
   set -e
   systemctl disable --now vpn-agent 2>/dev/null || true
   systemctl disable --now xray 2>/dev/null || true
   rm -f /etc/systemd/system/vpn-agent.service /etc/systemd/system/xray.service
   systemctl daemon-reload || true
   systemctl reset-failed || true
   rm -rf "$HOME/config/vpn"
   # снять правила, добавленные провижинингом (ufw):
   for p in 443/tcp 18443/tcp; do ufw delete allow "$p" 2>/dev/null || true; done
   echo "cleanup done"
   EOF
   ```
5. Проверка «чисто»: `$HOME/config/vpn` отсутствует, `systemctl status xray` — `not-found`,
   правила ufw для 443/18443 удалены.
6. После force-delete **обязательно** почистите узел вручную, если он ещё существует:
   иначе на нём останется рабочий Xray с конфигом и ключами.

## 6. Ротация секретов

### 6.1 Пароль администратора

- Штатно: Настройки → Сменить пароль (минимум 12 символов; остальные сессии инвалидируются).
- `.env`/Dokploy `PASSWORD` после первого запуска **ни на что не влияет** (bootstrap только
  на пустой БД) — менять его там бессмысленно и небезопасно.
- Забыли пароль / нет доступа — сброс одноразовым скриптом (приложение остановлено):

```bash
read -rsp "Новый пароль: " NEW_ADMIN_PASSWORD; echo
export NEW_ADMIN_PASSWORD
docker compose -f deploy/docker-compose.yml run --rm --no-deps --entrypoint python app -c '
import asyncio, os
from sqlalchemy import select
from app.core.config import get_settings
from app.core.db import init_engine, get_session_factory
from app.core.security import hash_password
from app.models.auth import User

async def main():
    init_engine(get_settings())
    async with get_session_factory()() as db:
        user = (await db.scalars(select(User))).first()
        if user is None:
            raise SystemExit("no admin user in database")
        user.password_hash = hash_password(os.environ["NEW_ADMIN_PASSWORD"])
        user.must_change_password = True
        await db.commit()
        print("password reset for", user.email)

asyncio.run(main())
'
unset NEW_ADMIN_PASSWORD
```

### 6.2 `SECRET_KEY`

Инвалидирует все сессии (самый простой способ «выкинуть всех»):

1. `openssl rand -hex 32` → новое значение в `deploy/.env` / Dokploy Environment.
2. Redeploy/перезапуск app. Все браузеры — на login; узлы не затронуты.
3. Причина смены (компрометация) — зафиксировать в журнале событий панели.

### 6.3 `ENCRYPTION_KEY` (шифрует SSH/REALITY-секреты в БД)

Ключ нельзя просто заменить — старые значения перестанут расшифровываться. Процедура:

1. Сгенерируйте новый ключ:
   `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
2. Положите старый ключ в файл `deploy/.tmp/old.key` (`chmod 700 deploy/.tmp; chmod 600`),
   новый — в `deploy/.env` / Dokploy Environment.
3. Остановите панель:
   `docker compose -f deploy/docker-compose.yml --env-file deploy/.env stop app`.
4. Перешифруйте БД (одноразовый контейнер с новым ключом из env):
   ```bash
   docker compose -f deploy/docker-compose.yml --env-file deploy/.env run --rm --no-deps \
     --entrypoint python \
     -v "$PWD/deploy/scripts:/scripts:ro" \
     -v "$PWD/deploy/.tmp/old.key:/run/secrets/old.key:ro" \
     app /scripts/rotate-encryption-key.py
   # ожидаемый вывод: rotate-encryption-key: OK, re-encrypted fields: N
   ```
5. Удалите `deploy/.tmp/old.key`; запустите app.
6. Проверьте: вход, Servers (карточки без ошибок расшифровки), Exits, Apply новой ревизии,
   провижининг/переприменение на одном узле.
7. Старый ключ уничтожьте в менеджере секретов; в истории git/логах его быть не должно.

### 6.4 `METRICS_TOKEN`

Новый токен в `.env` → redeploy; обновите конфиг Prometheus/Grafana. Пустое значение =
`/metrics` закрыт.

### 6.5 SSH-креды узлов и agent-токены

- SSH-пароль/ключ узла: Servers → сервер → «Переустановить» не нужен; при смене кредов
  обновите запись (через провижининг/повторное добавление) либо смените пароль на узле и
  обновите секрет в панели штатным действием.
- Agent-token: отзывается/выдаётся заново при «Переустановить» (Reinstall); старый токен
  после этого недействителен. Токен хранится на узле в `~/config/vpn/etc/agent.json` (0600).
- Подписки клиентов: токен `/sub/{token}` отзывается вместе с клиентом; при подозрении на
  утечку удалите клиента и создайте нового (UUID и токен новые).

### 6.6 Ключи MCP

- Выдача (в окружении панели; без `--scopes` — `*:read`):
  `docker compose -f deploy/docker-compose.yml --env-file deploy/.env run --rm --no-deps --entrypoint python app -m app.mcp.keys create --name "agent" --scopes "servers:read,clients:write"`.
  Ключ `mcp_<id>_<secret>` печатается один раз; в БД хранится только sha256. Храните ключ
  в менеджере секретов, передавайте агенту заголовком `Authorization: Bearer mcp_<id>_<secret>`,
  не пишите в репозиторий и логи.
- Список: `... -m app.mcp.keys list` (id, name, scopes, created_at, last_used_at, revoked_at,
  active) или Настройки → «MCP-ключи» (read-only, `GET /api/v1/mcp-keys`).
- Отзыв при компрометации или ротации: `... -m app.mcp.keys revoke --id <id>`. Отозванный ключ
  сразу получает 401 на следующем запросе; при необходимости выдайте новый. Redeploy не нужен.
- Изменения через MCP видны в журнале аудита как `mcp.<tool>` с `actor=agent:<key_id>`; ключи
  и секреты в логи не попадают.
- Лимит запросов на ключ — `MCP_RATE_LIMIT_REQUESTS` / `MCP_RATE_LIMIT_WINDOW_SECONDS`
  (по умолчанию 120 за 60 с); превышение — 429 `rate_limited` с `Retry-After`.
  Подключение, scopes и каталог инструментов — [MCP.md](MCP.md).

## 7. Обновление Xray, geodata и агента

- Версия Xray пинится (`XRAY_VERSION`, сейчас 26.11.9) и проверяется на узле. Порядок:
  бэкап БД → обновить артефакты в `/data/artifacts` → «Переустановить» узлы по одному →
  `xray run -test` на узле → канареечный домен → остальные узлы.
- geodata (`geoip.dat`, `geosite.dat`) обновляйте с сохранением sha256 и предыдущей копии;
  после обновления — `xray run -test` и проверка RU-direct/allowlist через «Проверить маршрут».
- Агент: новый бинарник `vpn-agent-linux-amd64` в `/data/artifacts` → «Переустановить»
  (или команда `update_agent` в heartbeat-командах). Несовпадение версий видно в UI.
- После обновления любого узла панель должна получить heartbeat и `applied`-ревизию.

## 8. Сбор диагностики для разбора

```bash
# панель
docker logs --tail=500 "$APP" > /root/diag-panel.log 2>&1
curl -fsS "$PANEL/healthz" >> /root/diag-panel.log
docker inspect "$APP" > /root/diag-container.json

# узел (SSH): версии, юниты, конфиг-тест, последние логи
ssh <user>@<host> 'bash -s' <<'EOF' > /root/diag-node.log 2>&1
set +e
hostname; uname -a; uptime
systemctl status vpn-agent xray --no-pager
~/config/vpn/bin/vpn-agent diagnose || true
~/config/vpn/bin/xray run -test -c ~/config/vpn/etc/xray.json
tail -n 200 ~/config/vpn/log/xray-error.log
ls -la ~/config/vpn/etc ~/config/vpn/state
EOF
```

Секреты не попадают в эти логи (конфиг Xray не содержит приватных ключей клиентов, но
содержит privateKey REALITY — не публикуйте `diag-node.log` без редактирования; `etc/xray.json`
лучше передавать только доверенным лицам).

## 9. Cloudflare-туннели (раздел «Туннели»)

Публикация локального порта сервера наружу постоянным HTTPS-адресом через Cloudflare Tunnel.
Это не служебные reverse-SSH туннели панели (`GET /api/v1/tunnels`, `docs/DEPLOY-AGENT.md` §5):
раздел «Туннели» работает с `/api/v1/cloudflare-tunnels` (контракт — `docs/INTERFACES.md`
§2.3.1). Ниже — операции через API; UI-страница раздела в разработке (`tasks.md` 3.1–3.4).

Семантика:

- **Remotely-managed туннели (`config_src=cloudflare`).** Ingress живёт в Cloudflare
  (`PUT /accounts/{id}/cfd_tunnel/{tunnel_id}/configurations`), а на узле остаётся только
  `cloudflared`, `/etc/cloudflared/token.env` (0600) и юнит `cloudflared.service`
  (`cloudflared tunnel --no-autoupdate run`); `config.yml` и `credentials.json` больше не
  создаются. Поэтому тот же туннель можно поднять где угодно по токену — см. §9.10.
- **Server-туннель** (`server_id` задан): один Cloudflare-туннель на сервер, каждый туннель
  панели — строка ingress (`hostname → origin`) плюс CNAME в зоне; systemd-сервис на сервере один.
- **External-туннель** (`server_id: null`): Cloudflare-туннель, DNS и ingress создаются, SSH не
  используется; коннектор оператор запускает на своём компьютере или любой машине. До запуска
  коннектора статус — `awaiting_connector` (это не ошибка).
- Строки, созданные первой версией раздела, остаются `config_src=local`: `config.yml` и
  `credentials.json` на узле, прежнее поведение; команда коннектора для них — 409
  `connector_not_supported` («пересоздайте туннель»).
- Адрес — `<slug>.<зона>`: `slug` из имени (транслит, дефисы), при занятом имени в панели или
  занятой DNS-записи — числовой суффикс (`-2`, `-3`). Адрес постоянный: pause/resume/stop его
  не меняют.
- Статусы: `creating`, `active`, `degraded`, `awaiting_connector`, `paused`, `stopped`, `deleting`,
  `cleanup_required`. `active` значит «коннектор зарегистрирован в Cloudflare **и** адрес отвечает
  не-5xx кодом»; `degraded` — коннектор есть, но origin не отвечает (причина в `error`);
  `awaiting_connector` — external-туннель опубликован, но коннектор ещё не подключён (не ошибка).
- Создание, удаление, повтор очистки и операции с коннекторами — фоновые задачи (`tunnel_create`,
  `tunnel_delete`, `tunnel_cleanup`, `tunnel_connector_add`, `tunnel_connector_remove`), прогресс —
  `GET /api/v1/jobs/{id}` или SSE `/api/v1/jobs/{id}/stream`; pause/resume/stop синхронные и для
  remotely-managed туннелей меняют ingress в Cloudflare (SSH нужен только `stop` server-туннеля).

### 9.1 Токен Cloudflare

Токен один на панель (singleton `cloudflare_settings`, id=1). Cloudflare Dashboard →
My Profile → API Tokens → Create Token; права:

| Тип | Право | Зачем |
|---|---|---|
| Account | Cloudflare Tunnel: Edit | создание/удаление туннеля (`/accounts/{id}/cfd_tunnel`) |
| Zone | DNS: Edit | CNAME на `<tunnel-id>.cfargotunnel.com` |
| Zone | Zone: Read | проверка токена, выбор зоны и аккаунта |

Zone Resources — зона, в которой публикуются адреса; Account Resources — её аккаунт.

Сохранение (нужны cookie и `X-CSRF-Token`, см. §1):

```bash
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"api_token":"<TOKEN>"}' "$PANEL/api/v1/cloudflare-tunnels/settings"
```

- Токен проверяется через `GET /user/tokens/verify`; зона — переданная/сохранённая `zone_id`
  либо первая активная из `/zones`, `account_id` берётся из зоны.
- Хранится зашифрованным (`ENCRYPTION_KEY`), API отдаёт только `****abcd`; в аудите —
  событие `cloudflare_token_saved` с `api_token_last4`, без значения токена.
- Ошибки: `cloudflare_token_missing` (токен не передан и не сохранён), `cloudflare_token_invalid`
  (Cloudflare отклонил токен), `cloudflare_zone_not_found` (у токена нет доступной зоны/аккаунта).
- Состояние: `GET /api/v1/cloudflare-tunnels/settings` (`configured`, `token_valid`,
  `last_checked_at`, `last_error`, `zone_name`, `account_id`) и `POST .../settings/check`.
- Без валидного токена создание блокируется (`cloudflare_token_missing` /
  `cloudflare_token_invalid`); удаление и повтор очистки работают и с невалидным токеном, чтобы
  можно было снять созданные ресурсы.
- После смены `ENCRYPTION_KEY` (§6.3) токен пересохраните: расшифровка старого невозможна,
  создание будет отвечать `cloudflare_token_invalid`.

### 9.2 SSH-доступ к серверу

Server-туннели ставятся и управляются по SSH теми же кредами, что и провижининг (`servers.ssh_*`,
секрет зашифрован в БД, задаётся в карточке сервера). External-туннелю SSH не нужен вообще: панель
создаёт ресурсы в Cloudflare, а `cloudflared` запускается на машине оператора (§9.10).

- Пользователь `ssh_user` — root или с `sudo -n` **без пароля**: операции с `cloudflared` и
  systemd идут через `sudo -n`.
- Аутентификация — ключ или пароль, порт `ssh_port`, как в карточке.
- С сервера нужен исходящий HTTPS: `github.com` (скачивание `cloudflared-linux-{amd64,arm64}`
  через curl/wget, архитектура сверяется по `uname -m`) и Cloudflare (создание туннеля,
  работа `cloudflared`). Входящие порты открывать не нужно — `cloudflared` подключается сам.
- Кнопка «Проверить подключение» (`tasks.md` 2.2) ещё не сделана: доступность проверяется
  косвенно — `GET /api/v1/cloudflare-tunnels/ports?server_id=N` (SSH + `ss -lntp`) или preflight.
- Недоступный SSH: при создании задача падает (`host_unreachable`, `auth_failed`,
  `ssh_command_failed`), при pause/resume/stop — 502 и прежний статус туннеля.

### 9.3 Создание

```bash
# 1) порты сервера: системные (<1024 и sshd/systemd/xray/vpn-agent/cloudflared/dockerd) отфильтрованы
curl -fsS -b cookies.txt "$PANEL/api/v1/cloudflare-tunnels/ports?server_id=3" | python3 -m json.tool

# 2) создание — фоновой задачей; порт можно ввести вручную, если в списке его нет
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"name":"Ассистент","server_id":3,"port":8088}' "$PANEL/api/v1/cloudflare-tunnels"
# → {"tunnel":{"id":7,"status":"creating",...},"job_id":42,"status":"queued"}

# внешний туннель (компьютер, ноды панели не нужны): server_id не передаётся
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"name":"Ноутбук","port":8088}' "$PANEL/api/v1/cloudflare-tunnels"

# 3) прогресс и результат
curl -fsS -b cookies.txt "$PANEL/api/v1/jobs/42" | python3 -m json.tool
curl -fsS -b cookies.txt "$PANEL/api/v1/cloudflare-tunnels/7" | python3 -m json.tool
```

Шаги задачи: туннель в Cloudflare с `config_src=cloudflare` → токен коннектора → CNAME →
ingress-правила (`PUT configurations`) → для server-туннеля SSH: установка `cloudflared`
(`/usr/local/bin/cloudflared`) и запуск юнита по токену. Валидация: `invalid_name`,
`invalid_request`, `invalid_port` (>65535), `invalid_origin_url`, `port_reserved` (<1024 для
server-туннеля без `origin_url`; external-туннель не ограничен), `server_not_found`,
`server_unavailable`, `tunnel_name_taken` (имя уникально в пределах сервера или среди external),
а также `cloudflare_token_missing`/`cloudflare_token_invalid`/`cloudflare_zone_missing`
(настройки §9.1).

Ошибка на любом шаге откатывает созданное; туннель не остаётся `active`. Если откат сам не
удался — запись переходит в `cleanup_required` (§9.6). Пока задача не завершена, `hostname`/`slug`
предварительные (имя могло получить суффикс) — перечитайте туннель после `done`.

После запуска cloudflared задача делает post-flight (шаг `verify`): ждёт до 20 с коннектор в
Cloudflare и до трёх раз запрашивает `https://<hostname>/` (таймаут 10 с). Задача в любом случае
завершается `succeeded`, а её `result` содержит `status` и `warning`: если адрес не ответил —
туннель `degraded` («Не отвечает»), причина в `error` и в журнале операций (шаг `degraded`).
Это нормально, пока на порту не запущено приложение (см. §9.9).

На сервере (server-туннель): `systemctl status cloudflared`, `/etc/cloudflared/token.env` (0600,
`TUNNEL_TOKEN=...`) и `/etc/systemd/system/cloudflared.service`; сервис перезапускается только при
изменении токена или юнита. `config.yml` и `credentials.json` не создаются: ingress — в Cloudflare.
External-туннель завершается шагом `awaiting_connector`: адрес уже опубликован, коннектора ещё нет
(§9.10).

### 9.4 Приостановка, возобновление, остановка

```bash
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"action":"pause"}' "$PANEL/api/v1/cloudflare-tunnels/7/actions"   # pause|resume|stop
```

| Действие | Что делает (remotely-managed) | Допустимо из | Статус после |
|---|---|---|---|
| `pause` | убирает маршрут из ingress в Cloudflare (остаётся `http_status:404`), DNS сохранён, остальные туннели сервиса живы; запросы к адресу получают 404 | `active`, `degraded`, `awaiting_connector` | `paused` |
| `resume` | возвращает маршрут в ingress, для server-туннеля поднимает сервис по токену; адрес тот же; статус пересчитывается проверкой | `paused`, `stopped` | `active`/`degraded`/`awaiting_connector` |
| `stop` (server) | `systemctl stop cloudflared` на сервере: **все** опубликованные туннели сервера → `stopped` | `active`, `degraded`, `awaiting_connector`, `paused` | `stopped` |
| `stop` (external) | снимает маршрут из ingress (коннектор на чужой машине панель не остановит) | `active`, `degraded`, `awaiting_connector`, `paused` | `stopped` |

- `stop` server-туннеля гасит общий сервис, поэтому недоступны все туннели этого сервера
  (приостановленные остаются `paused`).
- `resume` остановленного туннеля поднимает сервис и возвращает в работу остальные
  `stopped`-туннели сервера — их маршруты снова попадают в ingress.
- DNS при pause/stop сохраняется: адрес не меняется.
- `config_src=local` (старые строки) — прежнее поведение через `config.yml` на узле.
- Недопустимое состояние — 409 `invalid_state`; недоступный SSH (только `stop` server-туннеля) —
  502, статус не меняется.

### 9.5 Удаление

```bash
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -X DELETE \
  -d '{"confirm_name":"Ассистент"}' "$PANEL/api/v1/cloudflare-tunnels/7"
# → {"tunnel_id":7,"job_id":43,"status":"deleting"}
```

Задача `tunnel_delete` (remotely-managed): DNS-запись → ingress-маршрут (или полное снятие
сервиса, если туннель последний у этого Cloudflare-туннеля: `systemctl disable --now`, удаление
юнита и `token.env`) → юниты и записи всех дополнительных коннекторов (§9.10) →
`DELETE /accounts/{id}/cfd_tunnel/{id}/connections` → удаление Cloudflare-туннеля (только для
последнего) → запись из панели. Для `config_src=local` — прежний порядок с `config.yml` и
`credentials.json`. Нужно точное имя (`confirm_mismatch`), статусы `deleting`/`creating` — 409
`invalid_state`.

Освободившийся адрес переиспользуется: новый туннель с тем же именем получит тот же `slug`,
если DNS-запись свободна.

**Удаление сервера туннели не чистит.** Uninstall снимает только `~/config/vpn` и юниты
`xray`/`vpn-agent`; `cloudflared` и Cloudflare-туннель/DNS остаются. Порядок: сначала удалить все
туннели сервера (дождаться `succeeded` их задач), затем сервер. `force=true` удаляет запись
сервера сразу — туннели исчезают из БД каскадом, а ресурсы в Cloudflare остаются сиротами:
чистить вручную (Zero Trust → Networks → Tunnels и DNS-запись зоны).

### 9.6 «Требует очистки» (`cleanup_required`) и повтор

Статус ставится при частичной очистке: Cloudflare API недоступен или отклонил запрос, SSH к
серверу не работает, ingress не перезаписался. Запись не удаляется, хранит `error` и видна в
списке.

```bash
# какие шаги не прошли
curl -fsS -b cookies.txt "$PANEL/api/v1/cloudflare-tunnels/7/operations?limit=50" | python3 -m json.tool

# повтор идемпотентной очистки
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -X POST \
  "$PANEL/api/v1/cloudflare-tunnels/7/cleanup"   # → {"tunnel_id":7,"job_id":44}
```

- Повтор безопасен: уже удалённые DNS/сервис/туннель пропускаются.
- `409 cleanup_not_required` — туннель в другом статусе, повторять нечего.
- Ориентируйтесь на шаги в журнале: `dns_removed`, `service_removed`, `ingress_removed`,
  `connector_removed`, `cloudflare_tunnel_removed`, `cleanup_required` — при частичном сбое,
  например, DNS уже удалён, а ingress ещё нет.
- Без валидного токена или без SSH ресурс останется: восстановите доступ и повторите очистку.

### 9.7 Пример: вебхук Telegram

1. На сервере поднят обработчик бота, слушающий локальный порт: ingress смотрит на
   `http://127.0.0.1:<port>`, поэтому удобнее `127.0.0.1:8088`, а не внешний интерфейс.
2. Туннель на этот порт создан через API (§9.3); когда задача `tunnel_create` завершилась
   `succeeded`, поле `url` туннеля — `https://assistant.example.com` (сверьте фактический адрес
   в `GET` туннеля: возможен числовой суффикс).
3. Проверка снаружи и установка вебхука:

```bash
curl -fsS -o /dev/null -w '%{http_code}\n' "https://assistant.example.com/healthz"

BOT_TOKEN='<token>'; WEBHOOK_SECRET='<random>'
curl -fsS "https://api.telegram.org/bot$BOT_TOKEN/setWebhook" \
  -d "url=https://assistant.example.com/telegram/webhook" \
  -d "secret_token=$WEBHOOK_SECRET"
curl -fsS "https://api.telegram.org/bot$BOT_TOKEN/getWebhookInfo" | python3 -m json.tool
```

Обработчик должен проверять заголовок `X-Telegram-Bot-Api-Secret-Token` со значением
`WEBHOOK_SECRET` — туннель аутентификацию не добавляет (§9.8). Признак рабочего вебхука: ответ
200 и пустой `last_error_message` в `getWebhookInfo`.

### 9.8 Риски публикации портов

- **Публикуется любой локальный сервис без аутентификации.** Cloudflare Tunnel авторизацию не
  добавляет: кто знает адрес, тот дотягивается до сервиса на `127.0.0.1:<port>` — с его логикой
  и незакрытыми эндпоинтами. Публикуйте только нужные порты и включайте аутентификацию в самом
  сервисе (секрет вебхука, токен, basic auth, Cloudflare Access).
- Адрес предсказуем (`<slug>.<зона>`) и постоянен — на секретность URL не рассчитывайте.
- Не публиковать: панель (`PANEL_LISTEN_PORT`, по умолчанию 8000), Xray и агент, SSH, БД,
  Docker API. Порты <1024 API отклоняет (`port_reserved`), процессы `sshd`, `systemd*`, `xray`,
  `vpn-agent`, `cloudflared`, `dockerd`/`containerd` отфильтрованы из списка портов.
- Публикация порта не открывает остальные порты сервера, но компрометация опубликованного
  сервиса — это доступ к его данным и окружению; держите обработчик под отдельным
  пользователем/контейнером.
- Лишние маршруты убирайте: `pause` на время простоя, удаление — когда сервис больше не нужен.
  Аудит — `GET /api/v1/events` (события `cloudflare_tunnel_*`) и журнал операций туннеля.

### 9.9 «502 при зелёном статусе»

Признак: в панели туннель `active`, а `https://<hostname>/` отдаёт 502/530/1033 (Cloudflare до
коннектора дошёл, но origin на `127.0.0.1:<port>` узла не ответил). Так бывает, если приложение
упало или слушает другой порт — туннель и DNS при этом исправны.

1. `POST /api/v1/cloudflare-tunnels/{id}/check` (или кнопка «Проверить» в списке) — статус станет
   `degraded` и в `error` появится причина: нет коннектора, нет HTTP-ответа или
   «Origin не отвечает на порту N узла: HTTP 502».
2. На узле: `systemctl status cloudflared`, затем `ss -lntp | grep :<port>` и
   `curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:<port>/` — код 000/refused значит, что
   сервис не запущен или слушает не тот порт.
3. Запустите приложение на нужном порту (или создайте туннель на фактический порт) и нажмите
   «Проверить» — статус вернётся в `active`, `error` очистится. Пересоздавать туннель не нужно:
   адрес и DNS не менялись.
4. Журнал: `GET /api/v1/cloudflare-tunnels/{id}/operations?limit=50` — шаг `verify` показывает,
   что именно не прошло; планировщик перепроверяет `active`/`degraded` раз в 5 минут, так что после
   починки статус обновится и без ручного нажатия.

Предупреждение в мастере создания («Порт N не отвечает по HTTP — адрес вернёт 502») — та же
проверка до создания (`POST /api/v1/cloudflare-tunnels/probe`), она не блокирует создание.
Для external-туннеля статус `awaiting_connector` означает ровно это: маршрут опубликован,
приложение ещё не поднято вместе с коннектором (§9.10).

### 9.10 Коннектор на компьютере или любом сервере

Remotely-managed туннель поднимается одной командой на любой машине: ingress и DNS уже в
Cloudflare, коннектору нужен только токен. Панель отдаёт токен и готовые команды:

```bash
# нужны cookie и X-CSRF-Token (см. §1)
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -X POST \
  "$PANEL/api/v1/cloudflare-tunnels/7/connector-command" | python3 -m json.tool
# → {"tunnel_id":7,"hostname":"assistant.example.com","origin_url":"http://127.0.0.1:8088",
#    "token":"eyJhIjoi...","commands":{"docker":"...","docker_compose":"...",
#    "linux_systemd":"...","windows":"...","macos":"..."},"notes":[...]}
```

Токен приходит **только** в этом ответе (в БД он зашифрован Fernet); в журнал операций и в аудит
попадает лишь факт запроса (`cloudflare_tunnel_connector_command`). Не публикуйте его.

| Платформа | Что выполнить |
|---|---|
| Linux (сервер/ПК) | `curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared && cloudflared service install <TOKEN>` → `systemctl status cloudflared` |
| Docker | `docker run -d --name cloudflared-<slug> --restart unless-stopped --network host cloudflare/cloudflared:latest tunnel --no-autoupdate run --token <TOKEN>` |
| Docker Compose | сервис из `commands.docker_compose` (тот же образ, `network_mode: host`) |
| Windows | `cloudflared.exe service install <TOKEN>` |
| macOS | `brew install cloudflared && cloudflared service install <TOKEN>` |

- **Рекомендация для ПК: external-туннель** (`server_id: null`). Server-туннель ставит коннектор
  на узел панели, а приложение на компьютере оттуда недоступно — публиковать порт ПК через узел
  нельзя. External-туннель создаёт ресурсы в Cloudflare, а коннектор вы запускаете у себя: адрес
  остаётся постоянным, панель не требует SSH и не хранит доступов к компьютеру.
- Docker Desktop (Windows/macOS) не поддерживает `--network host`: приложение слушает `127.0.0.1`
  внутри контейнера, поэтому ingress нужен с адресом `http://host.docker.internal:<port>`.
  Пересоздайте туннель с `origin_url` (для external `server_id` не передаётся) и запустите
  контейнер с `-p <port>:<port>` без `--network host`.
- Коннектор должен видеть приложение по `origin_url` (по умолчанию `http://127.0.0.1:<port>`).
  Статус `awaiting_connector` → коннектора ещё нет; после запуска `cloudflared` планировщик сам
  переведёт туннель в `active` (до 5 минут) или сразу после `POST /{id}/check`. Поле `connections`
  показывает, сколько коннекторов подключено.
- **Одно приложение — один набор коннекторов.** Cloudflare балансирует запросы между всеми
  коннекторами одного туннеля, поэтому приложение должно отвечать по `origin_url` на **каждой**
  машине с коннектором: иначе часть запросов уйдёт на машину без сервиса и вернёт 502. Не
  добавляйте коннекторы «на всякий случай» — только туда, где приложение реально доступно
  (например, несколько реплик за одним адресом или один и тот же сервис на нескольких узлах).
- Дополнительные коннекторы на серверах панели:

```bash
# добавить (202, задача tunnel_connector_add: SSH, cloudflared по токену, ожидание connection)
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"server_id":4}' "$PANEL/api/v1/cloudflare-tunnels/7/connectors"

# список и удаление (202, задача tunnel_connector_remove)
curl -fsS -b cookies.txt "$PANEL/api/v1/cloudflare-tunnels/7/connectors"
curl -fsS -b cookies.txt -H "X-CSRF-Token: $CSRF" -X DELETE \
  "$PANEL/api/v1/cloudflare-tunnels/7/connectors/4"
```

  Основной сервер туннеля в списке уже есть — повторно его добавить нельзя (409
  `connector_is_primary`), как и сервер со своим Cloudflare-туннелем (409
  `connector_server_conflict`) или уже занятый другим туннелем (`connector_server_busy`).
  Для строк `config_src=local` и мутации коннекторов недоступны (409 `connector_not_supported`).
- На сервере коннектора: `systemctl status cloudflared`, `/etc/cloudflared/token.env` (0600);
  удаление коннектора снимает юнит и токен.

## 10. Таблица «симптом → первые действия»

| Симптом | Первые действия |
|---|---|
| 502/504 снаружи, контейнер healthy | Traefik/libels: Domains в Dokploy, сеть `dokploy-network`, логи Traefik |
| `/healthz` 503 | БД: диск/права тома, логи миграций, восстановление из бэкапа |
| Панель пускает, интерфейс пустой | API 401: истекла сессия → login; иначе `docker logs` 500-ошибки |
| Узел offline | §2.2: SSH, agent, xray, сеть до панели |
| Узел degraded | §2.3: reapply, xray -test |
| Сайт Anthropic не открывается | §2.4: health выходов allowlist, fail-closed — это норма при down |
| Остальные сайты работают, RU — нет | Проверить geoip/geosite на entry, xray -test, ревизию |
| Клиент не подключается | §2.7: ссылка/QR, entry online, access-лог |
| Клиент не подключается, 443 «висит», SSH жив | §2.10: блок IP:443 — панель выдаёт резервный профиль |
| Рост ошибок routing_blocked | Ожидаемо при down выхода; проверить инциденты и allowlist |
| Вебхук по адресу туннеля не отвечает (404/502) | §9: статус туннеля (`active`/`degraded`/`paused`/`stopped`), `systemctl status cloudflared` на сервере, ingress в `/etc/cloudflared/config.yml` |
| Адрес отдаёт 502/530 при статусе `active` | §9.9: нажать «Проверить», приложение на `127.0.0.1:<port>` узла, логи cloudflared |
| Туннель `cleanup_required` | §9.6: журнал операций, повтор очистки `POST .../cleanup` |
| Создание туннеля падает на токене/SSH | §9.1 (токен и зона), §9.2 (root/`sudo -n`, исходящий HTTPS на GitHub/Cloudflare) |
| MCP-клиент получает 401 | ключ не передан/неверный/отозван: заголовок `Authorization: Bearer mcp_<id>_<secret>`, проверить `python -m app.mcp.keys list`, при необходимости выдать новый (§6.6) |
| MCP отвечает 429 `rate_limited` | превышен лимит ключа: подождать `Retry-After` или поднять `MCP_RATE_LIMIT_REQUESTS`; другие ключи не затронуты |
| MCP-инструмент вернул `forbidden` | у ключа нет нужного scope (`details.required_scope`); состояние не менялось — выдать ключ с нужным scope (§6.6) |
| Диск панели заполнен | `du -sh /var/lib/docker/volumes/*`, старые бэкапы/логи, ротация |

## 11. Чек-лист после инцидента

1. `/healthz` = 200, статусы узлов `online`, выходы `up`, инциденты resolved/ack.
2. Пройдена проверка из SETUP.md §14 (exit-IP, RU-direct, fail-closed, xray -test).
3. Бэкап свежий, `ENCRYPTION_KEY` на месте, логи без секретов.
4. Зафиксировано событие в журнале панели; при компрометации — секреты ротированы (§6).
