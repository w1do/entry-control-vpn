# agent-mcp — Delta

## ADDED Requirements

### Requirement: MCP-транспорт и размещение
Backend ДОЛЖЕН предоставлять MCP-сервер на официальном MCP Python SDK с транспортом Streamable HTTP по пути `/mcp` в существующем FastAPI-приложении. Отдельного открытого порта без авторизации MUST NOT быть; каждый запрос к `/mcp` аутентифицируется.

#### Scenario: Запрос без ключа
- **WHEN** клиент обращается к `/mcp` без валидного ключа
- **THEN** сервер отвечает 401 и не выполняет никаких инструментов
- **AND** отозванный ключ также отклоняется

#### Scenario: Валидный ключ
- **WHEN** клиент передаёт действующий ключ в `Authorization: Bearer`
- **THEN** устанавливается MCP-сессия Streamable HTTP, доступны `tools/list` и `tools/call` в пределах scopes ключа

### Requirement: Ключи агента и scopes
Система ДОЛЖНА хранить ключи MCP отдельно от cookie-админа: в БД только sha256-хэш, формат `mcp_<key_id>_<secret>`, scopes `<domain>:read|write|danger`, отзыв и last_used_at. Каждый инструмент MUST проверять scope до вызова сервиса; отказ — `forbidden` без побочных эффектов. Выдача/отзыв ключей выполняется через CLI.

#### Scenario: Scope-отказ
- **WHEN** ключ только с `clients:read` вызывает `clients_create`
- **THEN** инструмент возвращает ошибку `forbidden` с указанием недостающего scope
- **AND** состояние БД не изменилось и запись аудита о мутации не создана

#### Scenario: Отзыв ключа
- **WHEN** админ отзывает ключ через CLI
- **THEN** последующие запросы с этим ключом получают 401
- **AND** секрет ключа не хранится в БД в открытом виде и не логируется

### Requirement: Инструмент capabilities
Первым инструментом MUST быть `capabilities`: он возвращает список доступных ключу инструментов, скрытые инструменты и причину скрытия (недостающий scope). Описания аргументов инструментов — Pydantic-схемы на русском языке.

#### Scenario: Обзор прав ключа
- **WHEN** агент вызывает `capabilities`
- **THEN** ответ перечисляет доступные инструменты по scopes ключа и скрытые с причиной
- **AND** агент может планировать действия, не получая forbidden на каждом шаге

### Requirement: Контракт ошибок и аргументов
Инструменты MUST возвращать ошибки единым объектом `{code, message, details}` с кодами `validation_failed`, `not_found`, `confirmation_required`, `forbidden` и существующими доменными кодами. Аргументы валидируются Pydantic-схемами с описаниями на русском; сообщения ошибок — на русском.

#### Scenario: Невалидные аргументы
- **WHEN** агент передаёт аргументы, не соответствующие схеме инструмента
- **THEN** возвращается `validation_failed` с деталями по полям, сервис не вызывается

#### Scenario: Отсутствующая сущность
- **WHEN** агент запрашивает несуществующий id
- **THEN** возвращается `not_found` с message на русском и details (тип сущности, id)

### Requirement: Подтверждение опасных действий
Удаление и опасные действия MUST требовать `confirm: true`. Без confirm инструмент возвращает `confirmation_required` и MUST NOT менять состояние. Опасные действия требуют scope `<domain>:danger`.

#### Scenario: Удаление без confirm
- **WHEN** агент вызывает `clients_delete` без `confirm: true`
- **THEN** возвращается `confirmation_required`, клиент не удалён
- **AND** повторный вызов с `confirm: true` и достаточным scope выполняет удаление

#### Scenario: Опасное действие с confirm
- **WHEN** агент с `cloudflare:danger` вызывает `cf_tunnels_connector_command` с `confirm: true`
- **THEN** токен коннектора возвращается один раз в ответе, в аудит пишется только факт запроса
- **AND** токен не попадает в логи и payload аудита

### Requirement: Идемпотентность создания
Инструменты создания MUST принимать `idempotency_key`: повторный вызов с тем же ключом и аргументами возвращает сохранённый результат и MUST NOT создавать дубль.

#### Scenario: Повтор создания
- **WHEN** агент дважды вызывает `clients_create` с одним `idempotency_key` и одинаковыми аргументами
- **THEN** второй вызов возвращает результат первого, в БД один клиент
- **AND** запись аудита о повторном создании не дублируется

### Requirement: Курсорная пагинация списков
Все списочные инструменты MUST поддерживать курсорную пагинацию (`limit`, `cursor` → `next_cursor`) со стабильной сортировкой.

#### Scenario: Постраничный обход
- **WHEN** агент вызывает `servers_list` с limit и получает next_cursor
- **THEN** следующий вызов с этим cursor возвращает продолжение списка без пропусков и дублей
- **AND** при исчерпании списка next_cursor отсутствует

### Requirement: Аудит изменений и маскирование секретов
Каждое изменение через MCP MUST фиксироваться в журнале аудита: `actor="agent:<key_id>"`, kind `mcp.<tool>`, payload с аргументами (секреты маскированы) и кодом результата. Ответы инструментов и логи MUST NOT содержать SSH-креды, REALITY-ключи, agent-токены и CF-токен в открытом виде.

#### Scenario: Мутация аудируется
- **WHEN** агент успешно выполняет `groups_create`
- **THEN** в журнале есть событие с actor=agent:<key_id>, именем инструмента, payload аргументов и результатом
- **AND** событие доступно через `events_list`

#### Scenario: Секреты скрыты
- **WHEN** агент вызывает `servers_get` или `cf_tunnels_settings_get`
- **THEN** SSH-креды и CF-токен маскированы, как в REST-ответах
- **AND** в логах и аудите открытые секреты отсутствуют

### Requirement: Полное покрытие функций панели
Каждая операция админ REST `/api/v1` MUST быть доступна MCP-инструментом с именем `<entity>_<verb>`; чтение, мутации и опасные действия разделены scopes. Ничего MUST NOT оставаться «только в UI». Контракт `/agent/v1` и публичные `/sub/{token}` не дублируются. Полный каталог инструментов фиксируется в `docs/MCP.md`.

#### Scenario: Сверка покрытия
- **WHEN** сравнивается каталог инструментов с операциями REST `/api/v1`
- **THEN** каждой админ-операции соответствует инструмент: серверы (list/get/create/update/delete/preflight/actions/diagnostics), выходы (list/create/update/delete/check), группы (list/get/create/update/delete), сайты (presets/list/create/update/delete), маршрутизация (profile_get/profile_update/check/apply/revisions_list/revision_get), клиенты (list/get/create/update/delete/link/connection/qr/profile/stats), туннели (tunnels_list; cf_tunnels settings/ports/probe/list/create/get/actions/check/delete/cleanup/operations/connector_command/connectors), бэкап (info/export/import), метрики (overview/traffic/node/client), здоровье, инциденты (list/ack/resolve), события, jobs (list/get), настройки, смена пароля, сессии
- **AND** REST-пути, методы и поля ответов не изменились

#### Scenario: Асинхронная операция
- **WHEN** агент вызывает `routing_apply` или `servers_create` с провижинингом
- **THEN** инструмент возвращает revision/job id, а не «узел применил»
- **AND** агент опрашивает `jobs_get`/`servers_get` до фактического применения; в MCP.md это описано

### Requirement: MCP-first архитектура
Доменная логика MUST жить в сервисном слое; MCP-инструменты и REST-ручки — два тонких адаптера над одними сервисами. Фича считается готовой только при наличии MCP-инструмента, теста `tools/call` и строки в `docs/MCP.md`.

#### Scenario: Новая функция
- **WHEN** в панель добавляется новая операция
- **THEN** она реализована в сервисе, доступна и через REST, и через MCP-инструмент
- **AND** есть pytest `tools/call` и строка в MCP.md; иначе фича не готова

### Requirement: Тесты инструментов
На каждый инструмент MUST быть pytest через MCP-клиент (`tools/call`): happy path, scope-отказ, confirm-отказ для опасных, idempotency для создания, запись аудита для мутаций.

#### Scenario: Прогон тестов
- **WHEN** выполняется `make test`
- **THEN** MCP-тесты проходят через реальный MCP-клиент (Streamable HTTP), включая негативные сценарии
- **AND** существующие REST-тесты и golden-тесты компилятора остаются зелёными

### Requirement: Документация MCP
Проект MUST содержать `docs/MCP.md` с таблицей инструментов (имя, scope, аргументы, что меняет, опасность/confirm), инструкцией подключения и выдачи ключей, контрактом ошибок и описанием асинхронности. README, ARCHITECTURE и INTERFACES MUST упоминать MCP-сервер.

#### Scenario: Агент подключается по документации
- **WHEN** оператор следует docs/MCP.md (выдать ключ, подключиться, вызвать capabilities)
- **THEN** агент получает доступ к инструментам в пределах scopes без чтения исходников
- **AND** таблица MCP.md покрывает все инструменты каталога

### Requirement: Безопасность MCP-эндпоинта
`/mcp` MUST применять rate limiting per key, CORS из Settings и security-заголовки; SQLAlchemy-запросы параметризованы, валидация Pydantic на границе. Ключи и секреты MUST NOT логироваться.

#### Scenario: Превышение лимита
- **WHEN** ключ превышает настроенный rate limit
- **THEN** запросы отклоняются с ошибкой лимита, состояние не меняется
- **AND** другие ключи и cookie-админ не затрагиваются
