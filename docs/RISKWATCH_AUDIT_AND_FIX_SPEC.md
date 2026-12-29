# RiskWatch: аудит, техническое задание и план исправлений

**Статус документа:** согласованная спецификация; программные исправления ещё не внесены.  
**Репозиторий:** `porejrosebostan40-cmd/razvedchik-osint`  
**Область работ:** только `src/riskwatch/`, связанные workflow, тесты и миграция состояния. Пакет `src/razvedchik/` не входит в эту задачу.  
**Контрольная точка:** `af5c4e9c7eb287b24391da6f00dbc15c3c1bae00`  
**Рабочая ветка:** `fix/riskwatch-integrity-p0`, создана непосредственно от указанного commit.  
**Ограничение:** ветка `main` не изменяется. Платные API, новые API-ключи и обязательные подписки не добавляются.

## 1. Назначение

Документ сохраняет результаты аудита RiskWatch, согласованные дефекты, архитектурные требования к исправлениям, миграции и тестам. Он является точкой восстановления контекста для дальнейшей разработки независимо от истории чата.

На момент создания документа в рабочей ветке сохранён только этот документ. Исходный код не изменён, миграция не запускалась, тесты после исправлений не выполнялись.

## 2. Контрольная версия и проверенные исходники

Все перечисленные ниже файлы проверялись на контрольном commit `af5c4e9c7eb287b24391da6f00dbc15c3c1bae00`.

| Файл | Git blob SHA |
|---|---|
| `src/riskwatch/config.py` | `e086340635fca16e4958b49e834a8c82fb24306c` |
| `src/riskwatch/ai.py` | `3f95fee507d0679c813d0ef4e2957a911a33213e` |
| `src/riskwatch/store.py` | `91d985d56918c8df14d0b6c094063b62803183a1` |
| `tests/test_regional_rotation.py` | `67c4d2d2efb7ba58abd7346d24caefafe4272aea` |

Также в ходе аудита непосредственно проверены:
- `src/riskwatch/runner.py`
- `src/riskwatch/forecast.py`
- `src/riskwatch/methodology.py`
- `.github/workflows/riskwatch.yml`
- `riskwatch_state.json`
- `.github/workflows/test.yml` и CI workflow.

## 3. Результаты аудита состояния

Срез `riskwatch_state.json` на контрольной версии:
- 500 событий;
- 80 записей decisions;
- 200 записей forecasts;
- 192 прогноза с outcome, 8 без outcome;
- среди 192 разрешённых: 173 с outcome=0 и 19 с outcome=1;
- у всех 200 forecast records `raw_probability = 0`;
- `issued_probability` находилась в диапазоне 1.2–18.3;
- все 80 сохранённых decisions имеют `analysis_provider = fallback` и `analytical_status = FAILED_AI`;
- последние 7 прогнозов можно сопоставить с decisions по времени, и все 7 соответствуют fallback / FAILED_AI;
- у 500 из 500 событий отсутствуют `published_ts`, `published` и `date`; имеется только `ts`;
- в forecast records отсутствуют `analysis_provider` и `analytical_status`, поэтому происхождение большей части исторических прогнозов восстановить нельзя;
- `regional_cursor = 750`, `regional_cycle = 0`;
- 200 forecast IDs уникальны, 29 разных evidence fingerprints.

**Ограничение доказательств:** нельзя утверждать, что все 200 исторических прогнозов были созданы при отказе AI. Для 80 decisions и 7 последних сопоставленных forecasts fallback подтверждён; происхождение остальных исторических прогнозов не установлено. Все старые записи без доказуемого происхождения должны считаться legacy/unverified, а не автоматически объявляться сбойными или валидными.

## 4. Реестр дефектов

| ID | Дефект | Статус аудита | Приоритет |
|---|---|---|---|
| DEF-01 | При отказе AI fallback может превращаться в числовую вероятность после калибровки | Подтверждён | P0 |
| DEF-02 | Время обнаружения события может использоваться как дата публикации при разрешении прогноза | Подтверждён | P0 |
| DEF-03 | Сценарий с датой 20.09.2026 жёстко зашит в код/промпты и устарел | Подтверждён | P0 |
| DEF-04 | Региональный курсор 750 нормализуется в 38/39, но workflow сохраняет max(750, 39), из-за чего курсор повторно застревает | Подтверждён | P0 |
| DEF-05 | У всех 200 сохранённых прогнозов raw_probability=0; происхождение старых записей в основном неизвестно | Факт подтверждён; provenance исторических записей неполон | P0 |
| DEF-06 | У всех 500 событий в state отсутствуют подтверждённые даты публикации | Подтверждён | P1 |
| DEF-07 | Логика разрешения прогнозов дублируется в runner.py и forecast.py | Подтверждён | P1 |
| DEF-08 | Telegram-доставка не проверяет в достаточной мере HTTP-ответ и JSON ok, отсутствует надёжный retry/result record | Подтверждён | P2 |
| DEF-09 | Покрытие тестами неполное; два теста региональной ротации пропущены | Уточнён: test.yml уже запускает pytest -q | P2 |
| DEF-10 | Нет отдельной полноценной документации RiskWatch | Подтверждён | P2 |
| DEF-11 | Отчёт показывает 193 resolved, сохранённый state содержит 192 | Причина подтверждена: calibration summary считается до обрезки истории до 200 записей в workflow | P1 |

### Дополнительные находки

1. В `ai.py` успешные ветви валидации могут маркировать провайдера как `openai`, даже если фактически использовался FreeLLMAPI. Это ломает доверие к одному лишь полю provider. Исправить фактическую маркировку провайдера и модели.
2. `forecast.py` и `runner.py` содержат дублирующую реализацию root outcome / forecast resolution. Оставить один источник истины.
3. `riskwatch.yml` при compact_forecast не сохраняет provenance (provider/status/model), что делает историческую атрибуцию невозможной.
4. В `runner.py` локально задаётся batch size 1, несмотря на более широкую конфигурацию региональных шаблонов.
5. В `test_regional_rotation.py` два теста помечены skip и относятся к прежней схеме 801 запрос, а не к новой ротации 89 регионов.
6. Bing redirect decoder использует сомнительную обработку base64 URL-safe значений и padding; отдельный тест/исправление допускаются после воспроизведения.
7. `SOURCE_TEMPLATES` / `REGIONAL_TEMPLATES` объявлены в конфигурации, но фактический production path использует `plan_queries(region)` / fallback queries. Перед изменением источников требуется отдельная проверка ожидаемого поведения.
8. В `riskwatch.yml` сохраняются последние 200 forecasts, а decisions ограничиваются 80. Это ограничивает аудит истории.

## 5. Согласованные параметры конфигурации

В `src/riskwatch/config.py` добавить настройки в `Settings`, читаемые из переменных окружения:

| Настройка | Переменная окружения | Значение по умолчанию |
|---|---|---|
| `scenario_id` | `RISKWATCH_SCENARIO_ID` | `prisoner_mobilization` |
| `scenario_question` | `RISKWATCH_SCENARIO_QUESTION` | «Будут ли мужчин из мест лишения свободы, прежде всего из исправительных колоний, мобилизовывать/привлекать к военной службе в период до 30 июня 2027 года?» |
| `scenario_valid_until` | `RISKWATCH_SCENARIO_VALID_UNTIL` | `2027-06-30` |
| `regional_batch_size` | `RISKWATCH_REGIONAL_BATCH_SIZE` | `5` |
| `max_forecasts` | `RISKWATCH_MAX_FORECASTS` | `500` |

Дата `SCENARIO_VALID_UNTIL` трактуется как конец указанного календарного дня UTC. После истечения срока генерация новых прогнозов запрещена; run должен явно вернуть `SCENARIO_EXPIRED`. Срок действия сценария не подменяет индивидуальный `deadline_ts` уже созданного прогноза.

Старый смысл сценария сохраняется, обновляется временной горизонт. Старый вопрос и дата должны быть удалены из всех активных системных промптов, включая `SYSTEM` и `WEB_SEARCH_SYSTEM` в `ai.py`, а также из иных активных мест использования. Не создавать дублирующие константы в methodology.py: единый источник вопроса — Settings.

## 6. Архитектура исправлений

### 6.1. Валидность AI и запрет фиктивной вероятности (DEF-01, DEF-05)

Прогноз допускается к активной калибровке только при одновременном выполнении всех условий:

```python
ai_valid = (
    decision.get("analysis_provider") == "openai"
    and decision.get("analytical_status") == "OK"
    and str(decision.get("hallucination_guard", "")).startswith(
        "passed_evidence_gate"
    )
)
```

Поле `analysis_provider` должно отражать фактически использованный провайдер. FreeLLMAPI не должен маркироваться как OpenAI. Сохранять `model_name`.

При `ai_valid is False`:
- `model_probability`, `probability`, `model_risk`, `risk` устанавливаются в `None`;
- confidence = 0;
- не вызывать `calibrate_probability()` для подстановки числовой вероятности;
- не создавать обычный forecast record через `save_forecast()`;
- явно сохранить диагностический статус/ошибку в decision/telemetry.

В forecast record и compact state сохранять `analysis_provider`, `analytical_status`, `model_name`, `resolution_status`, а также диагностические поля ошибки, если они доступны. В `_resolved()` учитывать только записи с outcome 0/1, provider=openai, status=OK и без `legacy_unverified`.

### 6.2. Временные метки и резолв (DEF-02, DEF-06, DEF-07)

Для обратной совместимости оставить `ts` техническим временем добавления/сортировки Store. Добавить `discovered_ts` как явное время обнаружения. Не использовать ни `ts`, ни `discovered_ts` как дату публикации.

Функция публикационной даты в `forecast.py` должна читать только проверенные поля `published_ts`, `published`, `date`. Событие без подтверждённой даты публикации не может закрывать прогноз как positive или negative.

Удалить локальные дубликаты root outcome / resolve из runner.py и использовать единую реализацию из forecast.py.

Положительный outcome=1 допустим только при обнаружении root event с подтверждённой датой публикации внутри индивидуального окна прогноза `[created_ts, deadline_ts]`.

### 6.3. Строгий Coverage Gate для outcome=0

Каждый запуск должен сохранять снимок наблюдаемости, связанный с временной меткой запуска:
- `window_ts`;
- `regions_checked` (список конкретных уникальных регионов);
- `regions_checked_count`;
- `queries_executed`;
- `queries_failed`;
- `dated_events_found`;
- по возможности идентификаторы/категории проверенных федеральных и региональных запросов и признак полноты их выполнения.

При разрешении конкретного прогноза анализируются все снимки запусков, попавшие в его окно `[created_ts, deadline_ts]`, и только события с подтверждённым `published_ts` внутри этого окна.

Отрицательный outcome=0 разрешён только при доказанной наблюдаемости за период:
1. подтверждено достаточное покрытие: полный региональный цикл с проверкой множества уникальных регионов (не простая сумма повторных проверок) либо выполнены все запланированные федеральные/региональные запросы;
2. `queries_failed == 0` и `queries_executed > 0` для учитываемых запусков;
3. в окне есть свежие валидные события с подтверждённым `published_ts` внутри окна; ни одно из этих событий не является `_root_event(e)`.

Если хотя бы одно условие не выполнено, прогноз закрывается как:
- `resolved = True`;
- `outcome = None`;
- `resolution_status = "unresolved_insufficient_coverage"`.

Не трактовать отсутствие найденной записи в локальной базе как доказательство отсутствия события в реальном мире. Нельзя считать coverage доказанным только потому, что поиск не завершился исключением. Необходимо хранить snapshots, относящиеся к индивидуальному окну прогноза.

### 6.4. Региональная ротация (DEF-04)

Параметр по умолчанию: `REGIONAL_BATCH_SIZE = 5`, 89 регионов.

Алгоритм должен сохранять границу цикла, а не делать слепое `(cursor + batch_size) % n`:
- для обычного батча: `end = min(start + batch_size, len(REGIONS))`;
- `wrapped = end >= len(REGIONS)`;
- если `wrapped`: `next_cursor = 0`, `regional_cycle += 1`;
- иначе `next_cursor = end`.

Для 89 регионов и batch=5:
- запуски 1–17 покрывают индексы 0–84, курсор после них 85;
- запуск 18 покрывает последние 4 региона, индексы 85–88, затем курсор 0 и cycle +1.

Сохранять `regions_checked` с каждым запуском. Покрытие цикла проверять по уникальным регионам. Старое значение cursor=750 мигрировать контролируемо с резервной копией, а не полагаться на `max(remote, local)`. В workflow записывать локальный прогресс текущего запуска при наличии единственного writer/concurrency guard.

### 6.5. Единый лимит истории и статистики (DEF-11)

`MAX_FORECASTS = 500` должен быть единым значением, задаваемым Settings. `Store.forecasts()` / `replace_forecasts()` / `save_forecast()` должны применять единый лимит согласованным образом. Workflow compact/persist должен использовать тот же лимит 500.

`calibration_summary(resolved)` должен вычисляться по тому же финальному массиву прогнозов, который будет сохранён в state после обрезки. Нельзя считать статистику до удаления старейшей записи, а затем сохранять другой набор.

### 6.6. Telegram (DEF-08)

Переписать `telegram(text)` с результатом вида:
```python
{"sent": bool, "status_code": int | None, "error": str | None}
```

Требования:
- максимум 3 попытки;
- повторять при сетевых ошибках и HTTP 429/5xx;
- успех только при HTTP 200 и JSON `ok is True`;
- фиксировать результат в `decision["telegram_delivery"]` и compact decision;
- безопасно отображать отсутствующие значения как `UNAVAILABLE`, не допускать `None%`.

### 6.7. Провайдер AI и происхождение

В `ai.py` проверить обе успешные ветви (основной провайдер и FreeLLMAPI). Provider/model должны отражать реальный путь исполнения. Любой fallback, не прошедший согласованный валидатор, не участвует в прогнозной калибровке. Ошибка/отказ AI не должны маскироваться под нулевую исходную вероятность с последующей калибровкой.

## 7. Миграция текущего state

Добавить одноразовый `scripts/migrate_state.py`. Скрипт должен:
1. создать неизменяемую резервную копию `riskwatch_state.json` (например, `riskwatch_state.json.bak`) до записи;
2. проверить структуру JSON и прервать работу без изменения исходника при ошибке;
3. пометить исторические прогнозы без доказуемого provider/provenance как `legacy_unverified: true`, `analysis_provider: "unknown_legacy"`;
4. не удалять и не переписывать их исходные значения и timestamps;
5. исключить legacy_unverified из активной калибровки;
6. нормализовать застрявший `regional_cursor: 750` контролируемо в 0 с сохранением `regional_cycle: 0`, записав в журнал миграции исходное и новое значение;
7. быть идемпотентным либо явно отказываться от повторного запуска после успешной миграции;
8. поддерживать dry-run и проверку результата до замены исходного state.

Миграцию сначала проверять только на копии state. Не запускать на рабочем state до успешного тестирования и явного согласования.

## 8. Автотесты и приёмка

Существующий `.github/workflows/test.yml` уже запускает `pytest -q`; не создавать дублирующий полный прогон без причины. `ci.yml` может оставить быстрые lint/compile/import checks. Новые тесты должны автоматически попадать под существующий pytest workflow.

Добавить/обновить тесты:

1. provider=fallback или неполный hallucination_guard: probability/risk=None, confidence=0, прогноз не сохраняется.
2. фактический FreeLLMAPI provider никогда не маркируется openai.
3. событие только с discovered_ts/ts не закрывает прогноз как outcome=1.
4. событие с валидной датой публикации вне окна не закрывает прогноз.
5. просроченный прогноз без достаточного coverage получает unresolved_insufficient_coverage и outcome=None.
6. coverage не проходит, если повторно проверялся один регион вместо полного множества уникальных регионов.
7. coverage не проходит при queries_failed > 0 либо queries_executed == 0.
8. coverage проходит только при соблюдении всех согласованных условий, включая свежие датированные события без root event.
9. региональный batch=5 проходит 89 уникальных регионов за 18 запусков; 18-й батч содержит 4 последних региона, cursor=0, cycle увеличен.
10. старый cursor=750 корректно мигрирует; workflow не возвращает его обратно через max().
11. scenario expired: SCENARIO_EXPIRED, новый forecast не создаётся.
12. Telegram: HTTP 200 + ok=false, HTTP 500, 429, сетевой timeout, успешный 200 + ok=true; проверка retry limit.
13. calibration summary и persisted state используют один и тот же срез 500 forecasts.
14. forecast resolver реализован в одном месте, без конкурирующей копии в runner.py.
15. compact forecast сохраняет provider/status/model/resolution/legacy provenance.

Приёмка:
- `git apply --check` проходит на точной контрольной версии;
- ветка разработки не содержит изменений в `main`;
- миграция проверена на копии;
- полный `pytest -q` проходит;
- compile/import checks проходят;
- diff просмотрен на предмет посторонних изменений;
- ручная проверка отчёта подтверждает отсутствие вероятности при FAILED_AI, прозрачный региональный охват и честный unresolved outcome;
- никаких платных API/ключей/обязательных подписок не добавлено.

## 9. Последовательность разработки

1. Сверить текущую голову ветки с контрольным commit и проверить, что в ветке нет чужих изменений.
2. Реализовать config и единый сценарий, включая все промпты.
3. Исправить фактическую маркировку AI provider/model и ai_valid gate.
4. Исправить timestamps, provenance и единую resolution logic.
5. Реализовать telemetry snapshots и строгий coverage gate.
6. Исправить ротацию и workflow persistence.
7. Синхронизировать лимит истории и calibration summary.
8. Исправить Telegram.
9. Добавить миграцию и тесты.
10. Применить patch в отдельной ветке, выполнить `git diff --check`, `pytest -q`, compile/import checks.
11. Проверить миграцию на копии state и провести финальный аудит diff.
12. Только после отдельного согласования создавать PR; не сливать автоматически.

## 10. Источники контрольной версии

- Репозиторий: https://github.com/porejrosebostan40-cmd/razvedchik-osint
- Контрольный commit: https://github.com/porejrosebostan40-cmd/razvedchik-osint/commit/af5c4e9c7eb287b24391da6f00dbc15c3c1bae00
- RiskWatch source: https://github.com/porejrosebostan40-cmd/razvedchik-osint/tree/af5c4e9c7eb287b24391da6f00dbc15c3c1bae00/src/riskwatch
- Workflow: https://github.com/porejrosebostan40-cmd/razvedchik-osint/blob/af5c4e9c7eb287b24391da6f00dbc15c3c1bae00/.github/workflows/riskwatch.yml
- State: https://github.com/porejrosebostan40-cmd/razvedchik-osint/blob/af5c4e9c7eb287b24391da6f00dbc15c3c1bae00/riskwatch_state.json

---

## 11. Статус реализации (29.12.2026)

Реализация внесена в ветку `fix/riskwatch-integrity-p0` отдельными коммитами поверх сохранённого audit/spec baseline.

Изменённые файлы:
- `.github/workflows/riskwatch.yml`: workflow работает с текущей веткой, не делает reset/push в main; сохраняет telemetry и provenance; локальный cursor/cycle имеет приоритет при единственном writer; лимит forecast history — 500; concurrency сериализован.
- `src/riskwatch/config.py`: параметры сценария, даты, batch size и лимита истории вынесены в Settings/env.
- `src/riskwatch/ai.py`: вопрос сценария централизован; фактический провайдер и model_name сохраняются, FreeLLMAPI не маркируется как OpenAI.
- `src/riskwatch/methodology.py`: scenario_id берётся из Settings.
- `src/riskwatch/store.py`: discovered_ts и telemetry snapshots; лимит forecasts берётся из Settings; дубликаты событий дополняются позднее полученными publication dates.
- `src/riskwatch/forecast.py`: публикационная дата больше не берётся из ts; реализован строгий negative Coverage Gate; unresolved outcome исключён из калибровки; калибровка требует подтверждённого OpenAI provenance.
- `src/riskwatch/runner.py`: AI validity gate до калибровки, запрет forecast при невалидном AI, региональный batch=5, 89 регионов/18 запусков, сценарный expiry, единый resolver, Telegram response/retry/result persistence.
- `src/riskwatch/cli.py`: в итоговый отчёт добавлены model_name и статус Telegram-доставки.
- `scripts/migrate_state.py`: opt-in dry-run migration, резервная копия перед записью, legacy_unverified, сброс устаревшего cursor с записью в migration_log.
- `tests/test_regional_rotation.py`, `tests/test_forecast_integrity.py`, `tests/test_riskwatch.py`, `tests/test_architecture_invariants.py`, `tests/test_failure_modes.py`: обновлённая ротация и проверки временных меток, coverage, provenance, migration, Telegram, старых тестовых ожиданий.
- `scripts/test_bing_decode.py`: диагностический скрипт защищён от выполнения при pytest collection.

**Не выполнено автоматически:** миграция реального `riskwatch_state.json` не запускалась; рабочее состояние не изменялось. Перед применением миграции нужно выполнить dry-run на копии и отдельно проверить резервную копию.

**Проверка CI:** GitHub Actions `RiskWatch tests` завершился успешно на commit `f82ed8ef76df5957a6b810fde7c866e899d3a9ab`: `109 passed`. Более поздний commit с обновлением CLI-отчёта также отправлен в CI; его результат на момент этой записи ещё ожидается.

**Ограничения:** ветка `main` не изменялась; PR не создавался и merge не выполнялся.
