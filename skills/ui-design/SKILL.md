---
name: ui-design
description: Design, implement and verify polished interfaces. Use for new or revised web and native UI, design-system work, Figma handoff, responsive layout, visual regression or a request to eliminate generic-looking design.
---

# UI design

Treat visual quality as an engineering deliverable, not a style prompt. Bring a finished interface and evidence that it works. Keep existing product behavior unless a change was requested.

## 1. Understand the task and choose a direction

Inspect the current interface, component library, tokens, product data and relevant user-provided references. Open the existing app at representative sizes before making changes. Identify:

- Who is using this screen, in what setting, and the decision or action they need to complete?
- One visual character (e.g. calm editorial, precise developer console, expressive media experience), with concrete reference traits: proportions, typography, density, color, motion.
- The acceptance criteria: essential content, primary action, interaction behavior and states; which existing behaviors must remain intact.

Use the user's actual reference rather than inventing a description of it. Borrow visual principles, not another product's brand, assets or composition. For broad redesigns, establish the shell and tokens and one representative screen first; extend the agreed direction consistently across the product.

## 2. Establish the system

- Reuse the project's components, fonts, icons, spacing and token names when possible. Map design values to semantic tokens (background, surface, elevated surface, primary text, muted text, accent, status), not arbitrary hex values scattered through components.
- Choose 1–2 type families, a deliberate type scale, spacing scale, 2–3 radii, tonal surfaces, and one main accent. Use text weight and size to create hierarchy. Light/dark themes should change tokens, not duplicate layouts; check actual rendered contrast in both.
- One clear primary action per task. Left-align dense content and data; use tabular numbers and tables or labeled charts for comparisons. Distinguish navigation, actions, selection, operational state and destructive controls. Keep the important content visible without unnecessary clicks.
- Use one coherent icon family/weight (e.g. licensed Phosphor Bold) for understandable actions; not emoji or arbitrary decorative badges. Use real labels and accessible names for icon-only controls. Respect asset licenses; keep private designs/assets private.
- Remove gratuitous borders, shadows, gradients, cards, badges, padded hero blocks and prose before adding decoration. Prefer spacing and subtle tonal separation. Do not copy generic three-card layouts or brand-agnostic purple gradients by default. Deliberate exceptions can be right for a particular product.

## 3. Implement function and state, not just the happy-path mockup

Preserve routing, persistence, actions, keyboard behavior and real data contracts. Do not show guessed analytics, fabricated records, or pretend an integration is connected. Use a disposable synthetic fixture for public demos, distinctly labeled. Ensure the UI handles empty, loading, error, disabled, permission denied, long text, crowded lists and data updates. Distinguish error from a measured negative result. Do not replace real controls with decorative replicas.

Forms need usable targets and visible labels or accessible names, valid invalid/focus states, contextual errors, preserved input, and sensible mobile keyboards. Keep state/selection after navigation when required. Dialogs need an accessible name, focus moved inside and returned to their trigger on close; isolate the background, trap focus appropriately, and support Escape/back. Check dropdowns, sticky headers, scroll containers, destructive confirmations and nested interactions.

## 4. Responsive and accessible by design

Web: check 320/360, 390/430, 768 and 1440 CSS px as relevant in Chromium and WebKit; include long/localized copy, 200% zoom or enlarged text, reduced motion and both themes. Reflow without body-level horizontal overflow; intentional two-dimensional tables may scroll in their own accessible container. Check orientation and safe areas for mobile layouts, especially sticky/fixed elements and virtual keyboard. Avoid disabling zoom. On iOS Safari, 16px form text and a sufficiently large input are useful practical defaults to minimize focus-zoom problems; verify on the relevant device. WebKit emulation is not a real iPhone/simulator test.

Target WCAG 2.2 AA: contrast ≥4.5:1 for ordinary text (3:1 for large text); 3:1 for relevant non-text controls/indicators against adjacent colors. As a product target use about 44px touch hit areas where practical (WCAG 2.2 AA minimum is generally 24px with defined exceptions, not 44). Do not rely solely on color. Test meaningful headings, labels, accessible names, focus visibility including sticky-header overlap, keyboard-only flows, and keyboard escape. Honor reduced motion; animation should communicate a state transition, not delay input. For native products, use their actual platform components, simulator/device and platform accessibility rather than web checks as a substitute.

## 5. Verify the actual app

Run from the intended checkout/build against a trusted local fixture. Record the revision (and dirty diff if uncommitted), route, browser/version, viewport, device scale, theme, fixture, and state. Use an isolated browser context with no personal sessions, secrets or production customer data. Follow permission boundaries: no new installs, remote design reads/writes, uploads, paid services or destructive operations without authorization.

1. Capture *before* images for changed routes and key states at fixed sizes with deterministic fixture data. Keep the approved baseline; don't overwrite it to make a failing test green.
2. Implement, boot the real interface, then drive actual clicks, keyboard, forms, navigation/back, resize, scrolling and error states. Inspect browser console, failed requests, relevant network/API results and layout measurements. Confirm routes and controls, not just that markup rendered.
3. Capture *after* images for the same states. Inspect full view and important cropped details with your eyes (or available vision). Check typography, spacing rhythm, contrast, clipping, scroll, alignment, density, states and the quality of motion. A working `screenshot` command is not a design review.
4. If the project has screenshot assertions, use `expect(page).toHaveScreenshot()` or its existing visual-diff tool. Pin rendering environment/font/browser, stabilize animations and dynamic content. Mask only documented irrelevant nondeterminism, not defects. Keep baseline/current/diff images; review changes explicitly before accepting a new baseline. A small pixel difference is not equivalent to good design; intended changes can be large.
5. Run axe or established accessibility checks plus manual keyboard/zoom/focus inspection; automated scans cannot certify WCAG. For performance-sensitive work, compare a repeatable local Lighthouse/DevTools measurement or trace under comparable conditions, and inspect actual animation/interaction. Lab scores are not production field data. A pretty screenshot does not prove accessibility, speed or functionality.
6. Fix findings and repeat affected scenarios; run regression tests for shared components and unrelated routes touched by shell changes. Do not declare success if a reachable critical interaction is broken or missing. Clearly label untested native devices/engines and unavailable tools.

Hand off a short evidence record: exact tested revision/dirty state, representative before/after screenshots, browser/viewport/theme/state results, failures fixed, remaining blockers and evidence paths. Never report a test as passed solely because an agent produced an artifact or said it was done.

## Optional tools, only when useful and available

A skill is workflow guidance. MCP exposes a tool interface, not proof of quality or model access; CLI/tests are reproducible checks. Prefer existing project tools and local/offline workflows. These are options, not bundled or enabled services:

- [Playwright visual assertions](https://playwright.dev/docs/test-snapshots), [Playwright MCP](https://github.com/microsoft/playwright-mcp): local screenshots, structured accessibility inspection, interaction and multi-browser tests. Use an isolated disposable profile; don't attach to the user's signed-in browser for QA unless authorized.
- [Figma Dev Mode MCP](https://developers.figma.com/docs/figma-mcp-server/trigger-specific-tools/): read the selected frame, variables/component context and screenshot when the user has authorized that design. Adapt to the actual codebase; returned snippets are context, not finished code. [Access and rate limits](https://developers.figma.com/docs/figma-mcp-server/rate-limits-access/) depend on the account/seat and operation. Canvas writes, uploads and credit-consuming tools are separate decisions.
- [Chrome DevTools MCP/CLI](https://github.com/ChromeDevTools/chrome-devtools-mcp) or built-in DevTools for computed CSS, layout debugging, network and performance traces. Use a dedicated test profile; remote performance lookups/telemetry may send information outside the device. Do not send private URLs or data to them; consult official privacy/configuration options for a local-only run.
- [axe-core](https://github.com/dequelabs/axe-core) and [Lighthouse](https://developer.chrome.com/docs/lighthouse/overview): local automated accessibility and performance QA, not certification or blanket guarantees.
- [Storybook](https://storybook.js.org/docs/writing-tests/) for component states when the project already uses a component framework, and [Design Tokens Community Group format](https://www.designtokens.org/faq/) for cross-tool token exchange when useful. Chromatic is an optional hosted visual-testing service requiring its own account/upload/plan; use local visual regression for private data by default. Never add a heavy component catalog only to make a small app look professional.
- [WCAG 2.2](https://www.w3.org/TR/WCAG22/) for concrete accessibility criteria; [Phosphor](https://github.com/phosphor-icons/core) for licensed SVG icons if consistent with the project's system.
