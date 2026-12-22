"""Small JSON-RPC client for public Ethereum-style nodes."""

import json
import time
import urllib.error
import urllib.request

RANGE_WORDS = ("range", "too many", "exceed", "limit", "size", "more than", "response")
RATE_WORDS = ("rate limit", "request limit", "too many requests")


class RangeTooWide(Exception):
    """The node refused a query because it covers too many blocks or logs."""


class Rpc:
    def __init__(self, url, tries=6, wait=2.0):
        self.url, self.tries, self.wait = url, tries, wait

    def _post(self, payload):
        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "research-client"},
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as err:
            # Some nodes send the JSON-RPC error with an HTTP error status.
            try:
                body = json.loads(err.read())
            except ValueError:
                raise err from None
            if "error" not in body:
                raise err from None
            return body

    def call(self, method, params):
        last = None
        for attempt in range(self.tries):
            try:
                reply = self._post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            except (OSError, ValueError) as err:
                last = err
            else:
                if "error" not in reply:
                    return reply["result"]
                message = str(reply["error"]).lower()
                rate_limited = any(word in message for word in RATE_WORDS)
                if method == "eth_getLogs" and not rate_limited:
                    if any(word in message for word in RANGE_WORDS):
                        raise RangeTooWide(message[:200])
                last = RuntimeError(message[:200])
            if attempt + 1 < self.tries:
                time.sleep(self.wait * (attempt + 1))
        raise last

    def get_logs(self, first, last, topic, addresses=None):
        """Logs for blocks first..last, halving the range when the node refuses it."""
        query = {"fromBlock": hex(first), "toBlock": hex(last), "topics": [topic]}
        if addresses:
            query["address"] = addresses
        try:
            return self.call("eth_getLogs", [query])
        except RangeTooWide:
            if first == last:
                raise
            middle = (first + last) // 2
            return self.get_logs(first, middle, topic, addresses) + self.get_logs(
                middle + 1, last, topic, addresses
            )

    def block_number(self):
        return int(self.call("eth_blockNumber", []), 16)

    def block_times(self, blocks):
        """Unix times of many blocks, asked for in one request."""
        payload = [
            {"jsonrpc": "2.0", "id": block, "method": "eth_getBlockByNumber",
             "params": [hex(block), False]}
            for block in blocks
        ]
        times, problem = {}, ""
        for attempt in range(self.tries):
            try:
                reply = self._post([item for item in payload if item["id"] not in times])
            except (OSError, ValueError) as err:
                problem = err
            else:
                for item in reply if isinstance(reply, list) else [reply]:
                    if item.get("result"):
                        times[item["id"]] = int(item["result"]["timestamp"], 16)
                    else:
                        problem = item.get("error", "block not found")
            if len(times) == len(payload):
                return times
            if attempt + 1 < self.tries:
                time.sleep(self.wait * (attempt + 1))
        raise RuntimeError(f"{self.url}: {len(payload) - len(times)} block times missing: {problem}")
