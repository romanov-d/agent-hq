# Agent HQ — 74 задачи (рабочий бэклог)

Основание: конкурентный анализ от 25 декабря 2026 года. Релизная база v0.6.0, SHA `1e36ca5737d5117e0a5f255910e6aa41f643cf5e`.
Цель: бесплатная MIT/local-first/self-hosted платформа. Модель и инфраструктура могут оплачиваться независимо. Никаких фиктивных интеграций, статистики и разрешений.

Статусы: PLANNED → OPEN → WORKING → READY_FOR_REVIEW → VERIFIED / BLOCKED. VERIFIED ставит интегратор после проверки общей сборки. P0 сейчас; P1–P3 не реализуются до завершения P0 и отдельного решения.

Распределение первого этапа:
- A: 01, 02, 03, 20 — onboarding, проекты/поиск, backup.
- B: 04, 05, 09, 10 — attention inbox, progress, task board, sessions.
- C: 06, 07, 08 — live status, run/cancel/handoff, events.
- D: 11, 12, 13, 14, 15 — readiness and proof, import/export, diff.
- E: 16, 17, 18 — skills registry, curated skills, MCP.
- F: 19 — policy engine, argv/path/tool approvals.
- DESIGN: отдельный конкурентный UX-аудит, без изменения исходников до согласования макета.

Критерии: реальная функциональность, нулевые mock-claims, изолированные worktree, проверяемые тесты, сохранение существующих сценариев. Rust рассмотреть для будущего runtime/измеренного bottleneck; текущий Python/SQLite core не переписывать без архитектурного обоснования и независимых тестов совместимости.

Размер: S = небольшой инкремент, M = отдельный средний модуль, L = существенный подсистемный проект, XL = архитектурный этап. Размер не равен сроку. Приоритет P0: полезно прямо сейчас; P1: полноценная локальная оболочка и автоматизация; P2: remote/team и серьезная безопасность; P3: расширение экосистемы. Пункты с «расширить» имеют основу в v0.6, но требуют работы/проверок.

### P0. Удобство, безопасность по умолчанию, сразу работающие результаты (20 задач)

| ID | Функция | Размер | Как проверяем, что работает | Владелец | Статус |
|---|---|---|---|---|---|
| 01 | Quickstart и диагностика окружения без учетной записи | S | clean install, offline demo, отсутствующий Git/provider объясняется; ничего молча не скачивается | A | VERIFIED |
| 02 | Project picker / import локального Git с явным выбором корня | S | 2 репо, контекст не перепутан; нет сканирования личной папки | A | VERIFIED |
| 03 | Проекты, избранное, поиск, фильтры, recent, горячие клавиши | S | keyboard navigation, сохранение состояния, deep links, mobile widths | A | VERIFIED |
| 04 | Attention inbox: зависшие, просроченные, awaiting approval, proof failed | S | реальные expired leases и waiting states; никакого ложного green | B | VERIFIED |
| 05 | Прогресс по verified, а не по сообщениям агента | S | смена commit инвалидирует proof; retries не удваивают completed | B | VERIFIED |
| 06 | Автоматическое обновление статуса, health ping, timestamp последнего события | M | worker kill и disconnect показываются отдельно от действующей аренды | C | VERIFIED |
| 07 | Детальный run/cancel/handoff inspector | M | отменяется только owned attempt PID/handle; чужие процессы не трогаем | C | VERIFIED |
| 08 | Timeline фактических событий и журнал (без raw secret/prompt logging) | M | реальный start→checkpoint→failure→retry, экспорт с redaction | C | VERIFIED |
| 09 | Project task board с due/priority/tags/assign/review, drag-drop (расширить) | S/M | изменения реально в SQLite, optimistic concurrency, два агента не захватывают одну задачу | B | VERIFIED |
| 10 | Сессии: поиск, группировка workstream, archive/import/export | M | состояние после рестарта, идентификаторы provider не смешаны | B | VERIFIED |
| 11 | Repository Readiness: nine-category проверка build/test/docs/env/security | M | missing command=unknown; доказательство по SHA и список конкретных исправлений, не придуманный score | D | VERIFIED |
| 12 | Универсальный Evidence Gate и Review Packet | M | manifest exact SHA, proof result, inputs, tool versions/hash, у red/incomplete не получается green | D | VERIFIED |
| 13 | Импорт реальных отчетов Security/Visual/Crash в конкретную миссию | M | schema/digest, неправильный SHA отвергнут, fixture не выдается за live | D | VERIFIED |
| 14 | Экспорт proof bundle в JSON/Markdown/HTML для CI, PR и ревью | M | повторная проверка на чистом checkout, redacted artifacts | D | VERIFIED |
| 15 | Локальный diff viewer: файлы, additions/deletions, hunks и blob SHA | M | проверяем точный base/head, stale comments не переносятся молча | D | VERIFIED |
| 16 | Skills Registry: inspect, enable/disable, pin version, permissions, uninstall | M | no install scripts, явный список прав/версий и лицензии | E | VERIFIED |
| 17 | Пакет полезных preinstalled skills (design, frontend, backend, QA, security, architecture, docs, performance) | M | workflows с acceptance, примеры реальных запусков; skills не обещают магию | E | VERIFIED |
| 18 | MCP registry: ручное подключение, local/HTTP, scope/readiness, tool catalog | M | handshake и разрешения не путаются с реальным tool execution; untrusted MCP off по умолчанию | E | VERIFIED |
| 19 | Policy dry-run: allow/ask/deny по argv/cwd/path/tool/action, deny wins | M | symlink/путь вовне/обход/подмена плана fail closed; это policy, не OS sandbox | F | VERIFIED |
| 20 | Local backup/export/reset sandbox и понятное пустое состояние | S | backup restore/DB migration без утери задач и без секретов | A | VERIFIED |

### P1. Полноценное агентное рабочее пространство (23 задачи)

| ID | Функция | Размер | Acceptance | Владелец | Статус |
|---|---|---|---|---|---|
| 21 | Provider adapter SDK: start, resume, cancel, events, capabilities | L | protocol contract tests; provider-native session ID отделен от HQ task | — | PLANNED |
| 22 | Codex real CLI adapter, capability detection, doctor | M | существующую native интеграцию расширить реальными error/auth/limit states | — | PLANNED |
| 23 | Дополнительные официальные runtimes: OpenCode, Claude Code, Copilot, затем ACP | L | каждый подтверждается самостоятельно; только действующая собственная авторизация, никаких обходов доступа | — | PLANNED |
| 24 | Model/role/profile per task: reasoning/модель/options по поддерживаемым capabilities | M | unsupported capability disabled, не выдаем один флаг за поддержку всех | — | PLANNED |
| 25 | Project-scoped контекст, AGENTS.md + specs + allowed files, context budget | M | ревью списка файлов, исключить секреты; повторный запуск с тем же packet | — | PLANNED |
| 26 | Mission planner + DAG + milestones | L | dependencies, no duplicate execution, graph cycle reject, explicit checkpoint | — | PLANNED |
| 27 | Supervisor: цель→подзадачи→workers→review→repair→proof | L | task limit, retry budget, escalation, остановка, проверка следующего этапа | — | PLANNED |
| 28 | Cross-repo missions | L | зависимость двух репо по разным SHA; ни одна ветка не мержится самовольно | — | PLANNED |
| 29 | Handoff и сообщения между агентами | M | два worker передают структурированную задачу/артефакт, no prompt injection execution | — | PLANNED |
| 30 | Контекстная память: decisions/wiki/artifact relation graph | M/L | записанные связи vs inferred, search only explicit project files; неизвестные пропуски маркированы | — | PLANNED |
| 31 | Workspace recipes: reviewed setup/build/run/test/archive | M | два сервера на разных портах/DB, корректный cleanup, нет скрытого .env копирования | — | PLANNED |
| 32 | Локальные терминал/лог и браузерный preview | L | ограниченные разрешения, редактируемое окно только в доверенном local scope | — | PLANNED |
| 33 | Test Plan generator по стеку (Python/Node etc) | M | не генерирует фиктивные pass; пользователь утверждает запускаемые команды | — | PLANNED |
| 34 | Browser QA / Visual Proof user project (расширить) | M | реальные тесты адаптивности, a11y, screenshots before/after; никакой симуляции физического телефона как actual | — | PLANNED |
| 35 | API contract / integration tests, synthetic data | M | fixture HTTP integration и реальный ответ; no prod writes | — | PLANNED |
| 36 | Security Gate user project (расширить) | M | инструмент отчета реально установлен/проверен; cache missing = not verified | — | PLANNED |
| 37 | Crash Lab cross-repo compatibility CI (расширить) | M | воспроизводимая регрессия в смешанной версии; новый отчет на точный SHA | — | PLANNED |
| 38 | Review queue: AI reviewer отдельно, human gate, repair cycle | M/L | reviewer не сам себе выдает approval; проверка и merge отдельно | — | PLANNED |
| 39 | GitHub/GitLab/Linear issue import, PR drafts/checks, CI event hooks | L | конкретная issue/PR via authorized token; writes отдельным approval; не пушить без разрешения | — | PLANNED |
| 40 | Workflows-as-code: local YAML/JSON, dry-run и schedule/cron | L | recurrence, idempotency, disabled by default, missed run log, max attempts | — | PLANNED |
| 41 | Repo docs/AutoWiki + docs drift detection | M | ссылка на реальные symbols/code; regression при изменении API, не публикуем автоматически | — | PLANNED |
| 42 | Agent Readiness fix queue и доказанный before/after | M | score не обещает эффективность; новая версия проверена тем же набором правил | — | PLANNED |
| 43 | Cost / usage / effectiveness ledger | M | duration, retry rate, accepted changes, provider reported tokens; unknown cost не "$0"; no invented savings | — | PLANNED |

### P2. Собственный сервер, мобильность, реальное ограничение прав (17 задач)

| ID | Функция | Размер | Acceptance | Владелец | Статус |
|---|---|---|---|---|---|
| 44 | Durable local jobs, crash/restart-safe queue | L | kill/restart во время выполнения → реальный recovery, без duplicate side effect | — | PLANNED |
| 45 | Удаленный worker на собственном Linux/Mac/VPS | XL | jobs pull-based, heartbeat, signed scoped job, revoke worker, no duplicate claim | — | PLANNED |
| 46 | Remote terminal только в строго авторизованной сессии | L | scoped, expired credential denied; никакого публичного raw shell | — | PLANNED |
| 47 | Workspace snapshots, reproducible environment, Git/container image pins | L | повторный запуск на другом host генерирует сопоставимые проверяемые артефакты | — | PLANNED |
| 48 | Docker/rootless container adapter + egress policy | XL | реальная filesystem/process/network isolation, тест запрещенного доступа; fail closed | — | PLANNED |
| 49 | VM-backed runner опционально | XL | уничтожение snapshot после job, отдельное хранилище proof, лимиты ресурсов | — | PLANNED |
| 50 | Runtime policy enforcement + signed approval manifest | L | approved exact plan, изменение path/argv/commit требует нового approval | — | PLANNED |
| 51 | Secrets store интеграция с OS/Vault; masking и scopes | L | секреты не в UI/trace/export, revoked credential недействителен | — | PLANNED |
| 52 | Сетевые allowlists и отдельные MCP permissions per project | L | неразрешенный DNS/network blocked на уровне runtime, нет обхода командой | — | PLANNED |
| 53 | Self-host Docker Compose/server installation, upgrades/backups | L | clean install, migration, restore; документированная сеть и auth | — | PLANNED |
| 54 | Authenticated local/remote dashboard, TLS, sessions/CSRF | XL | текущий loopback UI по-прежнему закрыт от remote по умолчанию; auth/abuse tests | — | PLANNED |
| 55 | PWA mobile pairing с read-only live status | L | QR/keys, revoke, replay block, нет raw browser cookies | — | PLANNED |
| 56 | Mobile approvals/requeue/cancel с scoped signed actions | L | stale action/other user/expired approval denied; оффлайн не повторит действие | — | PLANNED |
| 57 | Notifications / webhook integrations с opt-in | M/L | одно событие=одно уведомление; не отправляем private traces и не контактируем самовольно | — | PLANNED |
| 58 | Multi-user workspace + RBAC (viewer/reviewer/operator/admin) | XL | tenant boundaries, least privilege, user roles, access tests incl negative cases | — | PLANNED |
| 59 | Append-only audit/event log, retention/exports, offsite backups | L | захват mutation actor, tamper detection model, selective data retention/restore | — | PLANNED |
| 60 | Budget policy, run concurrency, time/CPU/memory caps | L | cap enforcement на HQ workers; provider subscription costs reported only from provider data | — | PLANNED |

### P3. Большие функции и экосистема (14 задач)

| ID | Функция | Размер | Acceptance | Владелец | Статус |
|---|---|---|---|---|---|
| 61 | Extension SDK с manifests, typed tools, capability permissions | XL | third-party extension запускается только в заявленном API/sandbox; version compatibility | — | PLANNED |
| 62 | Community Skills/Workflows registry, reviewed package manifests | L | source/license/signature/versions/permissions, revoke и vulnerability update | — | PLANNED |
| 63 | Read-only HQ proof plugin для существующих инструментов (MCP/ACP, OpenHands, CLI) | M/L | другой клиент реально запрашивает proof и его source SHA; без автоматических host writes | — | PLANNED |
| 64 | Visual artifact workbench: docs/Markdown/Mermaid/Excalidraw images | L | inspect diff and approved writes, files remain in repo scope; no arbitrary script execution | — | PLANNED |
| 65 | Project knowledge map / architecture diagram linked to sources | L | recorded vs inferred relation, linked commit, staleness and missing coverage explicit | — | PLANNED |
| 66 | Comparative Evals: один task corpus, two harness configurations, same model, hidden oracle | L/XL | reproducible no-model baseline and optional model runs, fixed budgets, holdout leak blocked, report failures | — | PLANNED |
| 67 | Optimization Lab: baseline → changed prompt/skill → independent holdout validation | L | compare same inputs/version/cost/quality; no bogus speed claims; user approves real model usage | — | PLANNED |
| 68 | Model/agent routing by explicit policy, no model gateway lock-in | L | user-defined capability and cost rules; fallback transparent; no automatic higher-price model without approval | — | PLANNED |
| 69 | Large multi-project dependency graph + release train orchestration | XL | multiple repos, rollback plans, release proofs, no deployment by assumption | — | PLANNED |
| 70 | Local integrations with Git, issue trackers and CI via interoperable formats | L | fixture integration from public spec and actual read-only/live authorization where requested | — | PLANNED |
| 71 | Signed reproducible quality evidence / attestations | L | signature verification and source/proof digest invalidation; not compliance certificate | — | PLANNED |
| 72 | Org OIDC/SSO with mature IdP, team policy hierarchy | XL | authentic org boundaries, no homegrown identity cryptography | — | PLANNED |
| 73 | Community benchmark suite and interactive offline demo garden | L | reproducible case reports, no fake stars/testimonials, outside contributors can run without model keys | — | PLANNED |
| 74 | Extension marketplace + visual workflow builder | XL | graph validates schema, policy reviewed, no uncontrolled third-party execution; native templates before arbitrary plugins | — | PLANNED |

## Дизайн и UX — отдельные проверяемые задачи, привязанные к 74 основным

Источник: [Дизайн-аудит 7 конкурентов](DESIGN-AUDIT.md). Это отдельный UX-поток, не меняет нумерацию и количество 74 основных задач. UX-01–UX-12 принимаются вместе с P0; UX-13–UX-18 относятся к будущим этапам. Приоритет — целостная пользовательская цепочка «проект → attention → запуск → diff → proof», а не новые карточки ради их количества. Визуальный контракт: графит/светлая тема, кобальт только для активного выбора и главного действия, Phosphor Bold, тональные группы, минимум обводок, текст статуса + символ, monospace только у технических артефактов. Новые функции отображают фактические данные; синтетические данные явно маркируются.

| UX ID | Экран / задача | Основные ID | Владелец | Проверяемая приемка | Статус |
|---|---|---|---|---|---|
| UX-01 | Первый запуск: выбрать Git-проект, не сканировать диск | 01–02 | A | чистая БД, понятное пустое состояние, явный выбор папки, Git отсутствует — ясная причина | VERIFIED |
| UX-02 | Контекст проекта и ветки, переключение, быстрый поиск, прямые ссылки | 02–03 | A | проект/ветка видны на рабочих экранах, два репо не смешиваются; recent, keyboard, refresh и deep link сохраняют контекст; длинный путь раскрывается безопасно | VERIFIED |
| UX-03 | Attention Inbox как главный экран | 04–06, 09–10 | B | приоритет unmet approvals/failed proof/expired, строка задача+причина+время+одно действие, пустое/недоступное состояние не выглядит успехом | VERIFIED |
| UX-04 | Прогресс и статус: выполнено агентом не равно проверено | 05–06 | B+C | название+различимый значок, прогресс только по действительному proof, lease/heartbeat отличимы от результата, retries не удваивают completed | VERIFIED |
| UX-05 | Compact mission/task board и список сессий | 09–10 | B | визуально компактные строки, фильтр только списка, поиск/архив/восстановление, действие на конкретной записи, без горизонтального overflow | VERIFIED |
| UX-06 | Run inspector и честный журнал событий | 06–08 | C | одна лента real events, свернутые подробности, timestamps; cancel/stop scoped and explicit, удержание выбранного run после refresh; failure/stale not green | VERIFIED |
| UX-07 | Review inspector, файлы и diff текущего SHA | 12–15 | D | exact base/head видны; действия открытия diff и proof не теряют проект; stale proof сохранен как исторический, red/unknown/incomplete различимы | VERIFIED |
| UX-08 | Readiness / Evidence: итог словами, затем действие | 11–14 | D | каждая проверка с source/time/version, real artifact vs example, два missing checks отображены unknown, экспорт настоящего отчета | VERIFIED |
| UX-09 | Skills и MCP project scope | 16–18 | E | provenance, version, permissions, enabled, advertised tools, verified connection и actual execution отдельны; одна понятная кнопка безопасного следующего шага | VERIFIED |
| UX-10 | Policy explain: блокировки и согласование | 19 | F | scope, точное действие и причина allow/ask/deny, не предлагает обход, approval пересчитывается при изменении plan; UI не обещает OS sandbox | VERIFIED |
| UX-11 | Backup / export / restore и пустое состояние | 20 | A | показан источник, destination и состав; опасные операции отдельно и явно; восстановление не скрывает сбой | VERIFIED |
| UX-12 | Интегрированная визуальная приемка всех P0 экранов | 01–20 | Координатор + A–F | Chromium + WebKit, 320/390/768/1440, light/dark, keyboard/focus, длинные пути/SHA, meaningful labels, selected context сохраняется, нет пустой кнопки; скрины сделаны на synthetic local fixture | VERIFIED |
| UX-13 | Provider picker с доступными capabilities, профили и onboarding | 21–25 | TBD | unsupported выключено и объяснено, display конкретной проверенной интеграции | PLANNED |
| UX-14 | Workstream/dag coordinator, подтверждения и handoff | 26–31, 38 | TBD | список дочерних задач, граф зависимости, блокеры и один clear next step | PLANNED |
| UX-15 | Workspace preview и review/automation panel | 32–40 | TBD | терминал/preview открываются по действию, PR/review и workflow run история связаны с proof | PLANNED |
| UX-16 | Отчеты эффективности, docs и история readiness | 41–43, 66–67 | TBD | метрики только recorded data/unknown, сравнение на одинаковых задачах, no fake savings | PLANNED |
| UX-17 | Remote/PWA: список → run → proof, pairing и права | 44–60 | TBD | revocable auth, мобильный back сохраняет позицию; scoped approvals, никаких публичных raw shell | PLANNED |
| UX-18 | Экосистема расширений, skills store, visual workspace | 61–74 | TBD | version/license/capability permission manifest, явная установка, inspect/revoke, no arbitrary execution | PLANNED |

Порядок обязательной общей визуальной приемки: import A и B → переключение/переход по ссылке → реальная задача и попытка → блокировка или failed evidence → repair на новом SHA → proof → scoped tools → policy/backup. Никаких скриншотов конкурентов в продукте; источники остаются в DESIGN-AUDIT.md.

### Интеграционные найденные дефекты

- P1/P0-09: cross-project move подзадачи/журнала и циклы. Исправление A интегрировано, 3 независимых теста.
- P1/P0-02/03/16/18: повторное использование проекта после удаления, stale picker/registry. Исправлено: неизменяемая identity, scoped registry и точная проверка исходного/целевого проекта; регрессии прошли.
- P1/P0-05/12/13: наблюдавшийся finding не должен исчезнуть при неполном покрытии; historical proof не должен выглядеть как current. Исправлено: known findings остаются красными, historical proof явно отделен.

Общая сборка содержит 20/20 реализаций. Пин проверки: e04965fd281b9163e940db7a27aefa8330aa45ba (runtime идентичен f3b58a5; обновлен только тест защищенного API). 242/242 Python, 5/5 Node, обе офлайн-демонстрации, сквозной UX 16/16 + stale-transfer 2/2 и независимые 54 passed / 1 opt-in skip. Граница P0: импорт доказательств не означает их заверенный запуск, MCP listing не вызов инструмента, policy dry-run не OS sandbox или автоматическое разрешение, backup/reset только явно маркированный synthetic store; внешний модельный провайдер не заявлен проверенным. P0 завершен в указанном scope; новые функции P1 отдельно.
