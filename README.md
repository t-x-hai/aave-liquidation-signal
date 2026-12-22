# Do tokens bounce after on-chain liquidations?

When a loan on Aave is liquidated, the collateral is often sold at once. If that pushes the price too low, buying the token an hour later should pay off over the next day.

This repository collects liquidation events from public Ethereum, Arbitrum and Optimism nodes and tests the idea on three separate sets of events.

## Result

**Not reliably.** The effect looks strong where I first found it and is not confirmed by the two other sets of events. That is too weak to trade on.

![Mean return by source](figures/mean_return.png)

| Events from | Trades | Mean return | t-statistic | Before July 2024 | After | Placebo p |
|---|---|---|---|---|---|---|
| Aave, Ethereum | 460 | +0.92% | 3.0 | +0.71% | +1.15% | 0.001 |
| Aave, Arbitrum and Optimism | 131 | +0.68% | 1.0 | +1.52% | +0.44% | 0.006 |
| Compound v2 and forks, Ethereum | 273 | −0.34% | −1.3 | −0.21% | −0.52% | 0.705 |

- **Aave on Ethereum** is where the idea came from. It was roughly the hundredth strategy idea I had tested, so one t-statistic of 3 is weak evidence.
- **Aave on Arbitrum and Optimism** points the same way, but the evidence is thin: four tokens, a t-statistic of 1, and one day that brings in 43% of the total profit. The placebo test looks better than that because it moves each token's dates separately, so its runs never pile several tokens onto one crash day.
- **Compound v2 and its forks** have the same mechanism on the same chain, and the average trade loses money.

Returns are per trade, after costs and hedged with bitcoin. t-statistics are clustered by day, because one crash triggers many tokens at once. The placebo p-value is the share of 1,000 runs with shifted event dates that did at least as well.

## Method

1. **Events.** `LiquidationCall` logs from the Aave v2 and v3 pools, and `LiquidateBorrow` logs from every Compound v2 style contract: 178,631 usable events. Arbitrum and Optimism start in April 2022, Ethereum in September 2022.
2. **Trigger.** Liquidated collateral in one hour reaches 1% of the token's median hourly futures turnover over the past 30 days.
3. **Trade.** Buy one hour after the trigger hour closes, sell bitcoin futures against it using a 60-day beta, hold for 24 hours. At most one trade per token and day.
4. **Costs.** 0.105% on the token and 0.06% per unit of beta on the hedge, round trip.

Ether, bitcoin and dollar tokens are left out. The trigger, delay and holding period come from the first Ethereum test and were not changed for the other two sets.

## Data checks

- **Gaps.** Public nodes refuse some block ranges, and those tend to be the busiest ones. The collector finds every gap in the saved ranges, asks a second node when the first fails, and picks up where it stopped.
- **Duplicates.** Events are identified by transaction and log index, so two equal liquidations in one transaction both count.
- **Names.** Three collateral symbols belong to a different coin on Bybit: STRK, BANK and DOG. They are excluded by hand.
- **Look-ahead.** Tests change future prices and turnover and check that triggers, betas and entries stay the same.

## Run it

```bash
pip install -r requirements.txt
python -m pytest
python -m liqstudy.prices    # hourly Bybit prices, a few minutes
python -m liqstudy.study     # writes results/ and figures/
```

The event table is included, so you only need the collector to update it:

```bash
python -m liqstudy.collect   # about 18,000 requests for the full history, no API key needed
```

| File | What it does |
|---|---|
| `liqstudy/rpc.py` | JSON-RPC client that retries and splits block ranges |
| `liqstudy/decode.py` | Decodes Aave and Compound liquidation logs |
| `liqstudy/collect.py` | Downloads events, resumes, builds `data/liquidations.csv.gz` |
| `liqstudy/prices.py` | Downloads hourly prices |
| `liqstudy/study.py` | Triggers, trades, placebo test, figure |

## Limits

- Only tokens with a Bybit perpetual future are tested. Funding payments and slippage beyond the fixed costs are not included.
- Compound contracts that hold ether do not name an underlying token. Their 7,280 events are dropped, which changes nothing here because ether is not tested.
- Compound amounts are converted with today's exchange rates, so older ones come out slightly too large.
- Where a node leaves out block times, they are interpolated between blocks 10,000 apart. Checked against exact times, about 0.2% of blocks on Arbitrum and 0.3% on Optimism land in the wrong hour.

Built with AI coding tools.
