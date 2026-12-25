# Agent HQ — стратегия бесплатной платформы для coding agents

25 декабря 2026 · конкурентное исследование и план развития
Версия сравнения: Agent HQ [v0.6.0](https://github.com/romanov-d/agent-hq/releases/tag/v0.6.0)

## 1. Цель и принцип

Создать открытый local-first / self-hosted control plane для coding agents, доступный индивидуальному разработчику и команде. Не продавать функции, которые можно реализовать и бесплатно запускать на собственной машине. Не создавать еще одну модель, IDE или чат ради чата.

**Открытое ПО не означает бесплатные чужие модели и серверы.** Пользователь использует свою разрешенную подписку/CLI/API или совместимую локальную модель, свой компьютер/VPS. Программные функции Agent HQ, включая командный режим в перспективе, могут оставаться бесплатными. Управляемый хостинг конкурентов, inference, диски, сетевой трафик и поддержка имеют реальные расходы.

Исследование основано на актуальных публичных документациях и лицензиях, не на доступе к закрытым корпоративным кабинетам. Не утверждаем полную эквивалентность платным функциям, SLA и сертификациям. Поддержка агента считается подтвержденной только после реального end-to-end испытания с разрешенной учетной записью/инфраструктурой.

## 2. Конкурентный ландшафт

| Продукт | Модель | Прямое совпадение с HQ | Главный урок |
|---|---|---|---|
| amux | $0 self-host; Cloud $39/69/129 в месяц, модель отдельно. MIT + Commons Clause | Очень высокое | Готовый флот агентов и удаленное управление уже есть. |
| Conductor | Бесплатное локальное приложение; cloud/совместная работа отдельные, публичную фиксированную цену не подтвердили | Высокое | Удобство запуска, review, отдельные worktree, облачные окружения. |
| Nimbalyst | MIT, локальное приложение бесплатно; модели отдельно; цена отдельного командного sync не подтверждена | Очень высокое | Полноценная среда, связанная с файлами, задачами, визуалом и расширениями. |
| Factory | Free BYO inference; Pro $20, Plus $100, Max $200; Teams $60 + $40/seat в месяц; Enterprise договор | Высокое на SDLC | Готовность репо, роли, автоматизация, политика, доказанные проверки. |
| OpenHands | Canvas MIT free self-host; Teams $500/мес на 10 (далее $50 за пользователя), Enterprise договор | Очень высокое | Хостинг агентов, открытый SDK, ACP, контейнеры, управление организацией. |
| GitHub Agent HQ/Copilot | Тарифы Copilot, отдельно AI credits/Actions и ограничения планов | Высокое | Задачи→агенты→PR→CI, стандартные процессы интеграции. Конфликт названия. |
| Orchestra.ai / Understudy Labs | Корпоративный контроль качества, стоимости, оптимизация; публичной фиксированной цены нет; часть локальных инструментариев MIT | Среднее, смежный слой | Evals, измерение качества и стоимости, независимый критерий результата. |

### amux · amux.io

Это тот продукт, который в голосовой расшифровке стал Emix. Сайт: https://amux.io/ ; [цены](https://amux.io/pricing/); [репозиторий](https://github.com/mixpeek/amux); [лицензия](https://github.com/mixpeek/amux/blob/main/LICENSE).

Публично описанные функции:

- Rust-бинарник + tmux + SQLite, локальный сервер, UI в браузере или на мобильном, Mac/Linux, CLI и REST.
- Управление параллельными Claude Code/Codex/Gemini CLI и другими поддерживаемыми исполнителями, терминальный поток и ответы агенту.
- Общий канбан, атомарное назначение карточек, задачи с приоритетом и владельцем, сообщения между агентами, совместная память и передача на review.
- Возобновление после препятствий/лимитов, уведомления о зависании, расписания и работа ночью при доступном хосте.
- Общая запись запросов, авторов карточек, связь запросов с коммитами, API и интеграции с внешними агентами.
- Облачный выделенный сервер, команды, мобильные клиенты, экспорт и перенос данных.
- Бизнес-инструменты: CRM, почта, outbound, расписание, публикация/браузер при разрешении пользователя. Для разработчиков это вторично.

Лицензия MIT + Commons Clause — source-available, не обычная permissive MIT. Не переносим их код в Agent HQ без проверки условий; самостоятельно реализуем общеизвестные функциональные паттерны. Берем прежде всего постоянный флот workers, shared board, handoff, health monitoring, resumable execution, мобильное управление.

### Conductor · conductor.build

[Провайдеры](https://www.conductor.build/docs/reference/harnesses), [workspace](https://www.conductor.build/docs/first-workspace), [скрипты](https://www.conductor.build/docs/reference/scripts), [Spotlight](https://www.conductor.build/docs/reference/scripts/spotlight-testing), [review](https://www.conductor.build/docs/guides/review-and-merge), [MCP](https://www.conductor.build/docs/reference/mcp), [Cloud FAQ](https://www.conductor.build/docs/cloud/faq), [API](https://www.conductor.build/docs/api), [privacy](https://www.conductor.build/docs/reference/privacy).

- Шесть agent harness: Claude Code, Codex, Cursor, OpenCode, Muse Code, Antigravity; отдельная авторизация, настройки модели/режима/skills, фактическое биллинг у провайдера.
- Проекты из Git, ветки, PR, задачи, отдельные worktree, параллельные чаты, терминалы, прикрепление контекста.
- Скрипты настройки, запуска/очистки, раздельные порты, имена workspace, настройка среды и ресурсов (это не равно sandbox).
- Diff, построчные комментарии, просмотр состояния CI, approval/review/PR, архивирование.
- Новый [Conductor supervisor](https://www.conductor.build/changelog/0.107.0-introducing-conductors): управляющий агент с дочерними workspace и human decision escalation.
- MCP stdio/HTTP, scopes, интеграции, API, cron/webhook routines.
- Облачные виртуальные машины, snapshot среды, multiplayer, remote control/voice с телефона. [Мобильный remote control](https://www.conductor.build/changelog/0.106.0-remote-control).
- Local free; cloud зависит от подписки и инфраструктуры. По документации собственные cloud-workers пользователя вместо managed Conductor пока не предусмотрены. Локальный worktree не является настоящей песочницей.

Берем workspace recipes, удобство UI, MR/PR review, provider adapters, remote control. Наше потенциальное преимущество — собственная инфраструктура пользователя с независимым проверяемым результатом.

### Nimbalyst · nimbalyst.com

[Возможности](https://nimbalyst.com/features/), [продукт](https://nimbalyst.com/product/), [docs](https://nimbalyst.com/docs/), [open source](https://www.nimbalyst.com/open-source/), [MIT LICENSE](https://github.com/Nimbalyst/nimbalyst/blob/main/LICENSE), [границы лицензии](https://github.com/Nimbalyst/nimbalyst/blob/main/LICENSING.md), [отдельный MIT skills repo](https://github.com/Nimbalyst/skills).

- Мульти-проектный workspace, объединение папок/репозиториев и файлов, session list, transcript, file changes рядом; drag-and-drop workstreams.
- Список, доска задач, проекты и кастомные поля, теги, связи задача–сессия–файл–коммит, wiki и история решений.
- OpenCode/Copilot/Grok/Cursor/Gemini имеют разные стадии поддержки; Codex/Claude основные. Provider capability detection, адаптеры, session IDs, create/resume/fork/abort.
- Глобальный поиск, хоткеи, запоминание вкладок/положения, статусы ожидания/работы, уведомления, приостановка и локальные wakeups.
- Worktrees, git log, PR review, красно-зеленый diff и принятие изменений. Agent Teams и Super Loops.
- Встроенные редакторы Markdown, Mermaid/Excalidraw, mockup, canvas, Monaco, ERD, CSV/TSV, PDF, browser и дополнительные расширения (SQL, Jupyter, slides, схемы).
- Project Graph / Evidence Trails, Atlas, Pulse, связи контекста с изменениями. Не выдаем просто граф происхождения за уникальную инновацию HQ.
- Планирование/спеки рядом с кодом, skills/commands/MCP, marketplace и extension API с манифестами/typed tool schemas.
- Автоматизации, история запусков, расписания, головной сервер/отдельный host (SSH в alpha), QR pairing, мобильные уведомления и просмотр результатов.
- MIT локальная реализация и отдельные skills; collaborative sync может быть отдельным проектом и лицензией. Соблюдаем copyright/NOTICE для заимствованного MIT кода и проверяем лицензии зависимостей.

Доп. источники: [provider architecture](https://github.com/Nimbalyst/nimbalyst/blob/main/design/agents/agent-provider-architecture.md), [sessions](https://nimbalyst.com/docs/session-management/agent-window-and-session-management/), [project graph](https://nimbalyst.com/docs/file-management/project-graph/), [automation](https://nimbalyst.com/docs/session-management/automations/), [extensions SDK](https://nimbalyst.com/docs/extensions/building-extensions/), [mobile](https://nimbalyst.com/docs/mobile/mobile-app/), [benchmark protocol](https://nimbalyst.com/harness/benchmark/).

Берем самые полезные для engineering workflow панели/навыки, не копируем десятки редакторов до востребованности. MIT разрешает reuse при соблюдении лицензионных условий; не весь продукт автоматически MIT.

### Factory · factory.com

[Цены](https://factory.com/pricing), [Workstreams](https://docs.factory.com/workstreams/overview), [Missions](https://docs.factory.com/missions/planning), [Readiness](https://docs.factory.com/agent-readiness/overview), [plugins](https://docs.factory.com/harness/plugins), [enterprise controls](https://docs.factory.com/enterprise/hierarchical-settings-and-org-control), [agent safety](https://docs.factory.com/enterprise/llm-safety-and-agent-controls).

- Droid CLI, desktop/SDK, разные модели, рабочие окружения локально/CI/VM/Kubernetes, централизованные настройки.
- Workstreams: постоянные цели, общие папки, контекст, артефакты и задания, сохранение истории и передачи между агентами.
- Missions: утвержденный план, milestones, спецификация, выполнение, QA, доп. исправления.
- Readiness reports: готовность репозитория и evidence по build, tests, docs, quality, environment, observability, governance. История и улучшения, а не только красивый балл.
- Skills, Droids/subagents, scopes, slash commands, plugins, hooks, org-level allowlists и internal marketplace.
- Automated QA, docs drift/AutoWiki, PR review, issue triage, CI fixes, расписание и события.
- Agent Effectiveness, метрики, аналитика, расчет реальных затрат и результатов, ограничения использования, отчеты.
- Policy, autonomy, command governance, security sandbox, сеть/egress, secrets, audit, retention, shared RBAC/SSO/SCIM/регион и deployment.
- Managed Droids/compute, dedicated enterprise, private deployments и support. Free BYO не включает весь hosted compute.

[Automated QA](https://docs.factory.com/automations/automated-qa), [AutoWiki](https://docs.factory.com/automations/wiki/overview), [effectiveness](https://docs.factory.com/agent-effectiveness/overview), [permissions](https://docs.factory.com/autonomy-and-safety/permission-rules), [internal marketplace](https://docs.factory.com/enterprise/internal-plugin-marketplaces), [SDK](https://docs.factory.com/sdk/python).

Берем Repository Readiness, миссии/QA, реальный вердикт с доказательствами, правила, versioned skills. Позже — распределенные runners, sandbox OS и RBAC. Не обещаем security=compliance.

### OpenHands

[Продукт и поставка](https://docs.openhands.dev/overview/introduction), [цены](https://www.openhands.dev/pricing), [Canvas / MIT](https://github.com/OpenHands/OpenHands), [SDK / Agent Server](https://github.com/OpenHands/software-agent-sdk), [Automation](https://github.com/OpenHands/automation), [Enterprise / НЕ OSS](https://github.com/OpenHands/enterprise).

- Agent Canvas: разговоры и вложенные агенты, queue/reopen/stop, ветки, shared либо isolated worktrees, цель, теги, tool log, файлы и коммиты, context compaction, экспорт Markdown/HTML.
- Agents/LLM profiles раздельно, scopes и secrets per backend, MCP и skills, ACP для подключаемых runtimes, local/Docker/VM/backends.
- SDK/Agent Server: программные worker sessions, возможность использовать как отдельную инфраструктуру, разные способы интеграции, event streams.
- Automations: cron/event prompts, скрипты без модели, orchestration, run history, Git-versioned configs, validate before enabling.
- Projects / factories: координатор подзадач и workers, контекст проекта и shared memory, итоговые run/analytics. Не считать сам факт наличия supervisor уникальностью.
- Cloud: аккаунт, sandboxes, Git/Slack/webhooks, лимиты; модели/ресурсы оплачиваются по фактическим условиям.
- Enterprise: SSO/RBAC, budgets, orgs, интеграции, audit/export, security policy/network proxy, support.
- Enterprise код под Polyform Free Trial, не копируем закрытые реализации. OSS-модули проверяем по конкретному LICENSE. ACP стандарт отдельный: https://agentclientprotocol.com/protocol/v1/overview

[Profiles](https://docs.openhands.dev/openhands/usage/agent-canvas/agent-profiles), [conversation features](https://docs.openhands.dev/openhands/usage/agent-canvas/conversations), [automation deployment](https://docs.openhands.dev/openhands/usage/agent-canvas/ci-deployment), [audit](https://docs.openhands.dev/enterprise/audit-log), [ACP budgets](https://docs.openhands.dev/enterprise/acp-agents).

Берем ACP interoperability, опциональный sandbox backend и workflow runner. HQ может также стать отдельным proof-плагином для других экосистем; так аудитория появляется быстрее, чем от полной замены существующего UI.

### GitHub Agent HQ / Copilot

[Бренд и миссионный центр](https://blog.github.com/news-insights/company-news/welcome-home-agents/), [управление агентами](https://docs.github.com/en/copilot/concepts/agent-capabilities/choosing-and-delegating-agent-work/agent-management), [Copilot app](https://docs.github.com/en/copilot/concepts/copilot-surfaces/github-copilot-app), [планы](https://github.com/features/copilot/plans), [governance](https://docs.github.com/en/copilot/concepts/enterprise/governance-controls).

- GitHub/VS Code/CLI/mobile mission control, выбор coding agent/roles, задачи и parallel sessions, live logs, steering/stop, context history, handoff.
- Codex, Claude и другие preview/доступность по плану: не все сочетания гарантированы. Cloud/local/remote, собственные worktree, multi-repo Projects.
- Issues/PR: делегирование, изменения, code review, security/checks, conflict/CI remediation, signed commit provenance. Human/branch approvals, отдельное право merge.
- Skills, custom agents, AGENTS.md, hooks, MCP, permissions, model choices, app policies.
- Automations по событиям, расписанию и API, агентные workflow, bounded execution, approval.
- Sandbox, identity/access, policy, budget, token/AI credit metrics, enterprise governance, allowlist, audit. GitHub Actions/платные AI credits и account eligibility отдельно.
- [GitHub Agentic Workflows / MIT](https://github.com/github/gh-aw) — уже есть открытый проект. Рациональнее поддержать совместимость workflow или интегрировать, а не выдавать его копирование за новизну.

[PR watch/fix](https://docs.github.com/en/copilot/how-tos/copilot-on-github/use-copilot-agents/watch-and-fix-pull-requests), [customization](https://docs.github.com/en/copilot/reference/customization-cheat-sheet), [permissions](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/allowing-tools), [automations](https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/about-automations), [audit](https://docs.github.com/en/copilot/how-tos/administer-copilot/manage-for-enterprise/review-audit-logs).

Важно: название Agent HQ уже используется GitHub. Не утверждаем нарушение автоматически, но для discoverability нужен независимый бренд/отличительный qualifier, например Agent HQ — Local Agent Control & Proof. Не менять существующий URL без отдельного решения пользователя.

### Orchestra.ai / Understudy Labs

[Orchestra](https://orchestra.ai/), [AI engineering platform](https://orchestra.ai/platform/team), [локальные open-source agent tools](https://docs.understudylabs.com/open-source/agent-tools), [MIT репозиторий](https://github.com/understudylabs/orchestra-agent-tools).

- Управление AI performance, gateway/evals, оптимизация, стоимость, контроль качества, approval и enterprise.
- Локальные CLI/skills/MCP: capture задач/трасс из разрешенного источника, harness и hold-out validation, baseline → optimization → консервативное доказательство изменения результата; offline режим.
- Часть инструментария MIT, но не весь коммерческий gateway/control plane. Для hosted продукта цена индивидуальная.
- Прямой конкурент не терминальному UI, а слою качественной оценки. Отличный источник идей для HQ: benchmark, held-out tests, replayable evidence, сравнение моделей и конфигураций на одинаковой задаче/среде.
- Не спутать orchestra.ai (этот продукт), orch.so/next (другая система) и archestra.ai (еще один отдельный MCP gateway). Похожие названия не означают единое юрлицо или продукт.

## 3. Что уже есть у Agent HQ v0.6.0

- Локальный Python/SQLite CLI + dashboard, проекты/задачи/журнал, собственные skills.
- Миссии и зависимости, атомарные claims, fenced leases, изолированные worktree, попытки, checkpoints/retry, exact-commit check runner.
- Crash Lab (producer/consumer base/head/compatible, детерминированные случаи, исторический Jinja × MarkupSafe кейс).
- Security Gate с реальными Gitleaks/Semgrep CE/OSV на pinned snapshots с честным incomplete; Visual Proof с настоящими Chromium/WebKit, измерениями и опциональным axe.
- MCP smoke для двух браузерных MCP: действительно протестировано на локальном синтетическом fixture; настройка ручная.
- 13 страниц дашборда, настоящие локальные task mutations. UI показывает bundled proof examples, НЕ автоматически подключенные внешние scanners/MCP и НЕ живые пользовательские проверки.
- Native Codex CLI worker adapter; другие harness сейчас не подтверждены. Не обещаем multi-provider по факту наличия MCP.
- 178 Python тестов, 5 Node в локальной среде, 208 реальных browser checks dashboard; CI Linux 3.8/3.12 и macOS 3.12 успешен на релизе. Все счета synthetic evidence помечены.

## 4. Исчерпывающий практический бэклог по публично описанным направлениям

Размер: S = небольшой инкремент, M = отдельный средний модуль, L = существенный подсистемный проект, XL = архитектурный этап. Размер не равен сроку. Приоритет P0: полезно прямо сейчас; P1: полноценная локальная оболочка и автоматизация; P2: remote/team и серьезная безопасность; P3: расширение экосистемы. Пункты с «расширить» имеют основу в v0.6, но требуют работы/проверок.

### P0. Удобство, безопасность по умолчанию, сразу работающие результаты (20 задач)

| ID | Функция | Размер | Как проверяем, что работает |
|---|---|---|---|
| 01 | Quickstart и диагностика окружения без учетной записи | S | clean install, offline demo, отсутствующий Git/provider объясняется; ничего молча не скачивается |
| 02 | Project picker / import локального Git с явным выбором корня | S | 2 репо, контекст не перепутан; нет сканирования личной папки |
| 03 | Проекты, избранное, поиск, фильтры, recent, горячие клавиши | S | keyboard navigation, сохранение состояния, deep links, mobile widths |
| 04 | Attention inbox: зависшие, просроченные, awaiting approval, proof failed | S | реальные expired leases и waiting states; никакого ложного green |
| 05 | Прогресс по verified, а не по сообщениям агента | S | смена commit инвалидирует proof; retries не удваивают completed |
| 06 | Автоматическое обновление статуса, health ping, timestamp последнего события | M | worker kill и disconnect показываются отдельно от действующей аренды |
| 07 | Детальный run/cancel/handoff inspector | M | отменяется только owned attempt PID/handle; чужие процессы не трогаем |
| 08 | Timeline фактических событий и журнал (без raw secret/prompt logging) | M | реальный start→checkpoint→failure→retry, экспорт с redaction |
| 09 | Project task board с due/priority/tags/assign/review, drag-drop (расширить) | S/M | изменения реально в SQLite, optimistic concurrency, два агента не захватывают одну задачу |
| 10 | Сессии: поиск, группировка workstream, archive/import/export | M | состояние после рестарта, идентификаторы provider не смешаны |
| 11 | Repository Readiness: nine-category проверка build/test/docs/env/security | M | missing command=unknown; доказательство по SHA и список конкретных исправлений, не придуманный score |
| 12 | Универсальный Evidence Gate и Review Packet | M | manifest exact SHA, proof result, inputs, tool versions/hash, у red/incomplete не получается green |
| 13 | Импорт реальных отчетов Security/Visual/Crash в конкретную миссию | M | schema/digest, неправильный SHA отвергнут, fixture не выдается за live |
| 14 | Экспорт proof bundle в JSON/Markdown/HTML для CI, PR и ревью | M | повторная проверка на чистом checkout, redacted artifacts |
| 15 | Локальный diff viewer: файлы, additions/deletions, hunks и blob SHA | M | проверяем точный base/head, stale comments не переносятся молча |
| 16 | Skills Registry: inspect, enable/disable, pin version, permissions, uninstall | M | no install scripts, явный список прав/версий и лицензии |
| 17 | Пакет полезных preinstalled skills (design, frontend, backend, QA, security, architecture, docs, performance) | M | workflows с acceptance, примеры реальных запусков; skills не обещают магию |
| 18 | MCP registry: ручное подключение, local/HTTP, scope/readiness, tool catalog | M | handshake и разрешения не путаются с реальным tool execution; untrusted MCP off по умолчанию |
| 19 | Policy dry-run: allow/ask/deny по argv/cwd/path/tool/action, deny wins | M | symlink/путь вовне/обход/подмена плана fail closed; это policy, не OS sandbox |
| 20 | Local backup/export/reset sandbox и понятное пустое состояние | S | backup restore/DB migration без утери задач и без секретов |

### P1. Полноценное агентное рабочее пространство (23 задачи)

| ID | Функция | Размер | Acceptance |
|---|---|---|---|
| 21 | Provider adapter SDK: start, resume, cancel, events, capabilities | L | protocol contract tests; provider-native session ID отделен от HQ task |
| 22 | Codex real CLI adapter, capability detection, doctor | M | существующую native интеграцию расширить реальными error/auth/limit states |
| 23 | Дополнительные официальные runtimes: OpenCode, Claude Code, Copilot, затем ACP | L | каждый подтверждается самостоятельно; только действующая собственная авторизация, никаких обходов доступа |
| 24 | Model/role/profile per task: reasoning/модель/options по поддерживаемым capabilities | M | unsupported capability disabled, не выдаем один флаг за поддержку всех |
| 25 | Project-scoped контекст, AGENTS.md + specs + allowed files, context budget | M | ревью списка файлов, исключить секреты; повторный запуск с тем же packet |
| 26 | Mission planner + DAG + milestones | L | dependencies, no duplicate execution, graph cycle reject, explicit checkpoint |
| 27 | Supervisor: цель→подзадачи→workers→review→repair→proof | L | task limit, retry budget, escalation, остановка, проверка следующего этапа |
| 28 | Cross-repo missions | L | зависимость двух репо по разным SHA; ни одна ветка не мержится самовольно |
| 29 | Handoff и сообщения между агентами | M | два worker передают структурированную задачу/артефакт, no prompt injection execution |
| 30 | Контекстная память: decisions/wiki/artifact relation graph | M/L | записанные связи vs inferred, search only explicit project files; неизвестные пропуски маркированы |
| 31 | Workspace recipes: reviewed setup/build/run/test/archive | M | два сервера на разных портах/DB, корректный cleanup, нет скрытого .env копирования |
| 32 | Локальные терминал/лог и браузерный preview | L | ограниченные разрешения, редактируемое окно только в доверенном local scope |
| 33 | Test Plan generator по стеку (Python/Node etc) | M | не генерирует фиктивные pass; пользователь утверждает запускаемые команды |
| 34 | Browser QA / Visual Proof user project (расширить) | M | реальные тесты адаптивности, a11y, screenshots before/after; никакой симуляции физического телефона как actual |
| 35 | API contract / integration tests, synthetic data | M | fixture HTTP integration и реальный ответ; no prod writes |
| 36 | Security Gate user project (расширить) | M | инструмент отчета реально установлен/проверен; cache missing = not verified |
| 37 | Crash Lab cross-repo compatibility CI (расширить) | M | воспроизводимая регрессия в смешанной версии; новый отчет на точный SHA |
| 38 | Review queue: AI reviewer отдельно, human gate, repair cycle | M/L | reviewer не сам себе выдает approval; проверка и merge отдельно |
| 39 | GitHub/GitLab/Linear issue import, PR drafts/checks, CI event hooks | L | конкретная issue/PR via authorized token; writes отдельным approval; не пушить без разрешения |
| 40 | Workflows-as-code: local YAML/JSON, dry-run и schedule/cron | L | recurrence, idempotency, disabled by default, missed run log, max attempts |
| 41 | Repo docs/AutoWiki + docs drift detection | M | ссылка на реальные symbols/code; regression при изменении API, не публикуем автоматически |
| 42 | Agent Readiness fix queue и доказанный before/after | M | score не обещает эффективность; новая версия проверена тем же набором правил |
| 43 | Cost / usage / effectiveness ledger | M | duration, retry rate, accepted changes, provider reported tokens; unknown cost не "$0"; no invented savings |

### P2. Собственный сервер, мобильность, реальное ограничение прав (17 задач)

| ID | Функция | Размер | Acceptance |
|---|---|---|---|
| 44 | Durable local jobs, crash/restart-safe queue | L | kill/restart во время выполнения → реальный recovery, без duplicate side effect |
| 45 | Удаленный worker на собственном Linux/Mac/VPS | XL | jobs pull-based, heartbeat, signed scoped job, revoke worker, no duplicate claim |
| 46 | Remote terminal только в строго авторизованной сессии | L | scoped, expired credential denied; никакого публичного raw shell |
| 47 | Workspace snapshots, reproducible environment, Git/container image pins | L | повторный запуск на другом host генерирует сопоставимые проверяемые артефакты |
| 48 | Docker/rootless container adapter + egress policy | XL | реальная filesystem/process/network isolation, тест запрещенного доступа; fail closed |
| 49 | VM-backed runner опционально | XL | уничтожение snapshot после job, отдельное хранилище proof, лимиты ресурсов |
| 50 | Runtime policy enforcement + signed approval manifest | L | approved exact plan, изменение path/argv/commit требует нового approval |
| 51 | Secrets store интеграция с OS/Vault; masking и scopes | L | секреты не в UI/trace/export, revoked credential недействителен |
| 52 | Сетевые allowlists и отдельные MCP permissions per project | L | неразрешенный DNS/network blocked на уровне runtime, нет обхода командой |
| 53 | Self-host Docker Compose/server installation, upgrades/backups | L | clean install, migration, restore; документированная сеть и auth |
| 54 | Authenticated local/remote dashboard, TLS, sessions/CSRF | XL | текущий loopback UI по-прежнему закрыт от remote по умолчанию; auth/abuse tests |
| 55 | PWA mobile pairing с read-only live status | L | QR/keys, revoke, replay block, нет raw browser cookies |
| 56 | Mobile approvals/requeue/cancel с scoped signed actions | L | stale action/other user/expired approval denied; оффлайн не повторит действие |
| 57 | Notifications / webhook integrations с opt-in | M/L | одно событие=одно уведомление; не отправляем private traces и не контактируем самовольно |
| 58 | Multi-user workspace + RBAC (viewer/reviewer/operator/admin) | XL | tenant boundaries, least privilege, user roles, access tests incl negative cases |
| 59 | Append-only audit/event log, retention/exports, offsite backups | L | захват mutation actor, tamper detection model, selective data retention/restore |
| 60 | Budget policy, run concurrency, time/CPU/memory caps | L | cap enforcement на HQ workers; provider subscription costs reported only from provider data |

### P3. Большие функции и экосистема (14 задач)

| ID | Функция | Размер | Acceptance |
|---|---|---|---|
| 61 | Extension SDK с manifests, typed tools, capability permissions | XL | third-party extension запускается только в заявленном API/sandbox; version compatibility |
| 62 | Community Skills/Workflows registry, reviewed package manifests | L | source/license/signature/versions/permissions, revoke и vulnerability update |
| 63 | Read-only HQ proof plugin для существующих инструментов (MCP/ACP, OpenHands, CLI) | M/L | другой клиент реально запрашивает proof и его source SHA; без автоматических host writes |
| 64 | Visual artifact workbench: docs/Markdown/Mermaid/Excalidraw images | L | inspect diff and approved writes, files remain in repo scope; no arbitrary script execution |
| 65 | Project knowledge map / architecture diagram linked to sources | L | recorded vs inferred relation, linked commit, staleness and missing coverage explicit |
| 66 | Comparative Evals: один task corpus, two harness configurations, same model, hidden oracle | L/XL | reproducible no-model baseline and optional model runs, fixed budgets, holdout leak blocked, report failures |
| 67 | Optimization Lab: baseline → changed prompt/skill → independent holdout validation | L | compare same inputs/version/cost/quality; no bogus speed claims; user approves real model usage |
| 68 | Model/agent routing by explicit policy, no model gateway lock-in | L | user-defined capability and cost rules; fallback transparent; no automatic higher-price model without approval |
| 69 | Large multi-project dependency graph + release train orchestration | XL | multiple repos, rollback plans, release proofs, no deployment by assumption |
| 70 | Local integrations with Git, issue trackers and CI via interoperable formats | L | fixture integration from public spec and actual read-only/live authorization where requested |
| 71 | Signed reproducible quality evidence / attestations | L | signature verification and source/proof digest invalidation; not compliance certificate |
| 72 | Org OIDC/SSO with mature IdP, team policy hierarchy | XL | authentic org boundaries, no homegrown identity cryptography |
| 73 | Community benchmark suite and interactive offline demo garden | L | reproducible case reports, no fake stars/testimonials, outside contributors can run without model keys |
| 74 | Extension marketplace + visual workflow builder | XL | graph validates schema, policy reviewed, no uncontrolled third-party execution; native templates before arbitrary plugins |

## 5. Как соберем в одну систему, а не 74 разрозненные функции

```text
HQ desktop / local web / paired mobile PWA
  |
  +-- projects, tasks, missions, attention, reviews
  +-- skills + adapters + permissions registry
  +-- reports, proofs, metrics, integrations
  |
  v
Durable control plane (SQLite locally; optional server DB later)
  +-- scheduler / DAG / event ledger / lease fencing
  +-- reviewed policy + scoped approval
  +-- worker adapter API / provider capability discovery
             |           |            |
            Codex       ACP       other native CLI
             |
  local worker / own remote runner / opt-in container or VM
             |
  immutable Git checkpoints / worktrees
             |
  independent Verification Engine
  build + tests / Sec Gate / Visual Proof / Crash Lab / Evals
             |
  signed/hashed proof bundle, exact SHA, PASS / FAIL / INCOMPLETE
```

Core control plane and proof runner must not depend on a particular model. Concrete native agent adapters are small separately tested components. Use external standard tools where reasonable rather than duplicate Playwright, Gitleaks, OCI, Git or auth.

## 6. Релизная стратегия (не обещание сроков)

**Первый следующий релиз: agent-ready + verified.** Цель — установка, выбор реального Git-репозитория, понятный readiness report, список улучшений, запуск согласованной миссии, отчет на конкретный commit. Из списка P0 в первую очередь 02,04,06,11,12,13,16,19: это не новая витрина. Demo no account, real fail/pass in two project states. Разработка P0 должна использовать existing Agent HQ ledger и gates, а не создавать параллельную БД.

**Следующий крупный инкремент: multi-agent OS.** 21–31, 38–40, 43: honest provider adapters, supervisor, context, workspace recipes, shared workstreams and real review. Для alpha допускаем Codex и один дополнительный адаптер, только после real smoke с разрешенным доступом. Не прекращаем поддержку v0.6.

**Потом personal cloud / team OSS.** 44–60: пользователь сам запускает host на Mac/Linux/VPS, локальный UI и мобильное pairing. Security model и auth обязательны до remote access.

**Затем ecosystem + optimization.** 61–74: отдельный reusable layer для других агенто-оболочек, curated plugins/skills, actual evaluation protocol and portable proof. Это дает распространение через чужие рабочие процессы без необходимости полностью их заменять.

Идея бесплатного продукта подтверждается конкурентами, но не все бесплатные решения имеют permissive license. Не переносить коммерческий код/закрытый UI, не копировать маркетинговые тексты, не создавать искусственные звезды.

## 7. Что делаем для узнаваемости без маркетинговой пыли

- Опубликовать reproducible demo: один реальный баг в нескольких версиях, agent says done, exact SHA proof fail, новый commit исправляет, CI зеленый; любой запускает локально без API ключа.
- Бесплатный CLI/скрипт readiness audit, который полезен даже тем, кто не использует Agents dashboard. Отчет с actual evidence и конкретной очередью.
- Интеграции с существующими coding tools/MCP/CI вместо требования поменять любимую IDE.
- Публичные issues/roadmap, contribution guide, небольшие good first issues, реальный changelog, проверяемое FAQ, реальные отзывы.
- Уступить первенство в количестве редакторов, но не в качестве доказательств, воспроизводимости и self-host. Дальше расширять по запросу реальной аудитории.
- Продумать отличительное имя из-за совпадения GitHub Agent HQ; решение отдельно, не ломать текущие ссылки.

## 8. Принципы безопасного и технически честного OSS

Не использовать у себя неподтвержденные данные сторонних от имени пользователей. Не копировать код под закрытой лицензией, внимательно соблюдать NOTICE и attribution в MIT reuse. MCP и worktrees сами по себе не OS sandbox. Настоящие секреты и private code не включать в demos/artifacts. Публиковать только проверяемые показатели. На proof status `incomplete` нельзя ставить зеленый pass. Не утверждать, что приложение поддерживает provider, пока adapter, auth и контрольный сценарий реально не проверены.

Ок: бесплатный self-hosted софт, собственный сервер и собственный доступ к модели. Не ок: обещание бесплатного коммерческого inference, гарантий защиты, SOC2/ISO compliance, безусловной поддержки каждой модели, бесплатного hosted compute или автоматического обхода лимитов провайдеров.

План не является подтверждением, что перечисленные новые модули уже реализованы: v0.6.0 опубликован, остальные — предлагаемая очередь для согласования.
