# Course Services
## Структура

- `course-service/` - основной FastAPI-сервис
## Архитектура `course-service`

Разделение на слои выбрано так, чтобы бизнес-логика не зависела от FastAPI и способа хранения данных:

- `src/domain/` - доменные сущности (`dataclass`), enum'ы и абстрактные интерфейсы репозиториев и `UnitOfWork`
- `src/core/` - сервисы прикладной логики (`courses`, `assignments`, `submissions`, `reviews`), конфиг, ошибки и клиент проверки кода
- `src/infrastructure/` - реализации репозиториев, `UnitOfWork` (SQLAlchemy + Alembic для БД и `InMemoryUnitOfWork` для тестов) и HTTP-клиенты
- `src/web/` - роутеры FastAPI, DTO, middleware, зависимости (JWT, `Idempotency-Key`, `UnitOfWork`)

Транзакции и идемпотентность:
- `UnitOfWork` объединяет операции с репозиториями в одну транзакцию с `commit()` и откатом при ошибке.
- События (`submission.created`, `review.created`) пишутся в `outbox` в той же транзакции, что и основные изменения.

### ER-диаграмма

![ER-диаграмма](docs/er-diagram.svg)

## Архитектурные решения (ADR)

### ADR-001. Слоистая / чистая архитектура с абстракциями
- **Контекст.** Сервис — HTTP API с бизнес-правилами (права ролей, лимит попыток, переходы статусов), двумя реализациями хранилища (in-memory и PostgreSQL/SQLite) и внешним сервисом автопроверки.
- **Рассмотренные варианты.**
  - `MVC` / `MVP` / `MVVM` — ориентированы на UI; здесь представлением выступают Pydantic DTO.
  - Классическая `Layered` — бизнес-логика часто начинает зависеть напрямую от ORM.
  - `Clean` / `Hexagonal` — ядро зависит только от абстракций (`abc.ABC`), адаптеры подменяемы.
- **Решение.** Выбрана слоистая архитектура с направлением зависимостей внутрь (`domain` → `core` → `infrastructure` / `web`). Сервисы прикладной логики тестируются изолированно на `InMemoryUnitOfWork` и переиспользуются из `taskiq`-задач без HTTP-вызовов к самому себе.

### ADR-002. Unit of Work, оптимистичная блокировка и Transactional Outbox
- **Решение.** Изменения в рамках одного сценария объединяются в `async with uow:` с откатом при исключении. Ошибки БД (`StaleDataError`, `IntegrityError`) переводятся в доменный `ConflictError` (HTTP `409`). Модель `CourseModel` защищена `version_id_col`.
- **Outbox.** События `submission.created` и `review.created` пишутся в таблицу `outbox_events` в той же транзакции, что и основная сущность. Текущий `run_dispatch_outbox` — учебный relay (логирует и помечает события опубликованными).

### ADR-003. Идемпотентность и внешние интеграции
- **Идемпотентность.** Для `POST`-операций требуется `Idempotency-Key` (UUID), результат кэшируется в `idempotency_records`; повтор с тем же ключом и другим телом даёт `409`. Входящий webhook (`event_id`) и фоновая задача (`task_event_id`) переиспользуют ту же таблицу с системными отрицательными `user_id` (`-1` и `-2`).
- **Надёжный клиент.** Вызовы к `code-coordinator` проходят через `ResilientHttpClient` в порядке `Circuit Breaker -> Retry -> Bulkhead -> Timeout -> httpx.AsyncClient`.

### ADR-004. Cache Aside, Rate Limiting и фоновые задачи
- **Кэш.** Кэшируются `course:{id}` (TTL `300s`) и списки `courses:list:...` / `assignments:list:...` (TTL `60s`, с изоляцией по `role` и `user_id`). Инвалидация выполняется после `uow.commit()` через `SCAN` + `UNLINK`. При отказе Redis запросы деградируют в БД; права доступа для `get_course` перепроверяются и на cache hit.
- **Rate Limiting.** Фиксированное окно в Redis (атомарный Lua-скрипт `INCR` + `EXPIRE`), fail-open при сбое Redis.
- **Фоновые задачи.** Выбран `taskiq` (нативная поддержка `async`-функций); без `TASKS__BROKER_URL` работает `InMemoryBroker`, с Redis — `ListQueueBroker`. `SmartRetryMiddleware` повторяет только временные ошибки интеграции.

### Используемые GoF- и архитектурные паттерны

| Паттерн | Где используется |
|---|---|
| Repository + Unit of Work | `src/domain/repositories.py`, `src/infrastructure/db/uow.py`, `src/infrastructure/in_memory.py` |
| Adapter / ACL | `HttpCodeCheckerClient`, `RedisCacheAdapter`, `RedisRateLimiter` |
| Null Object | `NoOpCacheAdapter` (отключение кэша без ветвлений в бизнес-логике) |
| Facade | `ResilientHttpClient` (объединяет CB, Retry, Bulkhead и Timeout) |
| State | `CircuitBreaker` (`CLOSED` / `OPEN` / `HALF_OPEN`) и переходы `SubmissionStatus` |
| Factory | `create_app`, `build_code_checker`, `create_broker` |
| Singleton | `get_settings()` / `get_code_checker()` через `lru_cache` |
| Chain of Responsibility | ASGI middleware (`rate_limit_middleware`, `request_id_middleware`) и exception handlers |

## Внешние интеграции

- `code-coordinator` - внешний сервис автопроверки студенческих работ по HTTP (`POST /api/v1/checks`).
- Порядок политик в `ResilientHttpClient`: `Circuit Breaker -> Retry -> Bulkhead -> Timeout -> httpx.AsyncClient`.
  - Timeout: `CHECKER__TIMEOUT_SECONDS` на попытку.
  - Retry: до `CHECKER__MAX_RETRIES` повторов с экспоненциальным backoff + jitter на сетевые ошибки, таймауты, `429` (с учётом `Retry-After`) и `5xx` (остальные `4xx` не ретраятся и не считаются сбоем CB).
  - Circuit Breaker: `CLOSED -> OPEN` после `CHECKER__CB_FAILURE_THRESHOLD` подряд сбоев, через `CHECKER__CB_RECOVERY_SECONDS` пропускает один пробный запрос (`HALF_OPEN`).
  - Bulkhead: `asyncio.Semaphore(CHECKER__MAX_CONCURRENCY)` на время HTTP-попытки.
- Входящий webhook `POST /api/v1/webhooks/checker`: проверка `X-Timestamp` (окно `WEBHOOK__MAX_AGE_SECONDS`) и `X-Signature` (`HMAC-SHA256` через `hmac.compare_digest`), идемпотентность по `event_id` и проверка допустимых переходов статусов `SubmissionStatus`.

## Кэширование, Rate Limiting и фоновые задачи

- **Cache Aside (`RedisCacheAdapter` / `InMemoryCacheAdapter` / `NoOpCacheAdapter`)**:
  - Кэшируются `course:{id}` (TTL `CACHE__COURSE_TTL_SECONDS=300`) и списки `courses:list:...`, `assignments:list:...` (TTL `CACHE__LIST_TTL_SECONDS=60`, ключи изолированы по `role` и `user_id`).
  - После cache hit для `get_course` обязательно проверяются права доступа (черновик не отдаётся неавторизованному студенту).
  - Инвалидация выполняется после `uow.commit()`, удаление по префиксу в Redis идёт через `SCAN` + `UNLINK`. При недоступности Redis кэш деградирует в БД.
- **Rate Limiting (`RedisRateLimiter` с атомарным Lua-скриптом / `InMemoryRateLimiter`)**:
  - Ограничение `RATE_LIMIT__REQUESTS` запросов за `RATE_LIMIT__WINDOW_SECONDS`, ответ `429 RATE_LIMIT_EXCEEDED` с `Retry-After` и `X-RateLimit-*`. Маршруты `/service`, `/docs`, `/openapi.json`, `/api/v1/webhooks/checker` исключены.
  - В продакшене лимитирование по `sub` из JWT безопасно только после криптографической проверки подписи токена (или на API Gateway).
- **Фоновые задачи (`taskiq` + `taskiq-redis`)**:
  - `dispatch_outbox_events` (публикация событий из `outbox_events`) и `evaluate_submission_task` (асинхронная проверка решения).
  - `SmartRetryMiddleware` повторяет только временные сбои (`ExternalServiceTimeoutError`, `ExternalServiceUnavailableError`) до `TASKS__MAX_RETRIES` раз.
  - Идемпотентность: `task_event_id` пишется в `idempotency_records` в одной транзакции с обновлением `submission`; терминальные статусы не перезаписываются.
  - Без `TASKS__BROKER_URL` используется `InMemoryBroker`, с Redis - `ListQueueBroker`.

## Запуск и проверки

Перед запуском скопируйте `.env.example` в `.env` и обязательно задайте непустой `WEBHOOK__SECRET` (без него сервис не стартует).

```bash
cd course-service
cp .env.example .env
uv sync
uv run uvicorn src.main:app --host 127.0.0.1 --port 8888 --env-file ".env" --log-config log-config.yaml
```

```bash
uv run pytest -v --cov=src --cov-fail-under=75
uv run ruff check ./src ./tests --config pyproject.toml
uv run mypy ./src --config-file pyproject.toml
uv run pylint ./src --rcfile pyproject.toml
```

## Docker и CI

- `course-service/Dockerfile` - multi-stage сборка (`python:3.14-slim`, `uv==0.14.0`), запуск от непривилегированного пользователя `appuser`, без секретов внутри образа.
- `docker-compose.yml` - поднимает `db` (PostgreSQL), `redis`, миграцию `migrate`, фоновый воркер `worker` (`taskiq`) и `course-service` (`course-service/likhachev:20261219`) в общей сети `backend`; наружу проброшен только порт `8000` сервиса `course-service`.
- `.github/workflows/ci.yml` - CI-конвейер с проверками линтеров, тестами (`--cov-fail-under=75`), сборкой Docker-образа и e2e smoke-проверкой поднятого `docker compose` стека.

Запуск через Docker Compose (из корня репозитория; переменные подставляются из корневого `.env` или окружения шелла, а не из `course-service/.env`):
```bash
cp .env.example .env
docker compose up --build
```
