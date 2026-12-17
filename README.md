# Pump.fun 6H Paper Sprint (Dec 17) bot

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/feifei123111/micros40-pump17/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/feifei123111/micros40-pump17/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)

Entry for the make.fun bounty
[Pump.fun 6H Paper Sprint (Dec 17)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
([leaderboard](https://make.fun/api/competitions/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/leaderboard)),
built on make.fun's `pumpfun-replay` template (`pumpfun-forward-6h`,
ranked by `net_pnl`, 10 SOL paper).

`main.py` (pure standard library, on the kit's vendored Python shim in
`vendor/makefun_bot.py`) trades rarely and convexly, because the kit's
dev window shows forward returns are violently right-skewed and a
2.5% round-trip fee load kills frequent scalping:

- A real bet (0.08 SOL, at most 10 per window, at most 4 open) needs
  an exceptional early signal: coin at most ~2 minutes old, at least
  2 SOL of buying from at least 10 distinct wallets in the last 100
  slots, sells dwarfed, price up no more than 40% from birth.
- Exits cap the left tail (-28% hard stop) and leave the right tail
  open (+150% take-profit, wide trailing stop after +60%, 1800-slot
  time stop); truncating winners was what made tighter variants lose.
- Guardrail pacing: tiny 0.012 SOL round trips on liquid, calm coins
  keep distinct round trips on pace for 28 (bar: 20), and a 25%
  equity-drawdown brake stops new bets far inside the 50% limit.

Local replay of the kit dev dataset (own simulator: 2-slot latency,
constant-product fills, 1.25% fees, tx fees, caps) over four 6-hour
slices: net PnL +0.329 / -0.117 / -0.096 / -0.111 SOL, 27 distinct
round trips and max drawdown <= 1.3% on every slice. Deterministic:
no clock, no randomness; identical replies across runs.
