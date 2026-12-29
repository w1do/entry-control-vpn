# MCP-сервер панели

MCP-сервер позволяет ИИ-агенту управлять панелью: читать состояние, создавать и менять
сущности, запускать действия на узлах. Транспорт — **Streamable HTTP** по пути `/mcp` в том же
FastAPI-приложении (отдельного порта нет), официальный Python SDK `mcp==2.4.1`.
Код — `backend/app/mcp/`: `server.py` (MCP-сервер), `registry.py` (реестр инструментов,
scope-проверка, идемпотентность, аудит), `auth.py` (Bearer-ключи, rate limit), `keys.py` (CLI),
`errors.py`, `masking.py`, `pagination.py`, `tools/<domain>.py`.

REST `/api/v1` и MCP — два тонких адаптера над сервисами `backend/app/services/*`. Контракт
`/agent/v1` (узлы) и публичная подписка `/sub/{token}` через MCP не дублируются: URL подписки
отдаёт `clients_connection`.

## Подключение

| Параметр | Значение |
|---|---|
| URL | `https://<PUBLIC_BASE_URL>/mcp` (также `/mcp/`), тот же порт и реверс-прокси, что у панели; в OpenAPI не входит |
| Аутентификация | `Authorization: Bearer mcp_<key_id>_<secret>` на каждом запросе |
| Без ключа / неверный / отозванный ключ | HTTP `401`, `WWW-Authenticate: Bearer`, тело `{"error":{"code":"unauthorized","message":"Требуется действующий MCP-ключ"}}`; инструменты не выполняются |
| Rate limit | На ключ (по `key_id`), скользящее окно: `MCP_RATE_LIMIT_REQUESTS` (по умолчанию 120) за `MCP_RATE_LIMIT_WINDOW_SECONDS` (по умолчанию 60). При превышении — HTTP `429`, `Retry-After`, тело `{"error":{"code":"rate_limited","message":"Превышен лимит запросов MCP-ключа","details":{"retry_after":N}}}`; другие ключи и cookie-админ не затрагиваются |
| Сессии | `MCP_STATELESS=false` (по умолчанию) — stateful-сессии Streamable HTTP с `Mcp-Session-Id`; `MCP_STATELESS=true` — stateless-режим SDK |
| CORS | `CORS_ORIGINS` — список origin через запятую или JSON-массив, только `http://`/`https://`, `*` запрещён; пусто — CORS-middleware не подключается. Разрешены заголовки `Authorization`, `Content-Type`, `X-CSRF-Token`, `Mcp-Session-Id`, `MCP-Protocol-Version`, `Last-Event-ID`; наружу отдаются `Mcp-Session-Id`, `X-Request-ID` |
| Security-заголовки | Общий HTTP-middleware панели: `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, CSP; HSTS при `SESSION_COOKIE_SECURE` |

Переменные `MCP_RATE_LIMIT_REQUESTS`, `MCP_RATE_LIMIT_WINDOW_SECONDS`, `MCP_STATELESS`,
`CORS_ORIGINS` читаются из `Settings` (`backend/app/core/config.py`) как обычные переменные
окружения панели.

Пример конфигурации MCP-клиента (`.mcp.json`; точный формат зависит от клиента, важны URL и
заголовок `Authorization`):

```json
{
  "mcpServers": {
    "vpn-panel": {
      "type": "http",
      "url": "https://panel.example.com/mcp",
      "headers": {
        "Authorization": "Bearer mcp_1_<secret>"
      }
    }
  }
}
```

Ключ в примере — плейсхолдер; настоящий ключ в репозиторий и логи не пишите.

Пример на Python SDK (версии из `backend/requirements.txt` — `mcp==2.4.1`, `httpx==0.28.1`):

```python
import asyncio

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    headers = {"Authorization": "Bearer mcp_1_<secret>"}
    async with httpx.AsyncClient(headers=headers) as http_client:
        async with streamable_http_client(
            "https://panel.example.com/mcp", http_client=http_client
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = await session.list_tools()
                result = await session.call_tool("capabilities", {})
                print(result.structured_content)


asyncio.run(main())
```

## Ключи MCP

Ключи ведутся отдельно от cookie-сессии администратора: в БД (`mcp_keys`) только
sha256-хэш (`key_hash`), имя, scopes и отметки времени `created_at`, `last_used_at`,
`revoked_at`. Формат ключа — `mcp_<key_id>_<secret>`, где `key_id` — целочисленный id записи,
`secret` — случайный URL-safe токен (32 байта). Секрет показывается один раз при создании и
больше не хранится.

Выдача, список и отзыв — через CLI (в окружении панели, с теми же переменными `Settings`,
что у приложения):

```bash
cd backend
python -m app.mcp.keys create --name "agent" --scopes "servers:read,clients:write"
# печатает ключ mcp_<id>_<secret> — сохраните его, повторно не показывается

python -m app.mcp.keys list
# по строке JSON: id, name, scopes, created_at, last_used_at, revoked_at, active

python -m app.mcp.keys revoke --id 3
```

- Без `--scopes` создаётся ключ `*:read`. Некорректный scope или пустое имя — код выхода 2;
  несуществующий id при `revoke` — код выхода 1.
- Отзыв проставляет `revoked_at`: последующие запросы с ключом получают `401`.
- В контейнере: `docker compose -f deploy/docker-compose.yml --env-file deploy/.env run
  --rm --no-deps --entrypoint python app -m app.mcp.keys create --name agent --scopes "*:read"`.
- Только чтение списка ключей доступно администратору через REST `GET /api/v1/mcp-keys`
  (cookie-сессия, без хэшей и секретов) — для read-only карточки «MCP-ключи» в Настройках.
  Выдача и отзыв в UI не выполняются — только через CLI.

### Scopes

Формат `<domain>:<action>`, несколько scope — через запятую. Домен — один из списка ниже или
`*`; действие — `read`, `write`, `danger` или `*`.

- `write` покрывает `read`, `danger` покрывает `write` и `read` (`read` < `write` < `danger`).
- `*:read` — все read-инструменты; `servers:danger` — все инструменты серверов;
  `servers:*` — то же для домена; `*:*` — все инструменты.
- Домены по фактическому каталогу инструментов: `servers`, `exits`, `groups`, `sites`,
  `routing`, `clients`, `tunnels`, `cloudflare`, `backup`, `metrics`, `health`, `incidents`,
  `events`, `jobs`, `settings`, `auth`; `*` используется инструментом `capabilities` (`*:read`).
- Scope проверяется до вызова сервиса. Отказ — `forbidden` с `details.required_scope` и
  `details.granted_scopes`; состояние БД не меняется, запись аудита не создаётся.

## Контракт инструментов

- `tools/list` возвращает только инструменты, разрешённые scopes ключа; инструмент с
  недостающим scope скрыт. `capabilities` возвращает доступные инструменты и скрытые — с
  `required_scope` и причиной `Недостающий scope: <scope>`.
- Аннотации `tools/list`: `readOnlyHint` — scope действия `read`; `destructiveHint` — опасный
  инструмент; `idempotentHint` — инструмент с `idempotency_key`.
- Аргументы валидируются Pydantic-схемой (описания полей на русском), лишние поля запрещены.
  Результат вызова — `CallToolResult`: `structuredContent` и текстовый `TextContent` с тем же
  JSON; `isError` выставляется для ошибок. Успешный ответ — объект инструмента.
- Ошибка — единый объект `{code, message, details}` (`details` может быть `{}`), `message` на
  русском:

| Код | Когда | `details` |
|---|---|---|
| `validation_failed` | аргументы не соответствуют схеме (включая лишние поля и некорректный курсор) | `fields`: `[{field, message}]` |
| `not_found` | нет сущности (`with_not_found` переводит `<entity>_not_found` в `not_found`) или неизвестное имя инструмента | `entity`, `id` или `tool` |
| `confirmation_required` | опасный инструмент вызван без `confirm: true` (или `servers_actions` с `action=reinstall` без confirm) | `tool`, `required_argument` |
| `forbidden` | у ключа нет требуемого scope | `tool`, `required_scope`, `granted_scopes` |
| `idempotency_conflict` | `idempotency_key` уже использован в этом инструменте с другими аргументами | `tool`, `idempotency_key` |
| `internal_error` | неожиданная ошибка обработчика; traceback наружу не отдаётся, в лог пишутся `tool`, `key_id`, `error_type` | `tool` |

Доменные коды сервисов возвращаются без изменений — например `exit_in_use`,
`site_rule_unknown_exit`, `routing_not_ready` (`details.issues`), `name_taken`,
`invalid_backup`, `backup_not_configured`, `invalid_default_exits`, `confirm_mismatch`.

### Пагинация

Все списочные инструменты принимают `limit` (по умолчанию 50, максимум 200, минимум 1) и
`cursor`; ответ — `{"items": [...], "next_cursor": "..."}`, на последней странице
`next_cursor` отсутствует. Курсор — непрозрачная base64url-строка из предыдущего ответа;
некорректный курсор — `validation_failed` с полем `cursor`.

Порядок стабильный: `servers_list`, `exits_list`, `groups_list`, `sites_list`, `clients_list`,
`routing_revisions_list`, `cf_tunnels_list`, `auth_sessions_list` — по возрастанию `id`;
`tunnels_list` и `cf_tunnels_connectors_list` — по `server_id`; `sites_presets` — по ключу
пресета; `incidents_list`, `events_list`, `jobs_list`, `cf_tunnels_operations` — от новых к
старым (`before_id`). `tunnels_list` дополнительно отдаёт `enabled`, `remote_port`,
`dest_port` и список `servers`.

### Подтверждение опасных действий

Опасные инструменты требуют `confirm: true`; без него возвращается `confirmation_required` и
состояние не меняется. Это: `servers_delete`, `exits_delete`, `groups_delete`, `sites_delete`,
`clients_delete`, `cf_tunnels_delete`, `cf_tunnels_cleanup`, `cf_tunnels_connector_command`,
`cf_tunnels_connectors_remove`, `backup_export`, `backup_import`, `auth_password_change`.

Особенности:

- `servers_actions` имеет scope `servers:write`; действие `reinstall` дополнительно требует
  `confirm: true` (без него — `confirmation_required`), остальные действия (`reapply`,
  `restart`, `diagnose`) — без confirm.
- `cf_tunnels_delete` требует не только `confirm: true`, но и `confirm_name` — точное имя
  туннеля.

### Идемпотентность создания

`servers_create`, `exits_create`, `groups_create`, `sites_create`, `clients_create`,
`cf_tunnels_create` принимают `idempotency_key` (строка 1–128 символов). Повтор с тем же
ключом и теми же аргументами (без учёта `idempotency_key` и `confirm`) возвращает сохранённый
результат первого вызова: дубль не создаётся, повторная запись аудита не добавляется. Тот же
ключ с другими аргументами — `idempotency_conflict`. Записи живут в таблице `mcp_idempotency`
(уникальность `key_id` + `key` + `tool`) и привязаны к ключу; без `idempotency_key` защиты нет.

## Каталог инструментов

75 инструментов; scope и флаги — по фактическому реестру `backend/app/mcp/tools/*.py`.
В колонке «Аргументы» перечислены только поля; `limit`, `cursor` — стандартная пагинация,
`confirm` — подтверждение, `idempotency_key` — ключ идемпотентности.

### Общее

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `capabilities` | `*:read` | — | Ключ (`id`, `name`, `scopes`), доступные инструменты и скрытые с недостающим scope и причиной | нет |

### Серверы

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `servers_list` | `servers:read` | `limit`, `cursor`, `roles` (`entry`/`exit`/`both`), `status` | Список серверов: роль, регион, статус, ревизия, трафик за 24 ч, uptime, REALITY без приватных ключей | нет |
| `servers_get` | `servers:read` | `server_id` | Сервер по id: параметры REALITY, порты, трафик, uptime, ревизия, доступные действия | нет |
| `servers_create` | `servers:write` | `idempotency_key`, `name`, `host`, `roles`, `region`, `ssh_port`, `ssh_user`, `auth_type`, `password`/`private_key`, `reality_target` | Создаёт запись, шифрует SSH-креды, генерирует REALITY-ключи, ставит провижининг в очередь; возвращает `server_id`, `job_id`, `status`, `note` | нет |
| `servers_update` | `servers:write` | `server_id`, `preferred_variant` (`tcp-vision`/`tcp`/`xhttp`/`grpc`) | Меняет предпочитаемый транспорт сервера | нет |
| `servers_delete` | `servers:danger` | `confirm`, `server_id`, `force` | Удаляет сервер: job `uninstall` (`status=delete_pending`) или при `force` сразу удаляет запись | да, `confirm: true` |
| `servers_preflight` | `servers:read` | `host`, `port`, `user`, `auth_type`, `password`/`private_key` | SSH-проверка без сохранения: ОС, архитектура, sudo, занятость 443, существующая установка, fingerprint, warnings | нет |
| `servers_actions` | `servers:write` | `server_id`, `action` (`reapply`/`restart`/`reinstall`/`diagnose`), `confirm` | Создаёт job действия; возвращает `job_id`, `status`, `note`. `reinstall` требует `confirm: true` | частично: confirm для `reinstall` |
| `servers_diagnostics` | `servers:read` | `server_id` | Статус сервера и последний отчёт диагностики узла | нет |

### Выходы

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `exits_list` | `exits:read` | `limit`, `cursor` | Выходы: тип, регион, протокол, здоровье, трафик, использование в правилах и группах | нет |
| `exits_create` | `exits:write` | `idempotency_key`, `kind` (`node`/`external`), `label`, `protocol` (`vless_reality`/`http`/`socks5`), `server_id`, `endpoint_host`, `endpoint_port`, `username`, `password`, `region`, `expected_exit_ip`, `bandwidth_budget_bytes` | Создаёт выход; креды прокси шифруются и не возвращаются | нет |
| `exits_update` | `exits:write` | `exit_id`, `label`, `endpoint_host`, `endpoint_port`, `protocol` (`http`/`socks5`), `enabled`, `region`, `expected_exit_ip`, `bandwidth_budget_bytes`, `username`, `password` | Изменяет выход или учётные данные прокси | нет |
| `exits_delete` | `exits:danger` | `confirm`, `exit_id` | Удаляет выход, если он не используется (иначе `exit_in_use`) | да, `confirm: true` |
| `exits_check` | `exits:write` | `exit_id` | Проверяет доступность выхода, обновляет здоровье и задержку | нет |

### Группы

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `groups_list` | `groups:read` | `limit`, `cursor` | Группы: серверы, entry-узел, выходы, клиенты, теги | нет |
| `groups_get` | `groups:read` | `group_id` | Группа по id | нет |
| `groups_create` | `groups:write` | `idempotency_key`, `name`, `description`, `color`, `tags`, `server_ids`, `entry_server_id`, `exit_ids`, `client_ids`, `enabled` | Создаёт группу, закрепляет клиентов, автоматически публикует новую ревизию | нет |
| `groups_update` | `groups:write` | `group_id`, `name`, `description`, `color`, `tags`, `server_ids`, `entry_server_id`, `exit_ids`, `client_ids`, `enabled` | Изменяет группу, автоматически публикует новую ревизию | нет |
| `groups_delete` | `groups:danger` | `confirm`, `group_id` | Удаляет группу, отвязывает клиентов и удаляет её правила сайтов | да, `confirm: true` |

### Сайты

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `sites_presets` | `sites:read` | `limit`, `cursor` | Каталог пресетов правил (Anthropic, OpenAI, Google, Telegram и другие) | нет |
| `sites_list` | `sites:read` | `limit`, `cursor`, `group_id` | Правила сайтов: домены/geosite, разрешённые выходы, группа, позиция | нет |
| `sites_create` | `sites:write` | `idempotency_key`, `preset_key`, `name`, `match_type` (`domain`/`wildcard`/`regexp`/`geosite`), `values`, `allowed_exit_ids`, `group_id` | Создаёт правило по пресету или своим значениям; RU-домены запрещены, трафик только через allowlist выходов | нет |
| `sites_update` | `sites:write` | `rule_id`, `name`, `match_type`, `values`, `allowed_exit_ids`, `group_id`, `enabled`, `position` | Изменяет правило сайтов | нет |
| `sites_delete` | `sites:danger` | `confirm`, `rule_id` | Удаляет правило сайтов | да, `confirm: true` |

### Маршрутизация

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `routing_profile_get` | `routing:read` | — | Профиль: выход по умолчанию, готовность и проблемы, выходы, правила сайтов, группы | нет |
| `routing_profile_update` | `routing:write` | `enabled`, `default_exit_ids` | Меняет профиль; неготовый включённый профиль отклоняется `routing_not_ready` с `issues`; возвращает `enabled`, `default_exit_ids`, `issues`. Применение — только `routing_apply` | нет |
| `routing_check` | `routing:write` | `domain`, `client_id` | Какой маршрут выберет компилятор для домена (с учётом группы клиента); состояние не меняет | нет |
| `routing_apply` | `routing:write` | — | Компилирует конфиги узлов, создаёт ревизию и job `apply`; возвращает `revision_id`, `job_id`, `servers`, `hashes`, `note` | нет |
| `routing_revisions_list` | `routing:read` | `limit`, `cursor` | Ревизии маршрутизации: статус, время применения, хэши конфигов | нет |
| `routing_revision_get` | `routing:read` | `revision_id` | Ревизия с конфигурациями узлов; приватные ключи в конфигах маскируются | нет |

### Клиенты

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `clients_list` | `clients:read` | `limit`, `cursor` | Клиенты: группа, подписка, лимиты, трафик, последняя активность | нет |
| `clients_get` | `clients:read` | `client_id` | Клиент с группой, подпиской и трафиком | нет |
| `clients_create` | `clients:write` | `idempotency_key`, `name`, `traffic_limit_bytes`, `group_id` | Создаёт клиента (UUID, подписка, тег), автоматически публикует новую ревизию | нет |
| `clients_update` | `clients:write` | `client_id`, `name`, `enabled`, `traffic_limit_bytes`, `group_id` | Меняет имя, доступность, лимит или группу (`null` снимает лимит/группу); автоматически публикует ревизию | нет |
| `clients_delete` | `clients:danger` | `confirm`, `client_id` | Удаляет клиента; автоматически публикует ревизию | да, `confirm: true` |
| `clients_link` | `clients:read` | `client_id`, `server_id` | VLESS-ссылка клиента на entry-сервер | нет |
| `clients_connection` | `clients:read` | `client_id`, `server_id` | Варианты подключения, выходы по умолчанию, ссылка подписки | нет |
| `clients_qr` | `clients:read` | `client_id`, `server_id`, `mode` (`smart`/`vless`), `variant` | QR-код в виде SVG-строки | нет |
| `clients_profile` | `clients:read` | `client_id`, `mode` (`smart`/`vless`), `server_id` | Умный JSON-профиль клиента или VLESS-ссылка | нет |
| `clients_stats` | `clients:read` | `client_id` | Трафик за 24 ч, 7 и 30 дней и лимит | нет |

### Туннели панели

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `tunnels_list` | `tunnels:read` | `limit`, `cursor` | Состояние обратных SSH-туннелей панели: включены ли, порты, состояние по серверам | нет |

### Cloudflare-туннели

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `cf_tunnels_settings_get` | `cloudflare:read` | — | Настройки Cloudflare: настроен ли токен, маскированный токен, зона, статус проверки | нет |
| `cf_tunnels_settings_update` | `cloudflare:write` | `api_token`, `zone_id` | Проверяет и сохраняет API-токен (шифруется) и DNS-зону | нет |
| `cf_tunnels_settings_check` | `cloudflare:write` | — | Проверяет сохранённый API-токен, обновляет статус | нет |
| `cf_tunnels_ports` | `cloudflare:read` | `server_id` | Слушающие порты сервера, пригодные для публикации | нет |
| `cf_tunnels_probe` | `cloudflare:write` | `server_id`, `port` | HTTP-проверка приложения на `127.0.0.1:<port>` сервера | нет |
| `cf_tunnels_list` | `cloudflare:read` | `limit`, `cursor` | Список Cloudflare-туннелей | нет |
| `cf_tunnels_create` | `cloudflare:write` | `idempotency_key`, `name`, `port`, `server_id`, `origin_url` | Создаёт туннель и job (Cloudflare, DNS, ingress); возвращает `tunnel`, `job_id`, `status` | нет |
| `cf_tunnels_get` | `cloudflare:read` | `tunnel_id` | Туннель с сервером, адресом и коннекторами | нет |
| `cf_tunnels_actions` | `cloudflare:write` | `tunnel_id`, `action` (`pause`/`resume`/`stop`) | Приостанавливает, возобновляет или останавливает туннель | нет |
| `cf_tunnels_check` | `cloudflare:write` | `tunnel_id` | Проверяет доступность опубликованного туннеля, обновляет статус | нет |
| `cf_tunnels_delete` | `cloudflare:danger` | `confirm`, `tunnel_id`, `confirm_name` | Удаляет туннель и ставит job очистки; требует точное имя туннеля | да, `confirm: true` |
| `cf_tunnels_cleanup` | `cloudflare:danger` | `confirm`, `tunnel_id` | Повторяет очистку туннеля в статусе `cleanup_required`; возвращает `tunnel_id`, `job_id`, `status` | да, `confirm: true` |
| `cf_tunnels_operations` | `cloudflare:read` | `limit`, `cursor`, `tunnel_id` | Журнал операций туннеля с шагами задач | нет |
| `cf_tunnels_connector_command` | `cloudflare:danger` | `confirm`, `tunnel_id` | Возвращает токен коннектора и готовые команды `cloudflared` (docker, compose, systemd, windows, macos); токен отдаётся один раз в ответе, в аудит и логи не пишется | да, `confirm: true` |
| `cf_tunnels_connectors_list` | `cloudflare:read` | `limit`, `cursor`, `tunnel_id` | Коннекторы туннеля | нет |
| `cf_tunnels_connectors_add` | `cloudflare:write` | `tunnel_id`, `server_id` | Ставит job установки коннектора на сервер; возвращает `job_id`, `status` | нет |
| `cf_tunnels_connectors_remove` | `cloudflare:danger` | `confirm`, `tunnel_id`, `server_id` | Ставит job снятия коннектора; возвращает `job_id`, `status` | да, `confirm: true` |

### Backup

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `backup_info` | `backup:read` | — | Настроен ли backup (`BACKUP_PASSPHRASE`) и минимальная длина пароля | нет |
| `backup_export` | `backup:danger` | `confirm` | Полный backup панели: `data` и `secrets`, зашифрованные `BACKUP_PASSPHRASE`; без пароля — `backup_not_configured`. Результат не маскируется: секреты внутри зашифрованы | да, `confirm: true` |
| `backup_import` | `backup:danger` | `confirm`, `payload` | Восстанавливает настройки из backup (заменяет сущности), перепубликует маршрутизацию; возвращает `counts`, `routing_applied`, `relogin_required` | да, `confirm: true` |

### Метрики, здоровье, инциденты, события, задачи

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `metrics_overview` | `metrics:read` | — | Сводка: узлы online/degraded, трафик за сегодня, соединения, ошибки за час, открытые инциденты, routing | нет |
| `metrics_traffic` | `metrics:read` | `range_name` (`24h`/`7d`/`30d`), `group_by` (`server`/`client`) | Временные ряды трафика за период | нет |
| `metrics_node` | `metrics:read` | `server_id`, `range_name` | Метрики узла: uptime и простои, ряд трафика, трафик по клиентам | нет |
| `metrics_client` | `metrics:read` | `client_id`, `range_name` | Трафик клиента, лимит и временной ряд | нет |
| `health_get` | `health:read` | — | Состояние панели: статус, доступность БД, версия | нет |
| `incidents_list` | `incidents:read` | `limit`, `cursor`, `status` (`open`/`ack`/`resolved`), `severity` (`info`/`warning`/`critical`) | Инциденты от новых к старым | нет |
| `incidents_ack` | `incidents:write` | `incident_id` | Отмечает инцидент как принятый в работу | нет |
| `incidents_resolve` | `incidents:write` | `incident_id` | Закрывает инцидент | нет |
| `events_list` | `events:read` | `limit`, `cursor`, `kind` | Журнал аудита от новых к старым; фильтр по `kind`, например `mcp.groups_create` | нет |
| `jobs_list` | `jobs:read` | `limit`, `cursor`, `server_id` | Задачи панели от новых к старым | нет |
| `jobs_get` | `jobs:read` | `job_id` | Задача с шагами и статусом; опрос вместо SSE | нет |

### Настройки и аутентификация

| Инструмент | Scope | Аргументы | Что делает / возвращает | Опасный |
|---|---|---|---|---|
| `settings_get` | `settings:read` | — | Агрегат настроек без секретов: версии, backup, Cloudflare в маскированном виде, активные сессии | нет |
| `auth_password_change` | `auth:write` | `confirm`, `current_password`, `new_password` | Меняет пароль администратора и завершает все cookie-сессии; после успеха нужен повторный вход | да, `confirm: true` |
| `auth_sessions_list` | `auth:read` | `limit`, `cursor` | Активные сессии администратора: IP, браузер, сроки | нет |

## Аудит и маскирование

Каждое изменение через MCP (инструменты со scope `write` или `danger`) пишет событие в журнал
аудита `events`: `actor="agent:<key_id>"`, `kind="mcp.<tool>"`, IP и User-Agent запроса,
payload `{arguments, result_code}` и (для большинства изменяющих инструментов)
`result` с маскированными секретами. При ошибке доменного кода (`ApiError`) транзакция
откатывается, событие пишется с `result_code=<код>` и без `result` — это относится и к
`confirmation_required`, который поднимает сам обработчик (например, `servers_actions` с
`action=reinstall` без confirm). Отказы по scope, валидации, `confirmation_required` на уровне
реестра и повтор по `idempotency_key` состояние не меняют и записи аудита о мутации не
создают. События видны через `events_list` (фильтр `kind`) и REST
`GET /api/v1/events`; автоматически проставляемые сервисами события (`server_action`,
`password_changed` и т.п.) сохраняют `actor=agent:<key_id>`.

Маскирование (`mcp/masking.py`) применяется к аргументам и результату аудита и к ответам
инструментов:

- Ключи с секретами заменяются на `***`: `password`, `passwd`, `pass`, `passphrase`, `secret`,
  `token`, `authorization`, `cookie`, `credentials`, `private_key`, `api_key`, `api_token`,
  `api_token_enc`, `api_token_last4`, `agent_token`, `agent_token_hash`, `connector_token`,
  `connector_token_enc`, `token_enc`, `secret_enc`, `reality_private_key`,
  `reality_private_key_enc`, `interconnect_uuid_enc`, `password_hash`, `key_hash`,
  `encryption_key`, `secret_key`, `mcp_key`; учитываются camelCase (`privateKey`, `accessToken`)
  и суффиксы `_secret`, `_password`, `_private_key`, `_pass`, `_passphrase`, `_token`.
- В строках маскируются PEM-блоки приватных ключей и ключи вида `mcp_<id>_<secret>`.
- Не маскируются: `sub_token`, `idempotency_key`, `confirm`, публичные ключи (`public_key`),
  уже маскированные значения вида `api_token_masked`.
- Исключения по `mask_result=False`: `cf_tunnels_connector_command` — возвращает токен
  коннектора в поле `token` и готовые команды (токен нужен оператору один раз); в аудит этого
  вызова `result` не пишется вообще (`audit_result=False`), в логах токена нет;
  `backup_export` — возвращает backup с зашифрованными секретами.
- Ключи MCP не логируются: HTTP-лог пишет только метод, путь и статус; ошибка обработчика —
  `tool`, `key_id`, `error_type`; полный ключ существует только в выводе `keys create` и у
  клиента.

## Асинхронность

Часть операций выполняется фоновыми задачами и доставляется агентам узлов при следующем
опросе (`GET /agent/v1/config`, по умолчанию каждые 10 с). **Успех job не означает, что узел
применил конфигурацию.**

- `servers_create` → `job_id` провижининга (`note` в ответе), `servers_delete` → job
  `uninstall` (`status=delete_pending`; при `force` запись удаляется сразу), `servers_actions`
  → `job_id` для любого действия (`reapply`/`restart`/`diagnose` доставляются агенту через
  heartbeat, `reinstall` выполняется фоновой задачей).
- `routing_apply` → `revision_id` и `job_id`; конфигурации создаются в ревизии и забираются
  агентами при следующем опросе. `routing_profile_update`, `sites_*`, `exits_*` только меняют
  БД — для публикации нужен `routing_apply`.
- `groups_create`/`update`/`delete`, `clients_create`/`update`/`delete` и `backup_import`
  автоматически публикуют новую ревизию (без отдельного job); её статус в БД не доказывает
  применение на узле.
- `cf_tunnels_create`, `cf_tunnels_delete`, `cf_tunnels_cleanup`, `cf_tunnels_connectors_add`,
  `cf_tunnels_connectors_remove` возвращают `job_id` и `status`.
- SSE-поток задач через MCP не транслируется. Опрашивайте `jobs_get` (статус и шаги) и
  `servers_get` (статус узла, `revision_id`, `degraded_reason`), для ревизий —
  `routing_revision_get` / `routing_revisions_list`, для туннелей — `cf_tunnels_get` /
  `cf_tunnels_operations`. Ответы асинхронных инструментов содержат поле `note` с этим
  правилом.

## Связь с REST и правило MCP-first

- Доменная логика живёт в `backend/app/services/*`; REST-роутеры и MCP-инструменты —
  тонкие адаптеры над одними сервисами. REST-контракт `/api/v1` не менялся.
- `/agent/v1` (узлы) и `/sub/{token}` (подписка клиента) в MCP не дублируются.
- `GET /api/v1/mcp-keys` — read-only список ключей для UI (cookie-админ), без секретов и
  хэшей.
- **Правило MCP-first:** новая функция панели считается готовой только при наличии
  MCP-инструмента, pytest-теста через MCP-клиент (`tools/call`) и строки в этом документе.
  Функция, доступная только в UI или только по REST, не принимается.

## Тесты

MCP покрыт pytest через реальный MCP-клиент Streamable HTTP (`backend/tests/test_mcp_*.py`):
аутентификация (401 без ключа и после отзыва), rate limit на ключ, CORS и stateful/stateless,
`capabilities`, happy path и негативные сценарии (`forbidden` без побочных эффектов,
`confirmation_required` без изменения состояния, `validation_failed`, `not_found`,
`idempotency_conflict`), курсорная пагинация, маскирование секретов, аудит изменений,
одноразовый токен коннектора, а также read-only список ключей `GET /api/v1/mcp-keys`.
