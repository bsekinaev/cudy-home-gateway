# План релизов

## Дополнение владельца — 01.12.2026: Incident Recovery & Reliability Engineering

**Статус:** восстановление сети подтверждено владельцем; инженерные исправления
запланированы, не реализованы и не приняты. Рабочий production не менять без
отдельного разрешения. Это дополнение к [WORK MASTER #7](https://github.com/bsekinaev/cudy-home-gateway/issues/7)
и HG-100–105, а не замена прежнего плана. HGREL — идентификаторы требований,
не отдельные GitHub Issues.

### RCA и границы доказательств

- При отказе настроенных VPN-кандидатов прямой WAN был доступен; отключение MAIN
  вернуло прямой интернет. Повторные проверки резервов наблюдались, но инициаторы
  всех перезапусков не установлены.
- После импорта подписки появились рабочие кандидаты, были потеряны привязки и
  список резервов; REDMI получил `examplenode`. Это отдельный доказанный дефект
  обновления, а не доказанная первопричина первоначального отказа.
- Статус Torrent OK расходился с результатом HTTPS через live SOCKS. vtest
  корректно отказался рекомендовать переключение при противоречивых данных.
- Владелец восстановил MAIN, Torrent, REDMI и два резерва посредством UCI
  и контролируемого перезапуска, сохранив shunt и IPv4 Kill-Switch.
  Затем 18/18 HTTPS-проверок MAIN/Torrent успешны; владелец подтвердил
  восстановление интернета. Tailscale восстановил DERP; Telegram API доступен,
  но доставка ботом и внешний клиент Tailscale требуют отдельной приёмки.
- Присутствие IPv4 Kill-Switch и счётчики перехвата не доказывают отсутствие
  IPv6/DNS-утечек. Первоначальный триггер (включая гипотезу устаревшей подписки)
  и причина всех перезапусков остаются открытыми.
- Приватные raw RCA, backup, идентификаторы подключения, IP и секреты
  не публиковать. В evidence index включать только обезличенные доказательства.

### Сквозной backlog и привязка к существующим задачам

| ID | Приоритет | Родитель | Требование / критерий приёмки |
|---|---|---|---|
| HGREL-001 | P0 | #45, #48 | Read-only аудит фактического HEAD, runtime, внешних writers, UCI, cron/procd и двух ноябрьских/декабрьского RCA; проверенный приватный post-recovery backup, карта владельцев и раздельные факты/гипотезы. |
| HGREL-002 | P0 | #46, #47 | Config Integrity Validator: ссылки существуют, активная роль не использует Example, резервный пул и shunt/ACL валидны; выявление drift, никаких самостоятельных writes из валидатора. |
| HGREL-003 | P0 | #46 | Safe Subscription Update: скачать, stage, сопоставить роли, проверить кандидатов, apply, verify, commit/rollback; пустая/повреждённая подписка и отсутствие годных замен не меняют production; защита штатного LuCI/cron пути или явное ограничение unsupported writers. |
| HGREL-004 | P0 | #46 | Node Registry: стабильное сопоставление по параметрам подключения и подписке, не по UCI-ID/имени; ролевые пулы MAIN, REDMI, Torrent; неоднозначность требует retest; специализированные ноды не назначаются MAIN автоматически. |
| HGREL-005 | P0 | #48 | End-to-End Health Core: отдельно process/socket/transport/DNS/HTTPS/capability/client, freshness и scope; WAN probe реально direct, SOCKS probe реально через нужный порт; UNKNOWN при отсутствии client evidence. |
| HGREL-006 | P0 | #46 | Recovery Coordinator: единый writer, lock/fence, проверка drift, идемпотентность, журнал, crash recovery; аудит native PassWall2 failover и vtest, отключение конкурента только после проверки заменяющего механизма. |
| HGREL-007 | P0 | #46 | Circuit Breaker: bounded attempts, cooldown, hysteresis, отдельный WAN failure; exhausted pool не вызывает restart storm, не ослабляет policy. |
| HGREL-008 | P0 | #46, #47 | REDMI VPN-ONLY: независимая health/recovery роль, проверенный резерв, fail-closed IPv4/IPv6/DNS даже при restart/reboot/drift; отдельный client acceptance; не менять другие ACL. |
| HGREL-009 | P1 | #46, #50 | vtest: ролевые рейтинги, история, временный vs live evidence, bounded process ownership; сохранять guard против несогласованных результатов; не разрешать самостоятельную смену MAIN. |
| HGREL-010 | P1 | #47, #48 | DNS: различать DNS/transport failure, проверить REDMI DNS path и утечки; не ослаблять защиту для восстановления. |
| HGREL-011 | P1 | #48 | Tailscale: control plane, DERP, реальный remote client; восстановление после restart, не выдавать process за доступность. |
| HGREL-012 | P1 | #48 | Telegram: проверка реальной доставки и bot poller, retry/backoff, без утечки токенов. |
| HGREL-013 | P1 | #48, #50 | Incident Journal: correlation ID, инициатор, причины, действия, результат, bounded rotation/flash budget. |
| HGREL-014 | P1 (интеграция) | #52 | SIGNUM: внешний heartbeat и события, dedup/recovery; существующий P0 gate HG-105 сохраняется; локальное ядро автономно, внешний сервис opt-in. |
| HGREL-015 | P2 | #50 | LuCI diagnostic panel — отложенное предложение, требует отдельного решения владельца; действующий Telegram-first/no Web UI сохраняется. |
| HGREL-016 | P2 | #50 | История доступности и качества, долгосрочная статистика; не блокирует 1.0. |

### Порядок реализации и ограничения

0. HGREL-001: production freeze, [baseline и карта источников записи](reports/HGREL_001_BASELINE.md); сверить #40,
   #45–52 и существующие MAIN transactions, не дублировать готовый код.
1. HGREL-002/004: валидатор и реестр; модели политик и private snapshots.
2. HGREL-005: health/evidence в observe-only, без writes.
3. HGREL-006/007/008: координация, bounded recovery и REDMI fail-closed;
   сначала изолированный стенд, затем owner-approved opt-in.
4. HGREL-003: staging subscription transaction на проверенном механизме
   конфигурационных транзакций (не путать с deployment HGDEPLOY2).
5. HGREL-009–013: обязательная проверка safety/evidence для 1.0; расширения
   Operational Intelligence после 1.0 по HG-110.
6. HGREL-014: совместимый контракт с [SIGNUM](https://github.com/bsekinaev/SIGNUM)
   по #52, внешний heartbeat timeout, аутентификация, повторная доставка;
   отсутствие heartbeat само по себе не устанавливает причину сбоя.
7. #49: точный candidate, CI/review/LAB/VM, owner-approved LIVE, soak,
   release notes и только затем stable tag. HGREL-015/016 не блокируют 1.0.

Сохраняются предыдущие milestones и owner gates. Автоматический recovery
не может стать SPOF data plane. При отказе WAN не перебирать VPN.
При исчерпании пула: прямые разрешённые маршруты остаются direct,
PROXY_ALWAYS и REDMI не переходят на прямой WAN, доступ к локальному
management сохраняется. Политику TORRENT_FALLBACK отдельно сверить с владельцем,
не менять автоматически. Backup/rollback не считаются успешным восстановлением,
если прежние серверы недоступны; требуется post-check.
Никакой autonomous mutation до отдельного owner approval; опасные LIVE
fault injection, reboot, sysupgrade и изменения firewall/UCI требуют разрешения.
Секреты и private config не публикуются, ресурсы RAM/CPU/flash ограничены.

### Регрессионная матрица (30 предложенных сценариев)

| Группа | Сценарии |
|---|---|
| Конфигурация (8) | Пустая/повреждённая подписка; удаление MAIN; удаление всех backup; удаление REDMI; назначение Example; смена UCI-ID; неуспешный apply/rollback. |
| Recovery (9) | Отказ одной MAIN; отказ всего пула; только Torrent; только REDMI; падение Xray; порт открыт, HTTPS fail; WAN down; intermittent timeout; concurrent writers. |
| Security (6) | REDMI без VPN; Kill-Switch при restart; IPv6 leak; DNS leak; изменение IP REDMI; reboot при отказе VPN. |
| Transactions/services (7) | Crash Apply; crash Verify; повтор незавершённой транзакции; Tailscale recovery; Telegram recovery; SIGNUM unavailable; heartbeat missing. |

Сначала автоматизированные/unit/integration/fault-injection тесты в изоляции,
далее проверенный release kit через HGDEPLOY2 и отдельная LIVE-приёмка владельца.
Проверять независимый доступ LAN, ограничивать disruption, хранить private
backup и выполнять bounded rollback при нарушении gates.

### Дополнительные release gates и предварительные SLO

- HGREL P0 приняты; существующие gates #45–49 и #52 не ослаблены.
- Цели при наличии доступного резерва: detection до 60 с; MAIN/REDMI recovery
  до 120 с; значения калибровать на физическом TR3000, не выдавать за измерения.
- Стартовая модель для LAB: lightweight probe 15 с, 3 последовательных отказа,
  до 2 recovery attempts за цикл, cooldown 10 мин; не production defaults.
- Ноль назначений Example, неконтролируемых конкурирующих изменений,
  нарушений защищённой политики и обнаруженных утечек в тестовых сценариях;
  100% critical acceptance PASS, 7 суток наблюдения перед stable.
- Документировать commit/tree, CI/VM/LAB/LIVE scope, owner approval, rollback
  evidence; сохранять различие IMPLEMENTED / CI PASS / LIVE PASS / BLOCKED.
- Текущий статус плана: APPROVED_SCOPE / IMPLEMENTATION_PENDING.
  Следующая задача: HGREL-001, read-only аудит и фиксация рабочего baseline.

---

## Актуальная программа после ответов владельца

Актуализация 24.11.2026: мониторинг `1fc822c` установлен, команды Telegram
и интернет клиентов подтверждены владельцем. Фактическая доставка событий и
полнота длительной истории остаются предметом наблюдения. Проверочные звонки
внутри сети и вне сети прошли по сообщению владельца; исходная причина
временного сбоя не установлена. Сетевые настройки не изменялись.

Текущий приоритет: завершить инструменты диагностики WAN и звонков (PR #37),
затем подготовить runtime к смене провайдера: корректное обнаружение маршрута,
DHCP/static/PPPoE, привязка интерактивного кэша к сетевому контексту и новый
путь обновления от установленного `1fc822c`. Далее — проверяемый приватный backup,
удобная диагностика REDMI и улучшение Telegram-сводок. Web UI не планируется.
Фактический перенос провайдера и изменения конфигурации выполняются отдельно.

По приоритету владельца от 21.11 сначала выполнены независимый сбор,
сообщения WAN/DNS/MAIN/REDMI, история и сводки. [Выпуск мониторинга](https://github.com/bsekinaev/cudy-home-gateway/releases/tag/v0.5.0-dev.20261121)
опубликован от baseline `62b5c4a`: CI 16/16, native monitor 66/66.

Owner Preflight/Apply/Verify прошли, уведомления четырёх направлений включены.
[LIVE-отчёт установки](reports/MONITORING_20261121_LIVE.md). Следующие действия: проверка
Telegram/клиентов, затем 24–72 часа наблюдения. После приёмки вернёмся
к подготовке WAN для нового провайдера или вышестоящего роутера на прежнем порту.
[Актуальный план](OBSERVABILITY_PLAN.md). Разделы ниже сохраняют историю решений.

## Ближайшие milestones — 20.11.2026

Последовательное обновление `fb8d9e3b021db592e369290df9753e65cead484d`
установлено владельцем: Apply PASS, отдельный Verify PASS, selftest 62/0,
doctor 11/0/0. Владелец подтвердил: «Всё установилось и работает».
[Приёмка на CUDY](reports/HGDEPLOY2_OWNER_SERIES_20261120_LIVE.md).
Первый UI-патч и путь последующих обновлений закрыты. Следующий выпуск —
DNS-наблюдения REDMI; затем уведомления о сбое и восстановлении.

После исследования похожих проектов порядок уточнён:
[краткий план с картинками](OBSERVABILITY.md),
[сравнение первичных источников](research/2026-11-20-monitoring-projects.md),
[переработанный проект](superpowers/specs/2026-11-20-internet-observability-revised-design.md).
Сначала проверяем общий контракт измерения и DNS-инструмент; затем DNS/freshness,
расширенный безопасный путь поставки, независимый сбор с ранним накоплением
истории, доставка/группировка и Telegram-сводки. Новые параметры пока проектные.

Owner incremental update `d2039b6c62da3aa458f720af1c46fb619aee48dd`
установлен: COMMITTED, отдельный Verify PASS, selftest 62/0, doctor 11/0/0.
[LIVE evidence](reports/HGDEPLOY2_OWNER_UPDATE_20261118_LIVE.md).
Владелец подтвердил ответ /status и интернет на компьютере и REDMI:
[client acceptance](reports/HGDEPLOY2_OWNER_UPDATE_20261118_CLIENT_ACCEPTANCE.md).
Расширенные сценарии Telegram и soak ещё ожидаются.

Владелец выбрал Telegram основным пультом; веб-интерфейс пока не нужен.
Последовательность: достоверный статус → полезные уведомления → удобная главная
→ лёгкая диагностика → история качества → безопасное управление/восстановление.
[Первый выпуск и границы](superpowers/specs/2026-11-18-internet-observability-design.md).

1. Честно обозначить scope/freshness уже имеющихся доказательств в Telegram;
   REDMI process/policy не выдавать за подтверждение клиентского интернета.
2. Подготовить проверенный путь последующего обновления установленного d2039b6
   и других модулей. Прежний immutable kit повторно не применяется.
3. Добавить bounded DNS observations REDMI с обнаружением актуального runtime;
   затем принять уведомления о сбое/восстановлении, anti-noise и mute.
4. Наблюдение 24–72 часа; сводка инцидентов и качество связи.
5. vtest runner, Safe Actions, MAIN transactions и backup — отдельными milestones
   по существующим safety gates. Автоматическая смена MAIN не добавляется.

Пункты 1–2 завершены: observer UI установлен, последовательный updater прошёл
CI 15/15, native owner-series 67/67, V1 regression 81/81 и независимое review.
Owner Apply и отдельный Verify на CUDY подтверждены. Пакет, session и журналы
сохраняются для последующих обновлений и восстановления. Production rollback
и восстановление после перезагрузки остаются отдельными LIVE-проверками.
[План реализации](superpowers/plans/2026-11-18-owner-update-generations.md).

## Предыдущая очередь — 21.10.2026 (история)

HGDEPLOY2 production migration завершена: RC-B 20261020.2, source
`62592457237e7f026786c086d1ca6fdd4b6c095d`, COMMITTED / Owner Verify PASS.
Текущий установленный runtime — `0.5.0-dev`. Предыдущие production rollback
подтверждены владельцем. Они не доказывают rollback нового updater.

1. P0: принять отдельный owner-controlled HGDEPLOY2 updater в disposable VM,
   включая SIGKILL/reboot, отказ при drift/foreign writer и возврат на HGDEPLOY2.
2. Выпустить immutable owner kit только после exact-source CI/review/VM gates.
   Telegram PR #30 уже merged, но не установлен на CUDY.
3. Owner поэтапно обновляет Telegram после проверки резервного доступа;
   затем LIVE UX acceptance и read-only soak 24–72 часа.
4. 0.5: завершить LIVE notification delivery/recovery acceptance.
5. 0.6: vtest с owned processes, quotas, progress и уведомлениями; без автосмены MAIN.
6. 0.7: Safe Actions с явным owner opt-in.
7. 0.8: MAIN Transactions со snapshot, writer coordination, post-check и rollback;
   production требует отдельной приёмки.
8. 0.9: coherent private backup, rotation, audit и проверенный restore.
9. 1.0: owner LIVE acceptance, длительный soak, восстановление, документация;
   затем stable tag. Sysupgrade restore пока NOT_TESTED.

Завершать один milestone перед следующим. Не запускать параллельно крупные
подсистемы. [Текущий updater и owner soak](HGDEPLOY2_OWNER_UPDATE.md).

## 0.1 — Foundation ✅

* read-only preflight целевого роутера;
* фиксация runtime и ограничений;
* структура проекта;
* базовые правила безопасности и хранения секретов.

**Статус:** завершён 21.09.2026. Data plane не изменялся.

---

## 0.2 — Gateway CLI ✅

* `gateway status`;
* `gateway status --json`;
* `gateway doctor`;
* `gateway selftest`.

**Статус:** завершён 21.09.2026. Regression-test: `version`, `status`, `status --json`, `doctor`, `selftest` — успешно; data plane не изменялся.

---

## 0.3 — Status & System ✅

* WAN, DNS, MAIN, egress;
* Torrent, Redmi, ASATA, Tailscale;
* uptime, load, RAM, flash, time sync;
* состояния OK/DEGRADED/DOWN/UNKNOWN/MAINTENANCE.

**Статус:** завершён 21.09.2026. Human/JSON status, fault-injection negative-tests, `doctor` и `selftest` проверены на целевом CUDY; data plane не изменялся.

---

## 0.4 — Telegram read-only ✅

* BotFather и secrets provisioning;
* long polling;
* русский inline dashboard;
* whitelist user/chat;
* защита от replay и устаревших callbacks.

**Статус:** завершён 22.09.2026. На целевом CUDY проверены long polling, inline refresh через `editMessageText`, whitelist, stale/replay/TTL callbacks, singleton lock, procd respawn и autostart. Data plane не изменялся.

---

# 0.5 — Health & Alerts ← текущий этап

## Реализовано ✅

* Health Core: нормализованные local/service observations;
* incident journal + hysteresis/debounce;
* freshness-aware и адаптивные внешние проверки;
* persistent notification queue;
* queued notification projection из incident events;
* CI checkpoint: GitHub Actions static/runtime-contract checks;
* CD checkpoint: read-only Tailscale router smoke проверен;
* release bundle: сборщик, manifest/SHA256, строгая проверка и CI artifact проверены;
* controlled install/rollback и workflow CD реализованы.

## Реализовано в отдельной ветке; приёмка ожидается

* notification dispatcher: durable attempt/receipt, bounded batch, flock/CLOEXEC;
* Telegram adapter с MAIN SOCKS и безопасным Torrent fallback;
* retry/backoff и глобальная пауза Telegram retry_after;
* recovery summary, CLI mute/categories, opt-in procd worker;
* идемпотентный Gateway sysupgrade persistence allowlist;
* строгая проверка канонической семантики ASATA nft rule в status collector;
* 46 notification/ASATA tests, включая SIGKILL, corrupt state, compaction/redo и transport parser;
* подробности: `docs/NOTIFICATIONS.md`.

## Остаётся до закрытия 0.5

* PR #6: CI SUCCESS, review выполнен, merge `93586f1`;
* compaction/dedup: PR #8 объединён (`3339492`), CI SUCCESS; 43 notification/ASATA tests PASS;
* LIVE delivery/reboot/procd/sysupgrade inventory, только после разрешения владельца;
* оригинальный ASATA keeper приватно изучен; независимый checker в PR #13,
  любой нужный repair заблокирован до координации external nft writers;
* разбор target-only ошибки redmi.sh в последнем CD plan;
* окончательная LIVE-приёмка ротации/persistence; backlog capacity остаётся fail-closed;

## Приёмка

* активация и финальная приёмка на CUDY ожидаются (`docs/DEPLOYMENT.md`).

---

## 0.6 — vtest

Частично: `gateway vtest --json`, SHA256/cron metadata, offline TSV сводки,
история до 20 запусков и Telegram view. Исходник получен, hash подтверждён;
23 adapter/authorization tests PASS. Runner/progress/alerts остаются BLOCKED:
нужны аудит PassWall helpers, ограничение cleanup и crash-safe process ownership.
Provider `status` не вызывается, поскольку выполняет сетевые probes.
См. `docs/VTEST.md` и `docs/SOURCE_AUDIT_2026-10-10.md`. Этап не принят.

* чтение текущего cron-run;
* история результатов;
* quick/full/capability запуск;
* уведомления без автоматической смены MAIN.

---

## 0.7 — Safe Actions

Разработаны disabled-by-default allowlist, durable TTL/nonce/message/boot confirmations,
replay protection, kernel locks/CLOEXEC, UNKNOWN crash recovery, bounded audit,
Tailscale-only MAINTENANCE и Telegram /actions. LIVE и HGDEPLOY2 bootstrap не приняты;
подробности `docs/SAFE_ACTIONS.md`.

* подтверждения;
* action locks;
* безопасные restart отдельных компонентов;
* MAINTENANCE-state.

---

## 0.8 — Transactions

**Статус:** разработан только read-only UCI planner; preflight/snapshot/apply/
rollback/recovery ещё blocked. См. [MAIN_TRANSACTIONS.md](MAIN_TRANSACTIONS.md).

* preflight ноды;
* snapshot;
* смена MAIN;
* post-check;
* transaction journal;
* rollback после ошибки/crash.

---

## 0.9 — Backup & Hardening

**Статус:** разработан host-only private archive verifier, runtime collector/
rotation/restore ещё отсутствуют. См. [BACKUP.md](BACKUP.md); LIVE не принят.

* sysupgrade backup;
* SHA256 и проверка архива;
* ротация последних 5 архивов;
* audit log;
* release rollback самого control plane.

---

## 1.0 — Stable

* soak-test без функциональных изменений;
* документация установки и восстановления;
* демонстрационный сценарий для портфолио.

### P0 11.10.2026: legacy deployment migration

Owner baseline: working 0.5.0-dev / old 18-file journal; HGDEPLOY2 и новые модули
не установлены. Read-only preflight и 28-test host migration rehearsal реализованы
отдельно; production coordinator/target procd/boot остаются BLOCKED. Не заменять
receiver отдельно, не подделывать inventory-version, не повторять bootstrap.
/etc/home-gateway sysupgrade omission (3 files) — critical blocker; новый
bootstrap allowlist исправлен, на target не применён. См. DEPLOY_MIGRATION.md.

Review fixes: own stale temporaries проверяются по exact snapshot prefix, metadata
и reserved names, только под migration/deploy fence; symlink/unrelated data
не удаляются. Actual SIGKILL до rename + relative-root refusal regressions.

Review: reset-preparation валидирует partial private tree и текущий legacy,
сохраняет flock inode/RESETTING phase до окончания очистки. Fence снимается
атомарным rename intact directory в receipt-owned sibling, cleanup повторяемый.
Interrupted prepare/reset/fence teardown negative tests; target migration BLOCKED.

Fence acquisition готовится в receipt-owned sibling и публикуется Linux
renameat2(RENAME_NOREPLACE), без unsafe fallback; own partial stage recoverable.
Legacy/rollback validation повторяется после acquisition под exclusion.
28 migration regressions включают actual SIGKILL pre-publish и foreign lock race.

Pre-mutation refusal на PREPARED/COMMITTED/ROLLED_BACK снимает только свой
fence; interrupted APPLYING/RESTORING остаётся fenced. Newer deployment/drift
не блокируется отвергнутым rollback. 28 migration tests PASS.

Temporary validation включена в conditional-unfence для pre-mutation refusal;
COMMITTED repeat также revalidates после acquisition. 28 migration tests PASS.
11.10.2026: новые private PassWall helpers статически изучены. Отдельный native
foreground ownership primitive разработан (seccomp/PDEATHSIG/locks/crash fence),
но не установлен/не wired в Gateway. Native tests не заменяют actual Xray/OpenWrt
acceptance, config/traffic/budget/runner/progress/notification остаются BLOCKED.
См. VTEST.md и PASSWALL_SOURCE_AUDIT_2026-10-11.md.
