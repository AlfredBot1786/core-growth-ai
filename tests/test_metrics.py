import os
import sqlite3
import tempfile

import pytest

from polymarket.metrics import (
    PRIOR_LOSSES,
    PRIOR_WINS,
    _fifo_match,
    compute_wallet_metrics,
    rank_wallets,
)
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


def test_fifo_matches_earliest_lots_first():
    trades = [
        _trade("w1", "m1", 0, "BUY", 10, 0.40, 100, "a"),
        _trade("w1", "m1", 0, "BUY", 10, 0.50, 200, "b"),
        _trade("w1", "m1", 0, "SELL", 15, 0.70, 300, "c"),
    ]
    closed = _fifo_match(trades)
    assert len(closed) == 2
    assert closed[0].size == 10
    assert closed[0].entry_price == 0.40
    assert closed[1].size == 5
    assert closed[1].entry_price == 0.50
    total_pnl = sum(p.pnl for p in closed)
    assert total_pnl == pytest.approx((0.70 - 0.40) * 10 + (0.70 - 0.50) * 5)


def test_fifo_ignores_sell_with_no_inventory():
    trades = [_trade("w1", "m1", 0, "SELL", 10, 0.5, 100, "a")]
    assert _fifo_match(trades) == []


def test_fifo_separates_outcome_indices():
    trades = [
        _trade("w1", "m1", 0, "BUY", 10, 0.40, 100, "a"),
        _trade("w1", "m1", 1, "SELL", 10, 0.80, 200, "b"),
    ]
    assert _fifo_match(trades) == []


def test_shrunk_win_rate_pulls_small_samples_toward_prior(tmp_db):
    with sqlite3.connect(tmp_db) as conn:
        conn.row_factory = sqlite3.Row
        buys = [
            _trade("w1", f"m{i}", 0, "BUY", 10, 0.40, 100 + i * 10, f"b{i}")
            for i in range(25)
        ]
        sells = [
            _trade("w1", f"m{i}", 0, "SELL", 10, 0.60, 200 + i * 10, f"s{i}")
            for i in range(25)
        ]
        insert_trades(conn, buys + sells)
        conn.commit()
    metrics = compute_wallet_metrics(db_path=tmp_db, min_trades=1)
    assert len(metrics) == 1
    m = metrics[0]
    assert m.closed_positions == 25
    assert m.wins == 25
    assert m.raw_win_rate == 1.0
    expected = (25 + PRIOR_WINS) / (25 + PRIOR_WINS + PRIOR_LOSSES)
    assert m.shrunk_win_rate == pytest.approx(expected)
    assert m.shrunk_win_rate < m.raw_win_rate


def test_rank_wallets_filters_by_min_thresholds():
    from polymarket.metrics import WalletMetrics

    light = WalletMetrics(wallet="light", closed_positions=5, wins=5, markets={"m1"})
    heavy = WalletMetrics(
        wallet="heavy",
        closed_positions=50,
        wins=30,
        markets={f"m{i}" for i in range(10)},
    )
    ranked = rank_wallets([light, heavy], min_closed=20, min_markets=5)
    assert [m.wallet for m in ranked] == ["heavy"]
