import os
import sqlite3
import tempfile

import pytest

from polymarket.backtest import _simulate_follower, run_holdout_backtest
from polymarket.storage import init_db, insert_trades


@pytest.fixture
def tmp_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    init_db(path)
    yield path
    os.unlink(path)


def _trade(wallet, cid, idx, side, size, price, ts, tid):
    return {
        "trade_id": tid,
        "wallet": wallet,
        "condition_id": cid,
        "outcome_index": idx,
        "side": side,
        "size": size,
        "price": price,
        "ts": ts,
        "tx_hash": None,
        "raw_json": "{}",
    }


def test_simulate_follower_applies_slippage_both_sides():
    trades = [
        _trade("w1", "m1", 0, "BUY", 10, 0.50, 100, "a"),
        _trade("w1", "m1", 0, "SELL", 10, 0.60, 200, "b"),
    ]
    result = _simulate_follower(trades, slippage_bps=100)
    assert len(result) == 1
    ct = result[0]
    assert ct.entry_price == pytest.approx(0.50 * 1.01)
    assert ct.exit_price == pytest.approx(0.60 * 0.99)
    expected_pnl = (0.60 * 0.99 - 0.50 * 1.01) * 10
    assert ct.pnl == pytest.approx(expected_pnl)


def test_holdout_backtest_uses_train_period_to_pick_whales(tmp_db):
    with sqlite3.connect(tmp_db) as conn:
        conn.row_factory = sqlite3.Row
        good_train = [
            _trade("winner", f"t{i}", 0, "BUY", 10, 0.40, 1_000 + i, f"wb{i}")
            for i in range(30)
        ] + [
            _trade("winner", f"t{i}", 0, "SELL", 10, 0.70, 1_500 + i, f"ws{i}")
            for i in range(30)
        ]
        bad_train = [
            _trade("loser", f"t{i}", 0, "BUY", 10, 0.60, 1_000 + i, f"lb{i}")
            for i in range(30)
        ] + [
            _trade("loser", f"t{i}", 0, "SELL", 10, 0.30, 1_500 + i, f"ls{i}")
            for i in range(30)
        ]
        winner_test = [
            _trade("winner", "u1", 0, "BUY", 10, 0.50, 10_000, "wtb"),
            _trade("winner", "u1", 0, "SELL", 10, 0.80, 10_500, "wts"),
        ]
        loser_test = [
            _trade("loser", "u2", 0, "BUY", 10, 0.50, 10_000, "ltb"),
            _trade("loser", "u2", 0, "SELL", 10, 0.20, 10_500, "lts"),
        ]
        insert_trades(conn, good_train + bad_train + winner_test + loser_test)
        conn.commit()

    result = run_holdout_backtest(
        train_start=1_000,
        train_end=5_000,
        test_start=9_000,
        test_end=11_000,
        top_n=1,
        min_closed_positions=20,
        slippage_bps=0,
        db_path=tmp_db,
    )
    assert result.whales == ["winner"]
    assert len(result.trades) == 1
    assert result.trades[0].pnl == pytest.approx((0.80 - 0.50) * 10)
    assert result.total_pnl > 0
