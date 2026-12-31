# Диагностика BLE — Stage 0

Утилита `ble_inspect.py` предназначена для безопасного первичного осмотра BLE-устройства.

Она:
- сканирует ближайшие BLE-устройства;
- при выборе адреса подключается к устройству;
- перечисляет GATT-службы, характеристики, свойства и дескрипторы;
- выводит backend, согласованный ATT MTU и доступный размер `write-without-response` для `ff01` (если Bleak его предоставляет);
- сохраняет manufacturer data и service data из BLE advertising, чтобы можно было определить product ID;
- подписывается на все обнаруженные GATT-характеристики со свойством `notify` (включая дополнительные характеристики, не известные заранее);
- выводит события и уведомления в JSON Lines для удобной передачи результата.

По умолчанию утилита **не отправляет команды** в характеристики Write. Подписка на Notify только принимает уведомления. Отдельный флаг `--query-state` отправляет ровно один запрос состояния через `ff01`; он предназначен для чтения статуса и не меняет питание, цвет или эффект матрицы.

## Требования

- Windows с включённым Bluetooth.
- [uv](https://docs.astral.sh/uv/).
- Python 3.13+ (версия, заданная в `pyproject.toml`).

**Примечание по Windows:** Bleak 3.1 официально включает Windows 11 в список поддерживаемых и тестируемых систем. Windows 10 в текущем списке Tier 1 не указан; совместимость на Windows 10 нужно подтвердить отдельным запуском и не считать гарантированной.

В корне репозитория выполни:

```powershell
uv sync --python 3.13
```

Команда выберет Python 3.13, создаст окружение проекта и установит зависимости из `uv.lock`.

## Шаг 1 — только сканирование

В корне репозитория:

```powershell
uv run python .\\tools\\ble_inspect.py --any
```

Найди в выводе устройство матрицы. Сохрани его адрес и имя.

## Шаг 2 — подключение и GATT

Если обнаруженный адрес совпадает с известным адресом, можно выполнить:

```powershell
uv run python .\\tools\\ble_inspect.py
```

Если Windows показывает другой адрес, передай фактический адрес:

```powershell
uv run python .\\tools\\ble_inspect.py --address "АДРЕС_ИЗ_ВЫВОДА"
```

Скрипт перечислит GATT и будет слушать **все Notify-характеристики** 8 секунд. Для более долгого ожидания:

```powershell
uv run python .\\tools\\ble_inspect.py --address "АДРЕС_ИЗ_ВЫВОДА" --listen-seconds 20
```

В журнале для каждой характеристики будут отдельные события `notification_subscription_started/stopped`. Полученные пакеты будут содержать поле `characteristic_uuid`, чтобы отличать уведомления разных характеристик. В событии `connected` будет `backend_id` и `mtu_size`; у write-характеристик также будет поле `max_write_without_response_size`, если оно применимо. Это чтение свойств BLE-клиента, оно не отправляет дополнительные команды.

## Шаг 3 — один запрос состояния (активная диагностика)

Только после проверки GATT и при отключённом приложении Surplife выполни:

```powershell
uv run python .\\tools\\ble_inspect.py --address "АДРЕС_ИЗ_ВЫВОДА" --listen-seconds 10 --query-state
```

Этот режим сначала подписывается на все Notify-характеристики, затем отправляет **один** запрос состояния `EA 81 8A 8B` через `ff01` (с transport v0 wrapper и `cmdId 0x0A`) и ждёт уведомления. Он не отправляет handshake `EA 81 8A 8B 59`, команды включения/выключения, цвета, эффектов или кадров. Дополнительная write-характеристика `ff11` не используется.

В журнале появятся `state_query_sending`, `state_query_sent` и, если устройство ответит, события `notification` с UUID и HEX-данными. Запрос не должен менять отображение, но это уже активная BLE-команда, а не пассивное прослушивание.

## Что прислать для анализа

Полный вывод обеих команд (можно сохранить через PowerShell):

```powershell
uv run python .\\tools\\ble_inspect.py --any 2>&1 | Tee-Object .\\ble-scan.txt
uv run python .\\tools\\ble_inspect.py --address "АДРЕС_ИЗ_ВЫВОДА" --listen-seconds 20 2>&1 | Tee-Object .\\ble-gatt.txt
```

Перед отправкой можно скрыть адрес устройства, если не хочется публиковать его в чате. Не публикуй эти диагностические файлы в открытом репозитории.

Если приложение Surplife одновременно подключено к матрице, отключи его на время диагностики: BLE-контроллер может не допускать два одновременных соединения.


## Offline C2 protocol checks

The pure protocol helpers in `tools/c2_protocol.py` do not access Bluetooth or write to a device. Run their standard-library tests with:

```powershell
uv run python -m unittest discover -s tests -v
```

These tests cover the 20×20 HSV16 pixel vectors, column-major mapping, raw LZ4 golden vector, EA 01–04 payloads, V0 fragmentation and upload-ACK parsing. They are offline tests only; they do not prove compatibility with the user's exact hardware.
