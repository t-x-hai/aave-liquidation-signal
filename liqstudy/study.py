"""Do tokens bounce back in the day after heavy on-chain liquidations?

    python -m liqstudy.study    # writes results/ and figures/
"""

from pathlib import Path

import numpy as np
import pandas as pd

from .collect import DATA

ROOT = Path(__file__).resolve().parents[1]
START, SPLIT, END = "2022-02-01", "2024-07-01", "2026-12-01"

THRESHOLD = 0.01  # liquidated USD in an hour / median hourly futures turnover
HOLD = 24  # hours
TOKEN_COST = 0.00105  # round trip, share of the position
HEDGE_COST = 0.0006  # round trip, per unit of beta
PLACEBOS = 1000

GROUPS = {
    "Aave, Ethereum": ["aave_ethereum"],
    "Aave, Arbitrum and Optimism": ["aave_arbitrum", "aave_optimism"],
    "Compound v2 and forks, Ethereum": ["compound_ethereum"],
}

# Ether, bitcoin and dollar tokens are left out: their prices are not driven by
# liquidations on one lending market.
ETH_BTC = set(
    "ETH WETH STETH WSTETH CBETH RETH WEETH WEETHS OSETH ETHX RSETH EZETH METH SWETH ANKRETH "
    "SFRXETH FRXETH BTC WBTC CBBTC TBTC LBTC EBTC RENBTC SBTC HBTC SOLVBTC FBTC PAXG XAUT".split()
)
STABLE = set("UST FEI DOLA DAI SDAI GHO FRAX LUSD EURS AGEUR EURC EURE USDE SUSDE USDS SUSDS RAI MIM".split())

# Collateral whose symbol belongs to a different coin on Bybit.
WRONG_PERP = {
    "STRK",  # Strike on chain, Starknet on Bybit
    "BANK",  # BanklessDAO on chain, Lorenzo Protocol on Bybit
    "DOG",  # The Doge NFT on chain, a Bitcoin rune on Bybit
}


def candidates(events):
    skip = ETH_BTC | STABLE | WRONG_PERP
    names = events["symbol"].dropna().unique()
    return sorted(
        name
        for name in names
        if name.isascii() and name.isalnum() and "USD" not in name and name not in skip
    )


def load_prices(token, hours):
    path = DATA / "prices" / f"{token}.csv.gz"
    if not path.exists():
        return None
    table = pd.read_csv(path)
    table.index = pd.to_datetime(table["ts"], unit="ms")
    return table[["close", "turnover"]].reindex(hours)


def running_return(close):
    """Sum of hourly returns up to each hour."""
    return (close / close.shift(1) - 1).fillna(0.0).cumsum().to_numpy()


def daily_beta(close, btc_close):
    """60-day beta to BTC, using only days before the one it is applied to."""
    token = close.resample("D").last().pct_change(fill_method=None)
    btc = btc_close.resample("D").last().pct_change(fill_method=None)
    window = dict(window=60, min_periods=30)
    return (token.rolling(**window).cov(btc) / btc.rolling(**window).var()).shift(1)


def pressure(liquidated, prices):
    """Liquidated USD per hour over the median hourly turnover of the past 30 days."""
    usual = prices["turnover"].rolling(720, min_periods=300).median().shift(1)
    usd = liquidated * prices["close"]
    return (usd / usual.where(usual > 0)).fillna(0.0).to_numpy()


def track(prices, beta):
    """What a trade needs to know about one token, as one array per hour."""
    day = prices.index.normalize()
    return dict(
        total=running_return(prices["close"]),
        valid=prices["close"].notna().to_numpy(),
        beta=beta.reindex(day).to_numpy(),
        day=day.to_numpy(),
    )


def trades(triggers, token, btc_total):
    """BTC-hedged return after each trigger, at most one trade per day.

    A trigger in hour h is known when h closes. The trade opens one hour later, at
    the close of h + 1, and closes HOLD hours after that.
    """
    rows, used = [], set()
    for hour in triggers:
        opened, closed = hour + 1, hour + 1 + HOLD
        if closed >= len(btc_total) or not (token["valid"][opened] and token["valid"][closed]):
            continue
        day, hedge = token["day"][opened], token["beta"][opened]
        if day in used or not np.isfinite(hedge):
            continue
        used.add(day)
        gross = token["total"][closed] - token["total"][opened]
        gross -= hedge * (btc_total[closed] - btc_total[opened])
        rows.append((day, gross - TOKEN_COST - HEDGE_COST * abs(hedge)))
    return rows


def clustered_t(table):
    """t-statistic of the mean with standard errors clustered by day.

    Liquidations hit many tokens on the same crash day, so trades are not independent.
    """
    n = len(table)
    if n < 2:
        return np.nan
    mean = table["ret"].mean()
    sums = (table["ret"] - mean).groupby(table["day"]).sum()
    groups = len(sums)
    if groups < 2:
        return np.nan
    error = np.sqrt((sums**2).sum() * groups / (groups - 1)) / n
    return mean / error


def prepare(events, hours):
    """Prices, beta and liquidation pressure for each token with a Bybit perpetual."""
    btc = load_prices("BTC", hours)
    panel = {}
    for token in candidates(events):
        prices = load_prices(token, hours)
        if prices is None or prices["close"].notna().sum() < 2000:
            continue
        mine = events[events["symbol"] == token]
        slot = (mine["ts"] - int(hours[0].timestamp())) // 3600
        inside = (slot >= 0) & (slot < len(hours))
        amount = np.bincount(slot[inside], mine.loc[inside, "amount"], len(hours))
        heavy = pressure(amount, prices) >= THRESHOLD
        beta = daily_beta(prices["close"], btc["close"])
        panel[token] = track(prices, beta) | {"triggers": np.flatnonzero(heavy)}
    return panel, running_return(btc["close"])


def run(panel, btc_total, rng=None):
    """All trades. With rng, each token's triggers move by a random 30 to 400 days."""
    rows = []
    for token, item in panel.items():
        triggers = item["triggers"]
        if rng is not None:
            shift = rng.integers(30 * 24, 400 * 24)
            triggers = np.sort((triggers + shift) % len(btc_total))
        rows += [(token, day, ret) for day, ret in trades(triggers, item, btc_total)]
    return pd.DataFrame(rows, columns=["token", "day", "ret"])


def summarise(group, table, placebo_means):
    early, late = table[table["day"] < SPLIT], table[table["day"] >= SPLIT]
    mean = table["ret"].mean()
    return {
        "source": group,
        "trades": len(table),
        "days": table["day"].nunique(),
        "tokens": table["token"].nunique(),
        "mean_pct": 100 * mean,
        "t_clustered": clustered_t(table),
        "median_pct": 100 * table["ret"].median(),
        "share_positive": (table["ret"] > 0).mean(),
        "trades_before_split": len(early),
        "mean_pct_before_split": 100 * early["ret"].mean(),
        "trades_after_split": len(late),
        "mean_pct_after_split": 100 * late["ret"].mean(),
        "placebo_p": (1 + np.sum(np.array(placebo_means) >= mean)) / (1 + len(placebo_means)),
    }


def draw(summary):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 2.9))
    rows = summary.iloc[::-1].reset_index(drop=True)
    half = 1.96 * (rows["mean_pct"] / rows["t_clustered"]).abs()
    ax.axvline(0, color="#898781", linewidth=1)
    ax.errorbar(rows["mean_pct"], rows.index, xerr=half, fmt="o", color="#2a78d6", markersize=9,
                linewidth=2)
    for i, row in rows.iterrows():
        ax.annotate(f"{row['mean_pct']:+.2f}%", (row["mean_pct"], i), xytext=(0, 9),
                    textcoords="offset points", ha="center", color="#0b0b0b", fontsize=10)
    ax.set_yticks(rows.index, [f"{r.source}\n{r.trades} trades" for r in rows.itertuples()])
    ax.set_ylim(-0.5, len(rows) - 0.4)
    ax.set_xlabel("Mean 24-hour return after costs, hedged with BTC (%), with 95% interval")
    ax.tick_params(length=0, colors="#52514e")
    ax.xaxis.label.set_color("#52514e")
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#c3c2b7")
    fig.tight_layout()
    fig.savefig(ROOT / "figures" / "mean_return.png", dpi=160, facecolor="white")


def main():
    hours = pd.date_range(START, END, freq="h", inclusive="left")
    events = pd.read_csv(DATA / "liquidations.csv.gz")
    summary, all_trades = [], []
    for group, sources in GROUPS.items():
        panel, btc_total = prepare(events[events["source"].isin(sources)], hours)
        table = run(panel, btc_total)
        rng = np.random.default_rng(0)
        placebo = [run(panel, btc_total, rng)["ret"].mean() for _ in range(PLACEBOS)]
        summary.append(summarise(group, table, placebo))
        all_trades.append(table.assign(source=group))
    summary = pd.DataFrame(summary)
    summary.round(4).to_csv(ROOT / "results" / "summary.csv", index=False)
    pd.concat(all_trades).round(6).to_csv(ROOT / "results" / "trades.csv", index=False)
    draw(summary)
    print(summary.round(3).T.to_string())


if __name__ == "__main__":
    main()
