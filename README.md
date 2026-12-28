# Document AI Assistant

Python-бэкенд для индексации документов и подготовки контекста для RAG. Приложение извлекает текст, сохраняет структуру разделов и записывает эмбеддинги фрагментов в PostgreSQL с pgvector.

**Статус проекта** — работает индексация по `document_id`. Поиск по смыслу и генерация ответа с указанием источников запланированы. Обработчик очереди пока не вызывает оркестратор.

[Как устроена индексация](#как-устроена-индексация) · [Локальный запуск](#локальный-запуск) · [Пример с DOCX](#пример-с-docx) · [Тесты](#тесты) · [MCP](#mcp)

## Как устроена индексация

Точка входа — [DocumentOrchestrator.process(document_id)](app/modules/rag/orchestrator.py). К моменту вызова запись уже должна существовать в `documents`, а файл по `storage_path` должен быть доступен процессу.

```mermaid
flowchart TD
    A["Документ в PostgreSQL"] --> B["Парсинг и нормализация"]
    B --> C["Родительские чанки"]
    C --> D["Дочерние чанки"]
    D --> E["OpenAI Embeddings"]
    C --> F["Сохранение в PostgreSQL"]
    E --> F
```

1. Оркестратор атомарно переводит документ из `uploaded` или `failed` в `processing`. Повторный вызов для `processing` или `ready` пропускается.
2. [DoclingParser](app/modules/rag/parsers/docling_parser.py) читает файл, а [DocumentNormalizer](app/modules/rag/parsers/document_normalizer.py) выделяет заголовки, текст, списки и таблицы. Синхронный разбор и разбиение выполняются через `asyncio.to_thread`.
3. [DocumentChunker](app/modules/rag/chunker/document_chunker.py) собирает фрагменты с привязкой к страницам и разделам. [ChildChunker](app/modules/rag/chunker/child_chunker.py) делит каждый из них на короткие фрагменты для поиска.
4. [generate_embeddings](app/modules/rag/vector/embeddings.py) отправляет тексты дочерних чанков в OpenAI пакетами. Оркестратор проверяет количество векторов, их размерность и отсутствие `NaN` и бесконечностей.
5. В одной транзакции оркестратор блокирует строку документа, проверяет статус, заменяет прежние чанки и выставляет `ready`. Если сохранение завершается ошибкой, транзакция откатывается.

### Зачем нужны два уровня чанков

Например, условие о сроке оплаты может занимать одну строку договора. Дочерний чанк позволяет искать именно эту строку. По связи с родительским чанком можно получить весь пункт договора вместе с исключениями и номером страницы. Этот способ поиска ещё предстоит подключить.

| Таблица | Что хранится |
| --- | --- |
| `documents` | Имя файла, путь, тип содержимого и статус обработки |
| `document_chunks` | Текст родительского чанка, его номер в документе, количество токенов, страницы и путь раздела |
| `document_child_chunks` | Ссылка на родительский чанк, локальный номер, текст, количество токенов и `embedding vector(1536)` |

### Параметры по умолчанию

| Параметр | Значение | Где изменить |
| --- | --- | --- |
| Максимум токенов в родительском чанке | 1024 | [ChunkingConfig](app/schemas/chunking_config.py) |
| Максимум токенов в дочернем чанке | 128 | [ChunkingConfig](app/schemas/chunking_config.py) |
| Чанков в запросе к OpenAI | 65 | `DocumentOrchestrator.BATCH_SIZE` |
| Модель эмбеддингов | `text-embedding-3-small` | `OPENAI_EMBEDDING_MODEL` |
| Размерность вектора | 1536 | Оркестратор и тип столбца в PostgreSQL |

При смене модели проверьте размерность и пересчитайте эмбеддинги существующих документов. Даже при одинаковой размерности векторы разных моделей могут быть несопоставимы.

### Поведение при сбоях

При временной сетевой ошибке или ответе HTTP 429, 500, 502, 503, 504 клиент делает до пяти попыток на пакет с задержкой между ними. Ошибки авторизации и распознанные ошибки исчерпания квоты передаются вызывающему коду сразу.

При исключении или отмене задачи после захвата документа оркестратор пытается установить `failed` и повторно выбрасывает исключение. Повторную обработку нужно запустить отдельно. При аварийной остановке процесса документ может остаться в `processing`.

## Локальный запуск

Понадобятся Docker Compose и PowerShell. Для запуска тестов на хосте также нужен `uv`. Все команды выполняются из корня репозитория.

### 1. Настройте окружение

Создайте файл `.env`. Ниже приведён пример для локальной разработки. Замените пароли и секрет JWT. При изменении пароля PostgreSQL обновите его и в `DATABASE_URL`.

```dotenv
POSTGRES_DB=doc_ai
POSTGRES_USER=postgres
POSTGRES_PASSWORD=local_demo_password
DATABASE_URL=postgresql+asyncpg://postgres:local_demo_password@db:5432/doc_ai

PGADMIN_DEFAULT_EMAIL=admin@example.com
PGADMIN_DEFAULT_PASSWORD=local_pgadmin_password

JWT_SECRET_KEY=replace_with_random_secret
JWT_ALGORITHM=HS256
JWT_ISSUER=doc-ai-assistant
JWT_AUDIENCE=doc-ai-client
ACCESS_TOKEN_EXPIRE_MINUTES=15
REFRESH_TOKEN_EXPIRE_DAYS=30

TOKENIZER_ENCODING=cl100k_base
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
```

Для реальной индексации добавьте в `.env` переменную `OPENAI_API_KEY`. Для тестов ниже ключ не требуется. Не добавляйте `.env` в Git.

### 2. Запустите инфраструктуру и API

```powershell
docker compose up -d db redis
docker compose exec db pg_isready -U postgres -d doc_ai
```

После ответа `accepting connections` запустите API и проверьте его доступность.

```powershell
docker compose up -d --build api
Invoke-RestMethod http://localhost:8000/
```

Ожидаемый ответ — `{"message":"Docs AI started"}`. При старте FastAPI создаёт пул Redis для очереди ARQ. Сервис Redis должен быть доступен по адресу `redis:6379` внутри сети Compose.

### 3. Примените миграции

В текущей конфигурации Alembic читает URL из `alembic.ini`. Чтобы применить миграции к той же БД, с которой работает API, команда ниже берёт адрес из настроек приложения и подставляет синхронный драйвер `psycopg` на время запуска.

```powershell
@'
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from app.core.config import settings

url = make_url(settings.DATABASE_URL).set(drivername="postgresql+psycopg")
cfg = Config("alembic.ini")
dsn = url.render_as_string(hide_password=False)
cfg.set_main_option("sqlalchemy.url", dsn.replace("%", "%%"))
command.upgrade(cfg, "head")
'@ | docker compose exec -T api python -
```

Миграции создают таблицы и подключают расширение `vector`. При необходимости запустите pgAdmin командой `docker compose up -d pgadmin` и откройте [localhost:5050](http://localhost:5050).

## Пример с DOCX

В репозитории есть [тестовый документ](tests/fixtures/documents/docling_sample.docx). Следующий пример создаёт новую запись в БД и вызывает оркестратор напрямую, без Redis-воркера. При каждом запуске создаётся отдельный документ.

**Запуск расходует баланс OpenAI.** Тексты дочерних чанков отправляются во внешний API. Для проверки без сетевых запросов к OpenAI используйте [тесты](#тесты).

```powershell
@'
import asyncio
from pathlib import Path

from app.core.config import settings
from app.db.engine import async_session, engine
from app.db.models import Document
from app.modules.rag.orchestrator import DocumentOrchestrator


async def main():
    path = Path("/app/tests/fixtures/documents/docling_sample.docx")
    if not path.is_file():
        raise FileNotFoundError(path)
    if not settings.OPENAI_API_KEY:
        raise RuntimeError("Set OPENAI_API_KEY in .env")

    try:
        async with async_session() as session, session.begin():
            doc = Document(filename=path.name, storage_path=str(path))
            session.add(doc)
            await session.flush()
            document_id = doc.id

        print(f"document_id={document_id}", flush=True)
        await DocumentOrchestrator().process(document_id)

        async with async_session() as session:
            doc = await session.get(Document, document_id)
            print(f"status={doc.status.value}")
    finally:
        await engine.dispose()


asyncio.run(main())
'@ | docker compose exec -T api python -
```

Проверьте количество родительских и дочерних чанков, а также размерность сохранённых векторов. Найдите строку с ID из предыдущей команды.

```powershell
@'
SELECT d.id, d.status,
       count(DISTINCT p.id) AS parents,
       count(c.id) AS children,
       count(c.embedding) AS embeddings,
       min(vector_dims(c.embedding)) AS dimensions
FROM documents d
LEFT JOIN document_chunks p ON p.document_id = d.id
LEFT JOIN document_child_chunks c ON c.parent_chunk_id = p.id
GROUP BY d.id, d.status
ORDER BY d.id DESC
LIMIT 10;
'@ | docker compose exec -T db psql -U postgres -d doc_ai
```

При успешной индексации статус равен `ready`, количество `children` совпадает с `embeddings` и больше нуля, а `dimensions` равно 1536.

## Тесты

Для интеграционных тестов используйте отдельный PostgreSQL с pgvector. Тесты применяют миграции, записывают данные и создают временные схемы. Не указывайте адрес рабочей базы.

В отдельном окне PowerShell из корня проекта с настроенным `.env` запустите тестовую БД.

```powershell
docker run -d --rm --name rag-orchestrator-test `
    -e POSTGRES_PASSWORD=test `
    -e POSTGRES_DB=rag_orchestrator_test `
    -p 127.0.0.1:55432:5432 pgvector/pgvector:pg16

docker exec rag-orchestrator-test pg_isready -U postgres -d rag_orchestrator_test
```

Когда PostgreSQL начнёт принимать подключения, запустите набор тестов индексации. Первый модуль применяет миграции Alembic и подключает pgvector.

```powershell
$env:TEST_DATABASE_URL = "postgresql+asyncpg://postgres:test@127.0.0.1:55432/rag_orchestrator_test"
$env:DATABASE_URL = $env:TEST_DATABASE_URL

uv run --no-project --python 3.12 `
    --with-requirements requirements.txt `
    --with pytest --with pytest-asyncio --with "pwdlib[argon2]" `
    python -m pytest -q --tb=short `
    tests/integration/rag/test_indexing_migrations.py `
    tests/unit/test_document_orchestrator.py `
    tests/integration/rag/test_document_indexing.py `
    tests/services/test_embeddings.py `
    tests/unit/test_workers.py `
    tests/services/rag/test_document_chunker.py `
    tests/services/rag/test_child_chunker.py `
    tests/services/rag/test_tiktoker_counter.py
```

Проверки охватывают обработку DOCX, конкурентный захват документа, откат транзакции, порядок эмбеддингов, разбиение на пакеты и обработку ошибок. Ответы OpenAI и вызовы очереди подменяются. Сквозной запуск через реальный Redis в этот набор не входит.

После проверки остановите временный контейнер и закройте тестовое окно PowerShell.

```powershell
docker stop rag-orchestrator-test
```

## MCP

Слой Model Context Protocol предназначен для чтения данных приложения из LLM-клиента. В [модуле документов](app/mcp/tools/documents.py) описаны шесть инструментов.

| Инструмент | Назначение |
| --- | --- |
| `list_documents(limit=20)` | Последние документы в порядке загрузки |
| `get_document(document_id)` | Имя, путь, тип, статус и дата создания |
| `read_document_text(document_id, max_chars=4000)` | Чтение UTF-8 по пути из БД с признаком усечения |
| `search_documents(query, limit=20)` | Поиск по имени файла и типу содержимого |
| `list_database_tables()` | Список таблиц PostgreSQL |
| `describe_documents_table()` | Колонки, типы и ограничения таблицы `documents` |

`read_document_text` читает файл напрямую. Разбор PDF и DOCX через Docling выполняется в оркестраторе. `search_documents` ищет только по метаданным.

[Модуль Git](app/mcp/tools/git.py) содержит `git_current_branch`, `git_status`, `git_log`, `git_diff`, `git_staged_diff` и `git_show_commit`.

**Ограничения текущей сборки.** В [точке входа MCP](app/mcp/server.py) используется отсутствующая настройка `MCP_SERVER_NAME`. Для запуска по stdio нужно восстановить эту настройку. Git-инструменты требуют настройки пути к репозиторию и регистрации в сервере. Авторизация MCP-клиентов пока не реализована.

## Следующие шаги

- Подключить `DocumentOrchestrator.process()` к [обработчику ARQ](app/modules/workers.py) и проверить индексацию через Redis.
- Добавить восстановление документов, оставшихся в `processing` после аварийного завершения.
- Реализовать поиск по косинусному расстоянию между эмбеддингом вопроса и дочерними чанками.
- Собирать родительские фрагменты без дублей и возвращать ответ со ссылками на документ, раздел и страницы.
- Восстановить запуск MCP и ограничить доступ к документам и Git по правам пользователя.
