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

These tests cover the 20×20 HSV16 pixel vectors, column-major mapping, raw LZ4 golden vector, EA 01–04 payloads, V0 fragmentation, upload-ACK parsing, the user's captured state frame, product-ID parsing and the probe's no-write/dry-run gates. They are offline tests only; they do not prove compatibility with the user's exact hardware.


## Experimental one-frame C2 upload probe

`tools/c2_upload_probe.py` is a guarded Stage 0 experiment, not the production transport.

Offline preview (no BLE scan, no connection, no writes):

```powershell
uv run python .\tools\c2_upload_probe.py --dry-run
```

The physical test is intentionally gated by both `--allow-flash-write` and
`--play-test-pattern`, followed by an exact interactive confirmation phrase. It:

- targets only the supplied BLE address (default is the user's known address);
- requires advertising product ID `0x00C2`, service `FFFF`, `FF01` write and `FF02` notify;
- sends a read-only state query first and requires product `0xC2`, 400 LEDs and power on;
- requires a negotiated MTU of at least 185 and uses the conservative 182-byte C2 fragment size;
- uploads exactly one deterministic 20×20 test frame, waits for each `EA 01`–`EA 04` acknowledgement, and does not retry on timeout;
- then sends `E2 09` mode 2 to hold the test frame at 50% brightness;
- never writes to `FE00/FF11`.

**Important:** this physical test replaces the animation stored in device flash. The previous flash contents cannot be backed up or restored by the probe. Do not run it until the user has explicitly approved this one-frame flash-write test. Physical validation on the user's exact C2 device succeeded on 2026-12-31: EA 01, EA 02, EA 03 (frame 1), and EA 04 all received status-0 ACKs; E2 09 playback was confirmed by state response (mode 0x74, play_mode 2, 400 LEDs). The user visually confirmed the multicolour test pattern. The previous flash animation was overwritten and was not backed up. This remains an experimental one-frame probe, not the production transport.


## Experimental direct-effect C2 probe

`tools/c2_effect_probe.py` controls the controller's built-in effects directly. It is separate from the flash-upload probe and does not import or call its upload functions.

Offline preview of one effect (no BLE scan, connection or writes):

```powershell
uv run python .\\tools\\c2_effect_probe.py --effect-id 1 --dry-run
```

The single-effect physical test requires `--allow-state-change` and an exact interactive phrase bound to the selected ID, for example `RUN C2 EFFECT 1`. The optional `--effect-id` accepts one ID from 1 through 17 (default 10).

### Sequential cycle of all 17 effects

Offline preview (no BLE I/O):

```powershell
uv run python .\\tools\\c2_effect_probe.py --cycle-effects --seconds-per-effect 30 --dry-run
```

Physical cycle:

```powershell
uv run python .\\tools\\c2_effect_probe.py --cycle-effects --seconds-per-effect 30 --allow-state-change
```

The exact confirmation phrase for this run is:

```text
RUN C2 EFFECT CYCLE 1-17 30S
```

The cycle sends each ID 1–17 exactly once, in ascending order, at speed 50 and brightness 50. The 30-second interval is measured from the start of one effect command to the start of the next, including the short state-confirmation wait. Total display time is approximately 8 minutes 30 seconds. Each command must receive a fresh state notification confirming mode `0x67`, the expected effect ID and speed 50 before the cycle continues. On timeout or mismatch the cycle stops immediately and does not retry.

Before any effect command the probe scans for the exact target address and verifies advertising product ID `0x00C2`, then connects only to service `FFFF`, write `FF01`, notify `FF02`. It sends one read-only state query and requires product `0x00C2`, 400 LEDs and power on. The cycle never sends power/color commands, does not call `EA 01–04`, does not write to flash or `FE00/FF11`, and does not retry. Brightness is not available in the state response. If interrupted or if a check fails, the last accepted effect remains active; the probe does not restore the previous effect automatically.
