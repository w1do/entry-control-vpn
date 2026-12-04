# Перенос панели на другой компьютер (backup → restore)

Сценарий: панель переезжает на другую Linux-машину с Docker, состояние
(серверы, клиенты, правила, пароли) сохраняется, узлы продолжают работать через
обратные SSH-туннели.

## Что переносится, а что нет

В JSON-бэкап панели входят:

- серверы, SSH-креды и REALITY-ключи;
- выходы, правила сайтов, профиль маршрутизации;
- группы, клиенты, админ (хеш пароля);
- хеши agent-токенов — узлы не нужно переустанавливать.

Не входят и переносятся отдельно:

- SSH-ключ для туннелей (`~/.ssh/id_ed25519`);
- `deploy/.env` (SECRET_KEY, ENCRYPTION_KEY, BACKUP_PASSPHRASE, PUBLIC_BASE_URL);
- метрики, аудит, история задач (очищаются при restore);
- TLS/домен — в этом сценарии не нужны.

## Шаг 1. На текущей машине

1. Настройки → «Резервная копия» → **Скачать backup**.
   Файл `vpn-panel-backup-*.json` содержит секреты — храните его отдельно от
   парольной фразы.
2. Запомните `BACKUP_PASSPHRASE` из `deploy/.env` — без него файл не
   расшифруется. При экспорте он уже задан.
3. Скопируйте SSH-ключ, которым открываются узлы:

   ```bash
   scp ~/.ssh/id_ed25519 ~/.ssh/id_ed25519.pub user@new-host:~/.ssh/
   ```

   Либо сгенерируйте новый ключ на новой машине и добавьте его `.pub` в
   `/root/.ssh/authorized_keys` каждого узла.

Опционально: `scp deploy/.env user@new-host:/opt/entry-control-vpn/deploy/.env`
как основа, но см. правки в шаге 2.

## Шаг 2. На новой машине: панель

Требуется Docker с плагином compose и доступ в интернет (сборка образа
скачивает Xray и geodata).

```bash
git clone git@github.com:w1do/entry-control-vpn.git /opt/entry-control-vpn
cd /opt/entry-control-vpn
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

Заполните `deploy/.env`:

```dotenv
ADMIN=admin@vpn.local
PASSWORD=<любой пароль для первого входа; после restore он заменится>

SECRET_KEY=<openssl rand -hex 32>
ENCRYPTION_KEY=<python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
BACKUP_PASSPHRASE=<тот же, что при экспорте!>

PUBLIC_BASE_URL=http://127.0.0.1:18080
SESSION_COOKIE_SECURE=false
DATABASE_URL=sqlite+aiosqlite:////data/app.db
```

`ENCRYPTION_KEY` может быть новым: restore перешифрует секреты под него.
`BACKUP_PASSPHRASE` менять нельзя — иначе restore вернёт «invalid_backup».

Поднимите панель:

```bash
docker compose -f deploy/standalone/docker-compose.yml up -d --build
docker compose -f deploy/standalone/docker-compose.yml ps
curl -fsS http://127.0.0.1:8010/healthz   # {"status":"ok","db":"ok",...}
```

## Шаг 3. Восстановление

1. Откройте `http://127.0.0.1:8010` (или через SSH-проброс порта), войдите
   `ADMIN`/`PASSWORD` из нового `.env`.
2. Настройки → «Резервная копия» → **Восстановить из backup** → выберите файл.
3. Панель разлогинит. Войдите паролем из бэкапа (текущий — тот, которым
   пользуетесь сейчас).

После restore панель сама пересоберёт и применит routing-ревизию.

## Шаг 4. Туннели к узлам

Панель слушает `127.0.0.1:8010`, узлы должны видеть её на своём
`127.0.0.1:18080`.

**Сначала погасите туннели на старой машине** — порт 18080 на каждом узле
может быть занят только одним туннелем, и два супервизора будут бесконечно
отбирать его друг у друга:

```bash
# на СТАРОЙ машине
pkill -f 'tunnel-supervisor' || true
pkill -f 'ssh -N -R 127.0.0.1:18080' || true
```

Затем на новой:

```bash
cd /opt/entry-control-vpn
SSH_KEY=~/.ssh/id_ed25519 ./deploy/standalone/tunnels.sh
```

По умолчанию поднимаются три туннеля: `lv-entry`, `us-den`, `us-vlad`.
Список можно переопределить:

```bash
NODES="lv-entry=168.222.255.63 us-den=45.66.164.33 us-vlad=45.66.164.9" \
PANEL_PORT=8010 SSH_KEY=~/.ssh/id_ed25519 ./deploy/standalone/tunnels.sh
```

Для автозапуска — systemd (пути и пользователя поправьте под себя):

```ini
# /etc/systemd/system/vpn-tunnels.service
[Unit]
Description=VPN panel reverse SSH tunnels
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=vpn
WorkingDirectory=/opt/entry-control-vpn
Environment=PANEL_PORT=8010
Environment=SSH_KEY=/home/vpn/.ssh/id_ed25519
ExecStart=/opt/entry-control-vpn/deploy/standalone/tunnels.sh
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now vpn-tunnels
```

## Шаг 5. Проверка

1. В панели: Серверы → все три узла «Онлайн», ревизия применилась.
2. В логах туннелей нет `remote port forwarding failed`:

   ```bash
   tail -n 20 /tmp/tunnel-*.log
   ```

3. Клиентский чек (если на машине есть Python и Xray):

   ```bash
   PANEL_PASSWORD='<пароль>' python3 scripts/verify-client.py --client 2 --speed
   ```

   Exit IP должен совпасть с ожидаемым выходом.

## Важные нюансы

- **Адрес панели для агентов не меняется.** Узлы уже настроены на
  `http://127.0.0.1:18080`; пока туннели подняты, они сами станут online.
  Если поменять `PUBLIC_BASE_URL`, старые узлы продолжат ходить на старый
  адрес, а новые получат новый — так делать не нужно без перепровижининга.
- **Туннели — единственное, чего нет в бэкапе.** Без них restore выглядит
  успешным, но узлы будут offline.
- **Порт 8010:** панель опубликована только на loopback. Для доступа с другого
  компьютера используйте SSH-проброс:
  `ssh -L 8010:127.0.0.1:8010 user@new-host`.
- **Старую панель не выключайте**, пока новая не проверена, но её туннели
  погасите перед запуском новых (см. шаг 4). Обе панели не должны одновременно
  принимать агентов: туннели на узлах борются за один порт 18080. После
  проверки новую панель можно оставить, старую — выключить совсем.
- Бэкап содержит SSH-пароли и REALITY-ключи (зашифрованы парольной фразой).
  Не кладите его в git и не пересылайте вместе с паролем.
