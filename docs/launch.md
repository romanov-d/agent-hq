# Maintainer launch checklist (draft)

Lead with a failure you can reproduce: a worker stops halfway through a change; a replacement picks up the checkpoint; an actual failing check keeps the task unverified. Let people run the fixture without an account. Show all three states, including failure.

1. Publish a tested release in the existing repository. Capture the integrated local dashboard using only the disposable fixture, and label the screenshots. Link the quickstart and the recorded revision. Confirm links from a clean checkout.
2. Ask maintainers to try recovery on a disposable project and open an issue describing where the handoff failed or was unclear. Do not manufacture stars, adoption figures, benchmarks or endorsements.
3. For an optional [Show HN](https://news.ycombinator.com/showhn.html), present a runnable tool rather than just a version announcement. Suggested title: “Show HN: A local handoff and verification queue for coding agents”. Explain the tradeoffs and stay available for technical questions. No vote requests.
4. The [OpenAI Codex for Open Source program](https://openai.com/form/codex-for-oss/) considers actual use, ecosystem importance and maintenance. Keep dated evidence: outside issues, merged fixes, release work and real adoption. No star threshold or grant is assumed. The maintainer should review and submit their own application. This file is a draft, not an announcement or application.

## Post drafts (not published)

**Show HN:** A local handoff and verification queue for coding agents

I wanted to know what survives when a coding agent stops mid-change. Agent HQ keeps the checkpoint in Git and the handoff in SQLite. A new worker gets a separate worktree, and a task stays in review until its checks pass on the submitted commit. Try `python3 demo/mission_demo.py` from the repo: the first worker times out, the second fails a real test, and the third fixes it. The workers in this demo are fixtures, so you don't need an API key. I'd like feedback from people who've actually had to pick up a broken agent run.

**Short social post:** An agent saying “done” isn't a test result. I built a local queue for coding agents that keeps the failed check, the retry and the exact commit that passed. Try the no-account recovery demo: https://github.com/romanov-d/agent-hq. The native worker adapter currently supports Codex CLI. Where does a handoff usually lose context for you?
