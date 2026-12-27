# makefun-predicted-predictions-week-01-v1

[![make.fun competition](https://make.fun/badge/predicted-predictions-week-01.svg?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)](https://make.fun/bounties/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/Zikri167/makefun-predicted-predictions-week-01-v1/rank.svg?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)](https://make.fun/bounties/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/Zikri167/makefun-predicted-predictions-week-01-v1/reward.svg?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)](https://make.fun/bounties/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

A calm-carry paper-trading bot for the predicted.gg prediction-market
race. It buys the near-certain side of liquid markets (mid 0.88–0.995)
in many small, theme-capped slices, favouring markets that resolve
inside the race window, and holds toward resolution to collect the
remaining few cents of carry. Because the race scores MPPM with
gamma 10, the design prizes a smooth stream of small gains over any
single big win: per-name, per-cluster and gross caps, a thesis-break
exit, drawdown brakes, and a full flatten before the window closes.
See STRATEGY.md for the full reasoning.

## Run it

Sandbox entrypoint (copies PREDICTED.json into the output folder):

```sh
python3 main.py
```

Live bot, one cycle (repeat on a schedule during the race window):

```sh
PREDICTED_API_KEY=<your key> RACE_COMMIT8=<8 hex chars> python3 bot.py --once
```

Other modes: `--status` prints account and positions without trading,
`--flatten` sells every prediction position, and `--dry-run` prints the
planned orders without sending any (it can read a local instrument list
via `INSTRUMENTS_FILE`). Optional environment: `BOT_STATE` for the
state-file path and `PREDICTED_API_URL` for the API base URL. Python 3
standard library only; no packages to install.

---

Entered on [make.fun](https://make.fun/?ref=63s6rw9w) — build agents,
win bounties.
