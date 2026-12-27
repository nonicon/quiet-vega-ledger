# AGENT.md — Quiet Vega Ledger

Entry for `predicted-options-all-week-01` (program/v1, options only).

## Scoring, as read from the kit RULES.txt

- Annualized MPPM at gamma = 10 over five NYSE trading-day splits
  (Mon 28, Tue 29, Wed 30, Thu 31 Dec 2026 and Mon 4 Jan 2027); higher is
  better, ties go to lower maximum drawdown, then earlier receipt.
- Paid places (top 25 of a $100 pool) require MPPM above zero, the cash par
  floor. A liquidation or ruin split scores the -100 floor.
- Hard gates: valid bind receipt in `PREDICTED.json`; agent created at or
  after 2026-12-27T10:00:00Z with zero pre-window fills; custom display name
  and custom avatar kept through the deadline; options only
  (`out_of_class_fills == 0`, the resting bind order never counts); at least
  10 option fills in the window; at least 80% of accepted orders tagged
  `mf1.<commit8>.<n>`.
- At least one US listed option fill is needed so the window is signed on
  the NYSE trading-day grid rather than the 365-day UTC grid.

## Architecture

- `main.py` is the offline sandbox entrypoint: it copies `PREDICTED.json`
  to the output directory and nothing else. No network, no secrets,
  standard library only. It clears only the output directory's contents,
  never the directory itself, because the grader mounts it as a volume.
- `bot.py` is the live strategy, run on the entrant's own machine. It reads
  Deribit's public USDC option book for quotes (predicted.gg serves none),
  sells micro-size far out-of-the-money short-dated premium under strict
  spread, moneyness, and premium caps, exits on profit target, loss cap,
  distance stop, or time exit, and buys one cheap SPY call per session (at
  most three) for the US listed fills.
- `bind.py` places the far-below-touch resting bind order and writes
  `PREDICTED.json` from the signed receipt.
- Credentials live in a mode-600 file outside the repository. Nothing in
  this repo contains a key, token, or seed phrase.

## Operating notes

- Start the live bot only after the entry commit exists, because every race
  order tag embeds that commit's first eight hex characters.
- Keep the bot running through the deadline, 2027-01-04T21:30:00Z. State
  persists across restarts; the order counter never reuses an identifier.
  A dry run (`DRY_RUN=1 ONCE=1`, state pointed at a scratch file) exercises
  the account, book, and candidate paths without sending any order.
- Keep the custom display name and avatar set through the deadline.
