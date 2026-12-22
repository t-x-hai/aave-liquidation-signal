"""Download hourly Bybit perpetual prices for every liquidated token.

    python -m liqstudy.prices
"""

import concurrent.futures as cf
import json
import time
import urllib.parse
import urllib.request

import pandas as pd

from .collect import DATA
from .study import END, START, candidates

URL = "https://api.bybit.com/v5/market/kline?"
HOUR = 3_600_000


def page(symbol, first, last):
    query = dict(category="linear", symbol=symbol, interval=60, start=first, end=last, limit=1000)
    for attempt in range(6):
        try:
            with urllib.request.urlopen(URL + urllib.parse.urlencode(query), timeout=30) as reply:
                body = json.loads(reply.read())
        except OSError:
            body = {"retCode": -1}
        if body["retCode"] == 0:
            return body["result"]["list"]
        if body["retCode"] == 10001:  # no such symbol
            return None
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{symbol}: {body}")


def download(token):
    path = DATA / "prices" / f"{token}.csv.gz"
    if path.exists():
        return token, "kept"
    first = int(pd.Timestamp(START, tz="UTC").timestamp() * 1000)
    end = int(pd.Timestamp(END, tz="UTC").timestamp() * 1000)
    rows = []
    while first < end:
        batch = page(f"{token}USDT", first, min(first + 999 * HOUR, end - HOUR))
        if batch is None:
            return token, "not listed"
        rows += batch
        first += 1000 * HOUR
    if not rows:
        return token, "no prices"
    table = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume", "turnover"])
    table = table[["ts", "close", "turnover"]].astype({"ts": "int64"}).sort_values("ts")
    table.drop_duplicates("ts").to_csv(path, index=False)
    return token, f"{len(table)} hours"


if __name__ == "__main__":
    (DATA / "prices").mkdir(parents=True, exist_ok=True)
    events = pd.read_csv(DATA / "liquidations.csv.gz")
    with cf.ThreadPoolExecutor(6) as pool:
        for token, outcome in pool.map(download, ["BTC", *candidates(events)]):
            print(token, outcome, flush=True)
