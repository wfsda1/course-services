# Course Services

Учебный проект: сервис управления курсами, заданиями, сдачами и проверками студенческих работ.

## Структура

- `course-service/` - основной FastAPI-сервис
- `bff/`, `code-coordinator/`, `plagiarism-service/` - зарезервировано под следующие части проекта

## Архитектура `course-service`

Разделение на слои выбрано так, чтобы бизнес-логика не зависела от FastAPI и способа хранения данных:

- `src/domain/` - доменные сущности (`dataclass`), enum'ы и абстрактные интерфейсы репозиториев и `UnitOfWork`
- `src/core/` - сервисы прикладной логики (`courses`, `assignments`, `submissions`, `reviews`), конфиг, ошибки и клиент проверки кода
- `src/infrastructure/` - реализации репозиториев и `UnitOfWork` (сейчас `InMemoryUnitOfWork`)
- `src/web/` - роутеры FastAPI, DTO, middleware, зависимости (JWT, `Idempotency-Key`, `UnitOfWork`)

Транзакции и идемпотентность:
- `UnitOfWork` объединяет операции с репозиториями в одну транзакцию с `commit()` и откатом при ошибке.
- События (`submission.created`, `review.created`) пишутся в `outbox` в той же транзакции, что и основные изменения.

## Запуск и проверки

```bash
cd course-service
uv sync
uv run uvicorn src.main:app --host 127.0.0.1 --port 8888 --env-file ".env" --log-config log-config.yaml
```

```bash
uv run pytest -v
uv run ruff check ./src ./tests --config pyproject.toml
uv run mypy ./src --config-file pyproject.toml
uv run pylint ./src --rcfile pyproject.toml
```
