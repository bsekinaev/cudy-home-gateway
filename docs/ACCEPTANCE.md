# Приёмка v1.0.0 — открыта

## Текущий production baseline — 20.11.2026

Владелец установил source `fb8d9e3b021db592e369290df9753e65cead484d`:
Apply и отдельный Verify PASS, selftest 62/0, doctor 11/0/0.
Подтверждение владельца: «Всё установилось и работает».
[LIVE evidence](reports/HGDEPLOY2_OWNER_SERIES_20261120_LIVE.md).
Навигация и observer status Telegram установлены. Приёмка реальной доставки
инцидентов, длительный soak, production rollback/reboot и sysupgrade restore
остаются отдельными доказательствами. Общая приёмка v1.0.0 не закрыта.

[Новый проект наблюдения](OBSERVABILITY.md) отделён от установленных возможностей.
Ниже сохранён срез 21.10.2026: его статусы «update ещё не установлен» описывают
тот момент и не отменяют подтверждённую установку 20 ноября.

## Исторический production baseline — 21.10.2026

HGDEPLOY2 RC-B 20261020.2 на CUDY TR3000 v1 / OpenWrt 25.12.5:
`COMMITTED`, отдельный Owner Verify PASS, source
`62592457237e7f026786c086d1ca6fdd4b6c095d`, transaction
`786dbec9-f1b6-4732-9ea4-23df99d372ed`. Установленный runtime `0.5.0-dev`;
selftest 62/0, doctor 11 OK / 0 WARN / 0 FAIL. Подробное owner evidence ниже.

Telegram [PR #30](https://github.com/bsekinaev/cudy-home-gateway/pull/30) merged;
exact-head `701bcd44dd0210395cbba1e48581044e4abf6b26` имеет
[CI SUCCESS 12/12](https://github.com/bsekinaev/cudy-home-gateway/actions/runs/39518047357)
и review без findings. Telegram update на CUDY ещё НЕ установлен.

Owner updater: default VM-only package; owner profile требует отдельного exact-source
VM/CI/review acceptance report. LIVE update ещё не принят. Его rollback/crash
acceptance учитывается отдельно от принятой RC-B migration и её production rollback.
Reboot persistence, длительный soak, независимый E2E traffic и фактический sysupgrade
restore остаются NOT_TESTED в рамках нового production baseline. v1.0.0 acceptance нет.

Исторические BLOCKED ниже не переписываются в PASS задним числом: итог конкретной
RC-B установки приведён в owner evidence, а остальные milestones сохраняют scope
своих доказательств. [Updater и read-only soak](HGDEPLOY2_OWNER_UPDATE.md).

Runtime остаётся `0.5.0-dev`. Эта таблица фиксирует инженерные доказательства,
а не заменяет проверку нового HEAD и приёмку владельцем. **v1.0.0 не готов.**
PASS ниже относится только к указанному automated/isolated scope. BLOCKED означает,
что требуемый production контракт или LIVE evidence ещё отсутствует. Старые
11 OK / 58 PASS на CUDY не подтверждают работоспособность нового кода.

| Критерий | Automated scope | Полная приёмка / что осталось |
|---|---|---|
| 0.5 dispatcher, receipts, retry/429, MAIN → Torrent, privacy | PASS: notification contracts в CI | BLOCKED: реальная Telegram доставка, SOCKS, procd/reboot |
| 0.5 compaction/dedup crash recovery | PASS: fault-injection/redo/locks | BLOCKED: persistent flash/reboot подтверждение |
| 0.5 ASATA полная семантика/order | PASS: [PR #13](https://github.com/bsekinaev/cudy-home-gateway/pull/13), CI 38083925353 | BLOCKED: target nft compatibility; любой repair требует координации writers |
| 0.5 sysupgrade persistence | PASS: allowlist generation contracts | BLOCKED: actual inventory/restore после owner-approved sysupgrade |
| Ошибка target staging redmi.sh | BLOCKED | Нужны exact failed release artifact и staging bytes, не installed old script |
| 0.6 last/history/private aggregates/Telegram read-only | PASS: [PR #12](https://github.com/bsekinaev/cudy-home-gateway/pull/12), CI 38081844690 | BLOCKED: target fingerprint/result observations |
| 0.6 quick/full/capability/progress/result alerts | BLOCKED | Audit реальных PassWall helpers; owned process cleanup/locks и bounded runner |
| 0.7 allowlist/TTL/identity/replay/audit/locks | PASS: 24 actual-engine/service-boundary tests, [PR #14](https://github.com/bsekinaev/cudy-home-gateway/pull/14) | BLOCKED: target rc.common/procd/service behavior, owner opt-in |
| 0.7 crash outcome и MAINTENANCE | PASS: actual SIGKILL/OS flock/health projection | BLOCKED: target persistence/reboot; UNKNOWN никогда не auto-retry |
| 0.8 read-only configuration planner | PASS: 9 BusyBox ash contracts, [PR #15](https://github.com/bsekinaev/cudy-home-gateway/pull/15), initial CI 38084049196 | Observation only, всегда preflight/apply blocked |
| 0.8 preflight/snapshot/apply/postcheck/rollback/recovery | BLOCKED | Реальные audited adapters, writer coordination, LAN/Tailscale recovery, durable journal |
| 0.9 full private backups/SHA256/last-five/restore/audit | Partial: offline verifier/vault и CP16-A synthetic static BusyBox restore в пустой private test root; [границы](BACKUP.md#cp16-a--static-synthetic-restore-rehearsal-p0-hg-103-partial) | BLOCKED: coherent capture/collector, compatible isolated boot/sysupgrade, runtime policy и physical restore/rollback; static file proof не production restore |
| Control-plane release/deploy integrity/recovery | PASS: release/deploy tests | BLOCKED: HGDEPLOY2 receiver/module bootstrap + target smoke/rollback |
| 1.0 full target negative/reboot/crash regression | BLOCKED | Только отдельное разрешение/изолированный стенд; production destructive tests запрещены |
| 1.0 длительный soak без functional changes | BLOCKED | Согласовать duration/metrics/start/end; реального soak не было |
| 1.0 documentation/release notes/stable version/tag | BLOCKED | Final behavior/limits после всех critical PASS; tag только после приёмки |

## Необходимые доказательства от владельца

* Приватно сравнить SHA256 exact failed artifact `redmi.sh` и failed staging bytes;
  не присылать credentials или полный private UCI. Зафиксировать только sanitized
  hashes, byte/syntax comparison и проверенную причину.
* Предоставить обезличенные helper sources/version для `utils.sh` и `app.sh`
  PassWall2. Передавать их как private input, не в публичный issue или CI.
* Согласовать окно и отдельные операции на CUDY. Сначала LAN access, приватный
  backup и tested rollback; не включать delivery/actions/keeper автоматически.
* Проверить actual `sysupgrade -l` inventory приватно: список может содержать
  секретные пути. Backup archive нельзя прикладывать к GitHub/CI/Telegram.
* После isolated tests провести контролируемые target smoke и safe observation.
  Не моделировать Telegram disconnect, nft/UCI corruption или убийство data plane
  на production. Результат каждой операции записывать с HEAD и timestamp.

Изменение MAIN, restore конфигурации, reboot и sysupgrade требуют отдельного
разрешения владельца. Ни одна строка BLOCKED не может быть закрыта предположением,
старым target selftest или успешным host mock test.

## Baseline владельца 12.10.2026 и P0

| Критерий | Offline | CUDY / блокер |
|---|---|---|
| HGDEPLOY1 18 → HGDEPLOY2 20 | 40 migration rehearsal tests, read-only BusyBox preflight | All 3 trusted identities PASS; BLOCKED: production coordinator, target procd/boot |
| /etc/home-gateway sysupgrade inclusion | Новый bootstrap содержит allowlist path; existing persistence contracts | Owner PASS: inclusion 3 files, 140-entry real backup, Windows SHA/tar verification; restore NOT TESTED |
| Резервный LAN-доступ | Не проверяется host CI | Ethernet SSH ранее PASS; доступный резерв требуется в actual migration window |

Подробный план установки/rollback: [DEPLOY_MIGRATION.md](DEPLOY_MIGRATION.md).
Новый штатный backup 140 entries, включая 3 private HG files, и независимые HG
backups проверены владельцем по чтению/SHA, не по restore. Private archives не публиковать.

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

## Owner LIVE HGDEPLOY2 RC-B 20261020.2 — 21 October 2026 MSK

Owner-executed migration on Cudy TR3000 v1 / OpenWrt 25.12.5:
source `62592457237e7f026786c086d1ca6fdd4b6c095d`, transaction
`786dbec9-f1b6-4732-9ea4-23df99d372ed`.

- RetireCheck, retirement of previous restored transaction, Preflight, Prepare: PASS.
- Apply: PASS; terminal phase COMMITTED; embedded Verify: PASS.
- Separate Owner Verify: PASS, COMMITTED.
- Installed selftest: 62 PASS / 0 FAIL; doctor: 11 OK / 0 WARN / 0 FAIL.
- Owner screenshot confirms Telegram status and vtest read-only responses after install.
  Status reports WAN/MAIN/Torrent/Redmi/ASATA/Tailscale/DNS OK. This is a status
  observation, not separate end-to-end traffic, soak, or reboot acceptance.
- Owner reports navigation/button usability problems; addressed separately in
  `docs/TELEGRAM.md`. New navigation patch is not yet owner-installed or LIVE accepted.

RC-B bundle SHA256:
`599ebe1d46e644bea3465b336ee74b61f5fb802569dd2c17d9bb82cf0603ef42`.
Preserve the `.2` Windows session/package and all old retired snapshots/owner labs.
Do not repeat Apply or retire the current COMMITTED transaction. Production rollback
was proven in earlier owner attempts; no additional destructive test is requested.
Work performed no production router operations. Private backup inclusion/integrity
remain confirmed; actual backup restore remains NOT_TESTED. This is migration
installation evidence, not v1.0 stable release acceptance.
