# Maintainer launch checklist (draft)

Lead with a failure you can reproduce: a worker stops halfway through a change; a replacement picks up the checkpoint; an actual failing check keeps the task unverified. Let people run the fixture without an account. Show all three states, including failure.

1. Publish a tested release in the existing repository. Capture the integrated local dashboard using only the disposable fixture, and label the screenshots. Link the quickstart and the recorded revision. Confirm links from a clean checkout.
2. Ask maintainers to try recovery on a disposable project and open an issue describing where the handoff failed or was unclear. Do not manufacture stars, adoption figures, benchmarks or endorsements.
3. For an optional [Show HN](https://news.ycombinator.com/showhn.html), present a runnable tool rather than just a version announcement. Suggested title: “Show HN: A local handoff and verification queue for coding agents”. Explain the tradeoffs and stay available for technical questions. No vote requests.
4. The [OpenAI Codex for Open Source program](https://openai.com/form/codex-for-oss/) considers actual use, ecosystem importance and maintenance. Keep dated evidence: outside issues, merged fixes, release work and real adoption. No star threshold or grant is assumed. The maintainer should review and submit their own application. This file is a draft, not an announcement or application.
