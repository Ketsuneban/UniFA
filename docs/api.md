# Локальный API v1

Одна UTF-8 строка JSON с LF на соединение Unix socket. Ограничения 16 КиБ на запрос и 4 МиБ на ответ. Сервер слушает `$XDG_RUNTIME_DIR/unifa.sock` и получает UID через SO_PEERCRED. Каждый клиент передаёт уникальный ID в пределах своей корреляции. Поддерживаемые параметры описаны в `unifa.api.METHODS`. Формат конверта есть в [api-v1.schema.json](api-v1.schema.json).

```json
{"version":1,"id":"list-1","method":"list","params":{"path":"/","offset":0,"limit":100}}
```

Успешный ответ содержит `ok:true` и `result`, ошибочный содержит `ok:false` и машинный `code`. `hello` возвращает версию, разрешённые вызовы, режим чтения и доступность входной политики. `list` возвращает `items`, `total`, `next_offset`. Набор и порядок результатов могут измениться между страницами. `search` принимает имя или фильтры `extension`, `category`, `tag`, `color`, `min_bytes`, `max_bytes`, `modified_after_ns`, `modified_before_ns`. Параметр `recursive` задаёт глубину области поиска. Задания через сокет завершат операцию до ответа; обработка фоновой отмены сейчас реализована в GTK и локальном Python API. Повтор записи после таймаута требует проверить журнал и назначение, поскольку запрос мог завершиться на сервере.

```python
from unifa.api import call

info = call("hello", request_id="check-version")
files = call("list", {"path": "/", "limit": 20}, request_id="first-page")
```

Старый `{"operation":"inspect","path":"/absolute/path"}` продолжает читать разрешённые объекты в пределах выбранного корня. Абсолютный хостовый путь в новом API используется только в отдельном явном вызове `intake`; он возвращает состояние удержания.
