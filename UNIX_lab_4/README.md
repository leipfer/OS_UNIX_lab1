# Микросервис проверки доступности URL (Apache Kafka + Python)

Сервис принимает HTTP-ссылки через REST API, ставит задачи в очередь Apache Kafka, а пул масштабируемых воркеров параллельно опрашивает сайты и сохраняет результаты в Redis.

## Архитектура

- controller (Python + Flask) — управляющий контейнер с REST API (`:5000`). Принимает URL от пользователя, создает задачу в Redis и публикует сообщение в топик Kafka url_tasks.
- kafka (Apache Kafka 3.9, режим KRaft) — брокер сообщений. Работает без Zookeeper и с урезанным объемом памяти JVM.
- worker (Python, replicas: 3) — тиражируемые контейнеры-работники из общего образа. Читают задачи из одной Consumer Group (url-checker-workers), выполняют HTTP-запрос, извлекают статус, время ответа и <title> страницы, после чего обновляют результат в Redis.
- redis (Redis 7 Alpine) — легковесное хранилище статусов и результатов проверки.

### Как учтены требования задания

1. **Оптимизация памяти Apache Kafka:**
   В стоковой конфигурации Kafka выделяет 1 ГБ+ под JVM heap (и часто запускается вместе с Zookeeper). Здесь:
   - Используется режим KRaft (без отдельного контейнера Zookeeper);
   - Задано KAFKA_HEAP_OPTS="-Xmx256m -Xms128m";
   - Установлен жесткий лимит контейнера mem_limit: 512m.
2. **Горизонтальное масштабирование и балансировка нагрузки:**
   - Топик url_tasks создается с KAFKA_NUM_PARTITIONS: 6;
   - Продюсер передает task_id в качестве ключа сообщения, чтобы задачи распределялись по разным партициям;
   - Все реплики worker используют единый KAFKA_GROUP_ID="url-checker-workers", поэтому Kafka автоматически балансирует партиции между всеми запущенными репликами.

## Запуск

docker compose up -d --build

По умолчанию запускаются 3 реплики воркера. Изменить количество реплик можно командой:

docker compose up -d --scale worker=5

Проверить список запущенных контейнеров и потребление памяти:

docker compose ps
docker stats --no-stream

## Использование

Отправить несколько URL на проверку:

curl -X POST http://localhost:5000/check \
  -H "Content-Type: application/json" \
  -d '{
    "urls": [
      "https://example.com",
      "https://httpbin.org/get",
      "https://www.python.org",
      "https://kafka.apache.org",
      "https://redis.io",
      "https://nonexistent.example.invalid"
    ]
  }'

Отправить один URL:

curl -X POST http://localhost:5000/check \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com"}'

Посмотреть статус конкретной задачи:

curl http://localhost:5000/status/<task_id>

Посмотреть все результаты и статистику нагрузки по репликам (by_worker):

curl http://localhost:5000/results

Посмотреть логи воркеров, чтобы увидеть балансировку в реальном времени:

docker compose logs -f worker

Остановка и очистка:

docker compose down
