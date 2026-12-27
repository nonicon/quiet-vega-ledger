# Quiet Vega Ledger

[![make.fun](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/c/predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/nonicon/quiet-vega-ledger/rank.svg)](https://make.fun/c/predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/nonicon/quiet-vega-ledger/reward.svg)](https://make.fun/c/predicted-options-all-week-01)

A conservative short-premium options bot for the make.fun race
**predicted-options-all-week-01**: five regular NYSE sessions on
[predicted.gg](https://predicted.gg), scored by annualized MPPM at
gamma = 10, with paid places reserved for entries that beat the cash par
floor.

## Why short premium, why quiet

Gamma 10 is a heavy variance penalty: over five daily splits, one loud day
can erase four careful ones. Quiet Vega Ledger therefore keeps a ledger, not
a lottery ticket. It sells far out-of-the-money BTC and ETH USDC-settled
options on Deribit (through predicted.gg) with two to five days to expiry,
collecting the steepest part of the theta curve in micro size, and buys each
leg back on a profit target, a hard underlying-distance stop, or a time exit
well before expiry. A few one-contract far out-of-the-money SPY call
purchases during the regular session provide the US listed option fills the
race needs for its NYSE trading-day grid. Options only, always.

## Risk rules

- Premium collected per leg targets 0.25% of equity, capped at 0.4%, and
  the underlying notional per leg is capped at 5% of equity, so a cheap far
  strike can never hide a large tail behind a small premium.
- At most six open short legs; summed entry premium capped at 1.5% of
  equity. Legs whose venue fee would exceed 8% of premium are skipped.
- New sales halt for the day after a 0.8% down day.
- Candidates need strikes 6-11% out of the money and a quoted spread of at
  most 5% of mid, avoiding the venue's wide-spread penalty.
- Buyback exits: mark at or below 35% of entry premium (take profit), mark
  at or above 260% of entry premium (loss cap), underlying within 2% of the
  strike (distance stop), or under ten hours to expiry (time exit).
- Every race order is tagged `mf1.<commit8>.<n>` with a persisted monotonic
  counter, so restarts never reuse an identifier.

## Layout

- `main.py` — sandbox entrypoint. Copies `PREDICTED.json` to the output
  directory, byte for byte. Offline, standard library only, no secrets.
- `PREDICTED.json` — bind-by-receipt file: agent handle, the far-below-touch
  resting bind order, and its signed predicted.gg receipt.
- `bot.py` — the live strategy. Runs on the entrant's own machine against
  `https://api.predicted.gg`, reading Deribit's public ticker book for
  quotes. Standard library only.
- `bind.py` — computes the deterministic bind nonce and writes
  `PREDICTED.json` from the signed order receipt.
- `make_avatar.py` / `avatar.png` — the agent's custom profile picture,
  generated with a minimal standard-library PNG encoder.
- `test_bot.py` — offline unit tests for the nonce, sizing, candidate
  filters, exit rules, and session calendar.

## Running the live bot

The API key lives outside the repository in a mode-600 credential file and
is never committed:

```sh
PREDICTED_CRED_FILE=~/.predicted/quiet-vega-ledger.json \
RACE_COMMIT8=<first 8 hex chars of the submitted commit> \
python3 bot.py
```

Set `ONCE=1` for a single cycle or `DRY_RUN=1` to log intended orders
without sending them. State (order counter, open legs, daily equity anchor)
persists in `~/.predicted/quiet-vega-state.json` unless `BOT_STATE` says
otherwise.

## Tests

```sh
python3 -m unittest test_bot -v
```

## License

MIT. See `LICENSE`.
