import numpy as np
import pandas as pd
import pytest

from liqstudy.study import (
    HEDGE_COST, HOLD, TOKEN_COST, candidates, clustered_t, daily_beta, pressure, run, track, trades,
)

HOURS = pd.date_range("2024-01-01", periods=24 * 100, freq="h")


def flat_prices(close=10.0):
    return pd.DataFrame({"close": close, "turnover": 1000.0}, index=HOURS)


def unhedged(prices):
    return track(prices, pd.Series(0.0, index=HOURS.normalize().unique()))


def jump(at):
    """Price doubles in hour `at` and stays there."""
    prices = flat_prices()
    prices.iloc[at:, 0] = 20.0
    return prices


@pytest.mark.parametrize("offset, caught", [(0, False), (1, False), (2, True), (HOLD + 1, True), (HOLD + 2, False)])
def test_trade_earns_only_moves_after_entry(offset, caught):
    hour = 1000
    [(_, ret)] = trades([hour], unhedged(jump(hour + offset)), np.zeros(len(HOURS)))
    assert ret == pytest.approx((1.0 if caught else 0.0) - TOKEN_COST)


def test_btc_hedge_cancels_a_shared_move():
    hour, prices = 1000, jump(1010)
    token = track(prices, pd.Series(1.0, index=HOURS.normalize().unique()))
    [(_, ret)] = trades([hour], token, token["total"])
    assert ret == pytest.approx(-TOKEN_COST - HEDGE_COST)


def test_one_trade_per_day():
    found = trades([1000, 1001, 1030], unhedged(flat_prices()), np.zeros(len(HOURS)))
    assert len(found) == 2


def test_pressure_ignores_current_and_future_turnover():
    prices = flat_prices()
    liquidated = np.zeros(len(HOURS))
    liquidated[1000] = 5.0
    before = pressure(liquidated, prices)[1000]
    prices.iloc[1000:, 1] = 1e9
    assert before == pytest.approx(5.0 * 10.0 / 1000.0)
    assert pressure(liquidated, prices)[1000] == before


def test_beta_ignores_the_day_it_is_used_on():
    rng = np.random.default_rng(0)
    btc = pd.Series(np.exp(np.cumsum(rng.normal(0, 0.01, len(HOURS)))), index=HOURS)
    token = btc**2
    day = HOURS[0] + pd.Timedelta(days=80)
    before = daily_beta(token, btc)[day]
    token[token.index >= day] *= 5
    assert before == pytest.approx(2.0, abs=0.1)
    assert daily_beta(token, btc)[day] == before


def test_clustered_t_does_not_reward_copies_of_one_day():
    rng = np.random.default_rng(1)
    days = pd.date_range("2024-01-01", periods=50)
    one = pd.DataFrame({"day": days, "ret": rng.normal(0.01, 0.03, 50)})
    ten = pd.concat([one] * 10)
    assert clustered_t(ten) == pytest.approx(clustered_t(one))


def test_placebo_moves_triggers_but_keeps_their_number():
    item = unhedged(flat_prices()) | {"triggers": np.array([500, 900])}
    table = run({"AAA": item}, np.zeros(len(HOURS)), np.random.default_rng(3))
    real = run({"AAA": item}, np.zeros(len(HOURS)))
    assert len(real) == 2 and set(table["day"]) != set(real["day"])


def test_unusable_tokens_are_left_out():
    events = pd.DataFrame({"symbol": ["WETH", "WBTC", "USDC", "SUSDE", "STRK", "LINK", "BAD NAME", None]})
    assert candidates(events) == ["LINK"]
