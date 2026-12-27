# Calm carry — strategy notes

## Thesis

Prediction markets are full of questions whose answer is almost, but not
quite, settled: a regime that will not fall this week, a leader who will
still be in office on Friday, a coin that will not halve by New Year.
The favourite side of those markets trades at 0.90–0.995, so holding it
to resolution earns the remaining few cents — the "carry" — with a very
high hit rate. One such bet is boring and occasionally catastrophic.
Twenty of them, sized small and spread across unrelated themes, turn
into a slow, steady drip of small gains. That drip is the whole strategy.

## Why this fits MPPM with gamma = 10

The race scores daily equity splits with MPPM at gamma 10, which punishes
downside variance far more than it rewards upside. A strategy that makes
+8% one day and −6% the next scores badly; a strategy that makes +0.15%
almost every day scores well, and only a positive score gets paid.
Calm carry is built for exactly that shape: many small, weakly correlated
positions, each capped at a couple of percent of equity, gross exposure
capped near half the account, and hard brakes that shrink or close the
book when equity slips from its peak. The aim is not the biggest return
in the field; it is the smoothest positive one.

## Selection

Each cycle the bot pulls the most active Polymarket markets and their
order books, maps them to the open predicted.gg instruments, and looks
at the favourite side of each market. A name qualifies when:

- the favourite's mid price is between 0.88 and 0.995,
- the spread is at most 0.012 (cheap to enter and, if needed, to exit),
- liquidity is at least $30k and 24h volume at least $15k,
- both sides exist as tradable, non-close-only instruments.

Markets resolving inside the race window (tier A) get a base weight of
2.4% of equity because their carry is actually collected during the
race. Later markets (tier B) need a mid of at least 0.93 and get 1.4%,
since only their mark-to-market drift counts. Within a tier, weight
scales a little with the size of the carry (1 − mid), between 0.7× and
1.3× the base, and candidates are ranked tier A first, then by carry per
day until resolution.

## Sizing and correlation

No theme may dominate: markets are grouped into keyword clusters (Cuba,
Iran, Bitcoin, the Fed, Ukraine, Trump, and so on) and each cluster is
capped at 9% of equity, because ten flavours of the same geopolitical
bet are one bet, not ten. Total gross target is capped at 55% of equity
across at most 28 names. A buy only happens when the gap to target is at
least $700 and 0.7% of equity, a single order never exceeds 20% of
equity, and nothing is bought above an ask of 0.996 where the remaining
carry no longer pays for the tail risk.

## Position management and brakes

Held positions are re-examined every cycle, even ones that no longer
pass selection:

- **Thesis break:** if the mid falls 0.07 below the entry price, or
  below 0.80 at all, the position is sold in full. A favourite sliding
  that far is usually news, not noise, and the remaining carry is not
  worth riding it down.
- **Carry exhausted:** at a mid of 0.9985 or higher the position is sold
  to lock the gain; there is almost nothing left to earn.
- **Past resolution:** positions are left to settle, unless the mid is
  under 0.5, in which case they are sold rather than trusted.
- **Drawdown brake:** equity is tracked against its peak. Down 2.5% and
  all targets halve with no new names; down 4% and the book is flattened
  for that cycle. Under gamma-10 scoring, stopping the bleed matters
  more than any single carry.
- **End of window:** after 2027-01-02 21:30 UTC the bot flattens
  everything, locking the result before the window closes at 23:47 UTC
  instead of gambling on last-hour marks.

Every order carries a `mf1.<commit8>.<n>` client id, with the counter
persisted to the state file before the request is sent so ids are never
reused after a crash.

## Risks

The tail is real: a 0.97 favourite that resolves the wrong way loses
roughly thirty times its expected carry, and correlated shocks (a war
escalation, a crypto crash) can hit several clusters at once. The
defences are diversification, small per-name and per-cluster caps, the
spread and liquidity filters that keep exits possible, the thesis-break
exit, and the drawdown brakes. Prices come from Polymarket's public
books while fills happen on predicted.gg paper trading, so marks can
differ slightly from executable prices; the minimum trade size and the
0.996 ask cap keep that slippage from eating the carry. Finally, tier B
positions may simply drift sideways and contribute nothing but variance,
which is why they are sized smaller and held to a stricter entry price.
