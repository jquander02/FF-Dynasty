# Instructions for Gemini

This project's rules live in CLAUDE.md. They apply to every agent working here, Gemini included.
Read them first and follow them exactly:

@CLAUDE.md

If the import above didn't load, open CLAUDE.md and read it before changing anything.

## Working alongside another agent

Claude also works in this repo and commits straight to `main`. To keep work from colliding:

- Run `git pull` before you start, and again right before you push.
- Keep each commit small and self-contained, and run `python -m unittest discover -s tests` first.
  Push only when the tests pass.
- Tell the owner what you pushed, so the next session can pull it first.
- Ask the owner before you edit `.github/workflows/`, `CLAUDE.md` or this file.

## The rules that matter most (the full list is in CLAUDE.md)

- No secrets anywhere: no tokens, keys, passwords or PINs in code, docs, commits or workflow files.
- Only information that is already public, and nothing built to favour one team. Ask the owner before
  adding a new kind of advice or removing a feature.
- Values are the market (FantasyCalc, DynastyProcess as fallback); no home-made value model.
- Keep the FantasyCalc credit in `site/index.html`, call only its `GET /values/current`, stay well
  under Sleeper's rate limit, and keep the other-league trade crawl capped (`DISCOVER = False`).
