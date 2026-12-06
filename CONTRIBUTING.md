# Contributing

Every change starts with an issue. This keeps scope explicit and the history readable.

## Workflow

1. **Issue first.** Find an existing issue or open one using the templates. Agree on the
   scope and acceptance criteria before writing code.
2. **Branch.** For anything touching rendering, planning, or config, branch from `main`:
   `git switch -c <issue-number>-<short-slug>` (e.g. `9-ci`).
3. **Commit.** Imperative subject (≤72 chars), explain *why* in the body, and reference
   the issue:
   - `Refs #12` for work in progress
   - `Closes #12` on the final commit
4. **Pull request.** PRs must link the issue (`Closes #N`), pass CI, complete the
   checklist in the PR template, and include studio screenshots (below).
5. **Small, low-risk changes** (docs, typos) may be committed directly to `main` with
   `Closes #N`. When in doubt, open a PR.
6. **Keep `main` green.** Never push a failing test suite.

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,ui]"
python scripts/make_fixtures.py   # synthetic tracks for integration tests
```

Requirements: Python 3.12, `ffmpeg`/`ffprobe`, and a system font (or `style.title_font`).

## Screenshots

Every PR includes screenshots of the web studio taken on the branch, so reviewers
see the change without checking it out. The studio's preview renders all three
aspects, so this covers render changes as well as UI changes.

```bash
npm ci && npx playwright install chromium     # once
node scripts/screenshot_ui.mjs                # -> out/screenshots/<branch>/*.png
scripts/publish_screenshots.sh                # pushes them, prints the Markdown
```

`screenshot_ui.mjs` starts `vp ui` on `fixtures/` (`--tracks`), selects `d_short`
(`--track`), waits for that track's three-aspect preview, pauses every preview at
2 s (`--at`), and saves `01-studio.png`, `02-preview.png`, `03-controls.png` and `04-post.png` at
2x. Previews render into a temp dir, never `out/`. Pick the track that shows the
change best: for example, a track with `clips/` for clip work.

`publish_screenshots.sh` commits the PNGs to the orphan `pr-screenshots` branch
(one folder per branch; never merged, so `main` carries no binaries) and prints a
`## Screenshots` block with links pinned to that commit. Paste it into the PR's
Screenshots section. After a change that alters the studio or the look, re-run both
and update the PR.

## Before opening a PR

- [ ] `ruff check .` and `ruff format --check .` pass.
- [ ] `npm run typecheck` passes and `node scripts/e2e_studio.mjs` prints ALL PASSED
      (studio frontend changes; it drives every studio interaction in Chromium).
- [ ] Changed `vp/ui/models.py`? Ran `python scripts/gen_api_types.py` and committed `openapi.json` + `api.d.ts`.
- [ ] `pytest -q` passes (55+ tests; integration tests render short fixtures).
- [ ] `vp inspect fixtures/d_short` and `vp render fixtures/d_short --aspect all`
      behave as expected.
- [ ] Studio screenshots captured on the branch and pasted into the PR (see Screenshots).
- [ ] README / DESIGN updated when behavior or config changes.
- [ ] No secrets, generated media, or `out/` artifacts staged (`fixtures/`, `out/`,
      `.venv/` are gitignored).
- [ ] The commit closes or references an issue.

## Style

- Pure logic belongs in `plan.py`, `hud.py`, `config.py` and is unit-tested.
- Renderer changes should extend `tests/test_render_smoke.py` (ffprobe assertions).
- Design decisions and their rationale live in `DESIGN.md`; update it rather than letting
  behavior drift.