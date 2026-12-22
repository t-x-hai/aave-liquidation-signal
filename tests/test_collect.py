import json

import pytest

from liqstudy.collect import fill_times, pending, read_raw, to_rows
from liqstudy.decode import decode_aave, decode_compound, decode_text
from liqstudy.rpc import RangeTooWide, Rpc

LINK = "514910771af9ca656af840dff83e8264ecf986ca"


def word(value):
    return f"{value:064x}"


def aave_log(amount=5, index=0, tx="0xaa", **extra):
    log = {
        "topics": ["0xe4", "0x" + LINK.rjust(64, "0"), "0x" + "1" * 64, "0x" + "2" * 64],
        "data": "0x" + word(7) + word(amount) + word(1) + word(0),
        "blockNumber": "0x10",
        "blockTimestamp": "0x64",
        "transactionHash": tx,
        "logIndex": hex(index),
    }
    return {**log, **extra}


def test_aave_row_uses_collateral_not_debt():
    row = decode_aave(aave_log(amount=12))
    assert (row["token"], row["raw_amount"]) == ("0x" + LINK, 12)
    assert (row["block"], row["ts"]) == (16, 100)


def test_compound_row_and_shape_check():
    log = aave_log(topics=["0x29"])
    log["data"] = "0x" + word(1) + word(2) + word(3) + LINK.rjust(64, "0") + word(9)
    row = decode_compound(log)
    assert (row["token"], row["raw_amount"]) == ("0x" + LINK, 9)
    assert decode_compound(aave_log(topics=["0x29"])) is None


def test_symbol_as_string_and_as_bytes32():
    text = "LINK".encode().hex().ljust(64, "0")
    assert decode_text("0x" + word(32) + word(4) + text) == "LINK"
    assert decode_text("0x" + text) == "LINK"


def test_equal_amounts_in_one_transaction_are_kept():
    logs = [aave_log(index=1), aave_log(index=2), aave_log(index=2)]
    assert len(to_rows(logs, decode_aave)) == 2


def test_reorged_logs_are_dropped():
    logs = [aave_log(index=1), aave_log(index=2, removed=True)]
    assert len(to_rows(logs, decode_aave)) == 1


def test_wide_ranges_are_split_without_gaps_or_overlap():
    class Node(Rpc):
        asked = []

        def call(self, method, params):
            first, last = (int(params[0][k], 16) for k in ("fromBlock", "toBlock"))
            if last - first >= 10:
                raise RangeTooWide
            self.asked.append((first, last))
            return list(range(first, last + 1))

    assert Node("").get_logs(100, 199, "0x") == list(range(100, 200))


@pytest.mark.parametrize("message, wide", [("block range is too wide", True), ("rate limit", False)])
def test_rate_limit_is_not_mistaken_for_a_wide_range(message, wide):
    node = Rpc("", tries=1)
    node._post = lambda payload: {"error": {"message": message}}
    with pytest.raises(RangeTooWide if wide else RuntimeError):
        node.call("eth_getLogs", [{}])


def test_resume_finishes_the_half_done_range():
    first_run = pending(0, 100, 249, [])
    assert first_run == [(0, 99), (100, 199), (200, 249)]
    saved = [{"first": a, "last": b} for a, b in first_run]
    assert pending(0, 100, 420, saved) == [(250, 349), (350, 420)]


def test_failed_range_is_asked_again():
    assert pending(0, 100, 299, [{"first": 0, "last": 99}, {"first": 200, "last": 299}]) == [(100, 199)]


def test_small_gap_inside_a_large_step_is_found():
    saved = [{"first": 0, "last": 19}, {"first": 30, "last": 99}]
    assert pending(0, 100, 99, saved) == [(20, 29)]


def test_half_written_line_is_skipped(tmp_path):
    path = tmp_path / "raw.jsonl"
    path.write_text(json.dumps({"first": 0, "last": 9, "logs": []}) + '\n{"first": 10, "la')
    assert [item["first"] for item in read_raw(path)] == [0]


def test_missing_times_are_interpolated_and_cached(tmp_path):
    class Node:
        calls = 0

        def block_times(self, blocks):
            self.calls += 1
            return {block: 1000 + 2 * block for block in blocks}

    logs = [aave_log(blockNumber=hex(12_500), blockTimestamp=None), aave_log(index=1)]
    node, cache = Node(), tmp_path / "times.json"
    for _ in range(2):
        table = fill_times(to_rows(logs, decode_aave), node, cache)
        assert list(table["ts"]) == [26_000, 100]
    assert node.calls == 1


def test_partial_batch_asks_only_for_what_is_missing():
    node, asked = Rpc("", tries=2, wait=0), []

    def post(payload):
        asked.append([item["id"] for item in payload])
        reply = [{"id": item["id"], "result": {"timestamp": "0x5"}} for item in payload]
        if len(asked) == 1:
            reply[1] = {"id": payload[1]["id"], "error": {"message": "busy"}}
        return reply

    node._post = post
    assert node.block_times([1, 2, 3]) == {1: 5, 2: 5, 3: 5}
    assert asked == [[1, 2, 3], [2]]
