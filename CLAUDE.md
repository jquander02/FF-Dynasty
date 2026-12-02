# Dynasty Analyzer

A public app for the **Dynasty** league on Sleeper (league `1312163152787443712`), served from
GitHub Pages: https://jquander02.github.io/FF-Dynasty/. The repo is public and so is the app.
Anyone in the league can read both.

## What belongs here

- **Only information that is already public, compiled differently.** Sources: Sleeper's league,
  roster, transaction and projection data; nflverse stats; FantasyCalc and DynastyProcess market
  values. Summaries, history, standings, values and neutral views of these are fine.
- **Neutral.** Nothing is tied to one manager or built to give one team an edge over the others.
- **What stays in or comes out of the app is the owner's decision.** Ask before adding a new kind
  of advice or recommendation, and before removing a feature.
- **Data sources' terms (checked Dec 2, 2026).** FantasyCalc: keep the "FantasyCalc" credit linking
  to fantasycalc.com in `site/index.html` (outside `<main>`, so it's there without JavaScript), call
  only `GET /values/current`, and free use ends at 1,000 monthly users. Sleeper: stay well under its
  1,000 calls a minute (client 500, crawl 240); its terms bar automated collection beyond the API's
  purpose, so the other-league trade crawl is capped (`market_trades.DISCOVER = False`): ask the owner
  before growing it again. Tested in `tests/test_attribution.py` and `tests/test_market_trades.py`.
- No secrets in this repo: no tokens, keys, passwords or PINs, in code, docs, commits or workflow
  files. The only secret the workflows use is the optional `BACKUP_TOKEN` (set in repo settings).
- The database is never uploaded here (artifacts of a public repo are public). It lives in the
  Actions cache; backups are kept privately and restored only if the cache is lost.

## Working here

- Tests: `python -m unittest discover -s tests`.
- Values are the market (FantasyCalc, DynastyProcess as fallback). The projection model was
  retired on Nov 28, 2026 after it did no better than the market or Sleeper; don't bring back a
  home-made value model without a test that beats the market.
- Keep commits self-contained and the tests green on main.
- A push only starts a refresh for `site/**`, `dynasty/**`, `config.yaml`, `requirements*`. For
  anything else, dispatch `refresh.yml` by hand.
