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
