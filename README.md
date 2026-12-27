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

## Запуск и проверки

Перед запуском скопируйте `.env.example` в `.env` и обязательно задайте непустой `WEBHOOK__SECRET` (без него сервис не стартует).

```bash
cd course-service
cp .env.example .env
uv sync
uv run uvicorn src.main:app --host 127.0.0.1 --port 8888 --env-file ".env" --log-config log-config.yaml
```

```bash
uv run pytest -v
uv run ruff check ./src ./tests --config pyproject.toml
uv run mypy ./src --config-file pyproject.toml
uv run pylint ./src --rcfile pyproject.toml
```
