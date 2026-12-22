"""Download liquidation events and write data/liquidations.csv.gz.

    python -m liqstudy.collect                  # every source, resumes if stopped
    python -m liqstudy.collect aave_arbitrum    # one source
    python -m liqstudy.collect --build          # rebuild the table from data/raw

Raw logs are appended to data/raw/<source>.jsonl, one line per block range.
"""

import concurrent.futures as cf
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .decode import AAVE_TOPIC, COMPOUND_TOPIC, decode_aave, decode_compound, decode_text
from .rpc import Rpc

DATA = Path(__file__).resolve().parents[1] / "data"
RAW = DATA / "raw"
CONFIRMATIONS = 100  # stay behind the head so that a reorg cannot change saved logs

AAVE_V3_L2 = ["0x794a61358D6845594F94dc1DB02A252b5b4814aD"]
SOURCES = {
    "aave_ethereum": dict(
        urls=["https://rpc.mevblocker.io", "https://gateway.tenderly.co/public/mainnet"],
        reads="https://ethereum-rpc.publicnode.com",
        topic=AAVE_TOPIC,
        decode=decode_aave,
        addresses=[
            "0x7d2768dE32b0b80b7a3454c06BdAc94A69DDc7A9",  # v2 pool
            "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2",  # v3 pool
        ],
        start=15_500_000,
        step=10_000,
        workers=2,
    ),
    "aave_arbitrum": dict(
        urls=["https://arb1.arbitrum.io/rpc"],
        reads="https://arbitrum-one-rpc.publicnode.com",
        topic=AAVE_TOPIC,
        decode=decode_aave,
        addresses=AAVE_V3_L2,
        start=7_700_000,
        step=2_000_000,
        workers=2,
    ),
    "aave_optimism": dict(
        urls=["https://mainnet.optimism.io", "https://optimism.gateway.tenderly.co"],
        reads="https://optimism-rpc.publicnode.com",
        topic=AAVE_TOPIC,
        decode=decode_aave,
        addresses=AAVE_V3_L2,
        start=4_300_000,
        step=10_000,
        workers=4,
    ),
    # Compound v2 and its forks: every contract that emits the same event.
    "compound_ethereum": dict(
        urls=["https://rpc.mevblocker.io", "https://gateway.tenderly.co/public/mainnet"],
        reads="https://ethereum-rpc.publicnode.com",
        topic=COMPOUND_TOPIC,
        decode=decode_compound,
        addresses=None,
        start=15_500_000,
        step=10_000,
        workers=2,
    ),
}


def read_raw(path):
    """Saved ranges. A half-written last line, left by a stopped run, is skipped."""
    if not path.exists():
        return []
    ranges = []
    for line in path.read_text().splitlines():
        try:
            ranges.append(json.loads(line))
        except ValueError:
            continue
    return ranges


def pending(start, step, head, saved):
    """Block ranges still to fetch, at most `step` blocks each.

    Every gap in the saved ranges is returned: ranges that failed, and the newest one,
    which stops at the chain head of the run that saved it.
    """
    gaps, reached = [], start - 1
    for first, last in sorted((item["first"], item["last"]) for item in saved):
        if first > reached + 1:
            gaps.append((reached + 1, first - 1))
        reached = max(reached, last)
    if reached < head:
        gaps.append((reached + 1, head))
    return [
        (first, min(first + step - 1, last))
        for low, last in gaps
        for first in range(low, last + 1, step)
    ]


def fetch(name):
    source = SOURCES[name]
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / f"{name}.jsonl"
    nodes = [Rpc(url) for url in source["urls"]]
    head = nodes[0].block_number() - CONFIRMATIONS
    todo = pending(source["start"], source["step"], head, read_raw(path))
    print(f"{name}: {len(todo)} ranges to fetch, up to block {head}", flush=True)

    def one(block_range):
        # The next node is asked only when the one before it cannot answer.
        for node in nodes:
            try:
                logs = node.get_logs(*block_range, source["topic"], source["addresses"])
                return block_range, logs, None
            except Exception as err:
                error = err
        return block_range, None, error

    failed = 0
    with open(path, "a") as out, cf.ThreadPoolExecutor(source["workers"]) as pool:
        for (first, last), logs, err in pool.map(one, todo):
            if err is not None:
                failed += 1
                print(f"  blocks {first}-{last} failed: {err}", flush=True)
                continue
            out.write(json.dumps({"first": first, "last": last, "logs": logs}) + "\n")
            out.flush()
    if failed:
        raise SystemExit(f"{name}: {failed} ranges failed. Run again to fetch them.")


def to_rows(logs, decode):
    rows = [decode(log) for log in logs if not log.get("removed")]
    table = pd.DataFrame([row for row in rows if row])
    return table.drop_duplicates(["tx", "log_index"]).reset_index(drop=True)


def fill_times(table, node, cache, spacing=10_000, batch=10):
    """Some nodes leave out block times. Interpolate between known blocks."""
    missing = table["ts"] <= 0
    if not missing.any():
        return table
    low = table.loc[missing, "block"] // spacing * spacing
    marks = sorted(int(block) for block in set(low) | set(low + spacing))
    known = json.loads(cache.read_text()) if cache.exists() else {}
    todo = [block for block in marks if str(block) not in known]
    batches = [todo[i : i + batch] for i in range(0, len(todo), batch)]
    for times in map(node.block_times, batches):  # one at a time: nodes limit the rate
        known.update({str(block): ts for block, ts in times.items()})
        cache.write_text(json.dumps(known))
    times = [known[str(block)] for block in marks]
    table.loc[missing, "ts"] = np.interp(table.loc[missing, "block"], marks, times).astype(int)
    return table


def token_info(node, token, compound):
    """Symbol and units per raw amount. None when the contract does not answer."""

    def read(address, selector):
        return node.call("eth_call", [{"to": address, "data": selector}, "latest"])

    try:
        rate = 1.0
        if compound:
            # Seized amounts are cTokens. Today's exchange rate converts them to the
            # underlying token, so old amounts come out slightly too large.
            rate = int(read(token, "0x182df0f5"), 16) / 1e18
            token = "0x" + read(token, "0x6f307dc3")[-40:]
        decimals = int(read(token, "0x313ce567"), 16)
        return decode_text(read(token, "0x95d89b41")).upper(), rate / 10.0**decimals
    except (RuntimeError, ValueError, OSError):
        return None


def build(names):
    parts = []
    for name in names:
        source = SOURCES[name]
        logs = [log for item in read_raw(RAW / f"{name}.jsonl") for log in item["logs"]]
        node = Rpc(source["reads"], tries=3)
        cache = RAW / f"{name}_times.json"
        table = fill_times(to_rows(logs, source["decode"]), Rpc(source["urls"][0], wait=10), cache)
        compound = source["decode"] is decode_compound
        tokens = sorted(table["token"].unique())
        with cf.ThreadPoolExecutor(4) as pool:
            info = dict(zip(tokens, pool.map(lambda t: token_info(node, t, compound), tokens)))
        known = table["token"].map(lambda token: info[token] is not None)
        print(f"{name}: {len(table)} events, {(~known).sum()} without token data", flush=True)
        table = table[known].copy()
        table["symbol"] = [info[token][0] for token in table["token"]]
        table["amount"] = [a * info[t][1] for a, t in zip(table["raw_amount"], table["token"])]
        table["source"] = name
        parts.append(table)
    columns = ["source", "ts", "block", "symbol", "amount", "tx", "log_index"]
    events = pd.concat(parts)[columns].sort_values(["source", "block", "log_index"])
    events.to_csv(DATA / "liquidations.csv.gz", index=False, float_format="%.8g")
    print(f"saved {len(events)} events")


if __name__ == "__main__":
    args = [arg for arg in sys.argv[1:] if arg != "--build"]
    if "--build" not in sys.argv:
        for source_name in args or SOURCES:
            fetch(source_name)
    build(list(SOURCES))
