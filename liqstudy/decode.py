"""Turn raw liquidation logs into rows.

Aave v2 and v3:   LiquidationCall(collateral, debt, user, debtToCover,
                                  liquidatedCollateralAmount, liquidator, receiveAToken)
Compound v2:      LiquidateBorrow(liquidator, borrower, repayAmount,
                                  cTokenCollateral, seizeTokens)
"""

AAVE_TOPIC = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"
COMPOUND_TOPIC = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52"


def _words(data):
    body = data[2:]
    return [body[i : i + 64] for i in range(0, len(body), 64)]


def _row(log, token, amount):
    return {
        "block": int(log["blockNumber"], 16),
        "ts": int(log.get("blockTimestamp") or "0x0", 16),
        "token": token.lower(),
        "raw_amount": amount,
        "tx": log["transactionHash"],
        "log_index": int(log["logIndex"], 16),
    }


def decode_aave(log):
    words = _words(log["data"])
    if len(log["topics"]) != 4 or len(words) != 4:
        return None
    return _row(log, "0x" + log["topics"][1][-40:], int(words[1], 16))


def decode_compound(log):
    # No indexed arguments. Any contract can emit this event, so check the shape.
    words = _words(log["data"])
    if len(log["topics"]) != 1 or len(words) != 5:
        return None
    return _row(log, "0x" + words[3][-40:], int(words[4], 16))


def decode_text(hex_data):
    """Token symbol, stored as a string or, in older tokens, as bytes32."""
    body = hex_data[2:]
    if len(body) >= 192:
        length = int(body[64:128], 16)
        return bytes.fromhex(body[128 : 128 + 2 * length]).decode(errors="ignore")
    return bytes.fromhex(body[:64]).rstrip(b"\x00").decode(errors="ignore")
