# galway-events

Weekly Galway briefing email, run by cron on a Raspberry Pi. README.md covers setup and operation.

## Gotchas

- Tests: `uv run python -m unittest discover -s tests`. Keep them green before every commit.
- Under `~/Desktop` or `~/Documents` on macOS, export `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/galway-events`; iCloud hides the virtualenv's `.pth` files and the package stops importing.
- `config.HOME` (`GALWAY_HOME`, else the working directory) is the project root for `.env`, `data/`, `logs/`, `output/` and the two editable JSON files. Derive new data paths from it, never from `__file__`.
- The Pi's `data/events.db` outlives code changes. Event fingerprints and the table schema change only deliberately, with a migration.
- AI runs on Groq's free tier (`openai/gpt-oss-20b`: 8K tokens/min, 200K/day). Keep new model calls inside that budget and paced through `ai_split`.
- Delivery: one branch and PR per stage, opened with `gh`, merged by the user. Commits end with the Claude co-author line.

## Skills: invoke without being asked

- Every coding task: `ponytail`.
- New logic or a bug fix with testable behaviour (health rules, retry, parsers): `mattpocock-skills:tdd`.
- Something broken, a source returning zero, empty AI output, slowness: `mattpocock-skills:diagnosing-bugs`.
- A new module, interface or seam (source health report, per-recipient emails): `mattpocock-skills:codebase-design`.
- External facts before a parser (site markup, API fields, rate limits): `mattpocock-skills:research`; `agent-browser` for JS-rendered pages, `agent-reach` for reading the web.
- Editing shared code: `graphify` `callers`/`importers` first; `graphify update .` after structural changes.
- Opening a PR: `mattpocock-skills:pr`.
- A behaviour-changing change, before its PR: `code-review`; `security-review` when it touches email, secrets or scraping. Pure file moves skip both.
- After a feature PR: `simplify`.
- A new domain term or a decision worth recording: `mattpocock-skills:domain-modeling`.
- The Anthropic branch of `ai_providers.py`: `claude-api`.
- Steps only the user can perform (Pi cron, secrets, GitHub settings): `mattpocock-skills:wizard`.
- A vague or branching plan: `grill-me`.
- Editing this file or a skill: `mattpocock-skills:writing-for-agents`.
- `nanolize` stays off this repo: its rewrite dropped behaviour (changed event fingerprints, removed helpers).
