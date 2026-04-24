from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from .config import DEFAULT_DB_PATH
from .metrics import compute_wallet_metrics, rank_wallets
from .storage import connect


@dataclass
class CopyTrade:
    whale: str
    condition_id: str
    outcome_index: int
    entry_ts: int
    entry_price: float
    exit_ts: int
    exit_price: float
    size: float
    pnl: float


@dataclass
class BacktestResult:
    train_window: tuple[int, int]
    test_window: tuple[int, int]
    whales: list[str]
    slippage_bps: int
    trades: list[CopyTrade] = field(default_factory=list)

    @property
    def total_pnl(self) -> float:
        return sum(t.pnl for t in self.trades)

    @property
    def win_rate(self) -> float:
        if not self.trades:
            return 0.0
        wins = sum(1 for t in self.trades if t.pnl > 0)
        return wins / len(self.trades)

    @property
    def avg_trade_pnl(self) -> float:
        return self.total_pnl / len(self.trades) if self.trades else 0.0

    def summary(self) -> dict:
        return {
            "train_window": self.train_window,
            "test_window": self.test_window,
            "whale_count": len(self.whales),
            "trade_count": len(self.trades),
            "total_pnl": round(self.total_pnl, 4),
            "avg_trade_pnl": round(self.avg_trade_pnl, 4),
            "win_rate": round(self.win_rate, 4),
            "slippage_bps": self.slippage_bps,
        }


def _load_trades(db_path: str, wallets: Iterable[str], start_ts: int, end_ts: int) -> list[dict]:
    wallets = list(wallets)
    if not wallets:
        return []
    placeholders = ",".join("?" * len(wallets))
    query = f"""
        SELECT wallet, condition_id, outcome_index, side, size, price, ts
        FROM trades
        WHERE wallet IN ({placeholders})
          AND ts >= ? AND ts <= ?
        ORDER BY ts
    """
    with connect(db_path) as conn:
        rows = conn.execute(query, (*wallets, start_ts, end_ts)).fetchall()
    return [dict(r) for r in rows]


def _simulate_follower(trades: list[dict], slippage_bps: int) -> list[CopyTrade]:
    slip = slippage_bps / 10_000.0
    books: dict[tuple[str, str, int], list[dict]] = defaultdict(list)
    closed: list[CopyTrade] = []
    for t in trades:
        key = (t["wallet"], t["condition_id"], t["outcome_index"])
        if t["side"] == "BUY":
            fill_price = min(1.0, t["price"] * (1 + slip))
            books[key].append({"size": t["size"], "price": fill_price, "ts": t["ts"]})
            continue
        remaining = t["size"]
        exit_price = max(0.0, t["price"] * (1 - slip))
        while remaining > 1e-9 and books[key]:
            lot = books[key][0]
            take = min(lot["size"], remaining)
            pnl = (exit_price - lot["price"]) * take
            closed.append(
                CopyTrade(
                    whale=t["wallet"],
                    condition_id=t["condition_id"],
                    outcome_index=t["outcome_index"],
                    entry_ts=lot["ts"],
                    entry_price=lot["price"],
                    exit_ts=t["ts"],
                    exit_price=exit_price,
                    size=take,
                    pnl=pnl,
                )
            )
            lot["size"] -= take
            remaining -= take
            if lot["size"] <= 1e-9:
                books[key].pop(0)
    return closed


def run_holdout_backtest(
    *,
    train_start: int,
    train_end: int,
    test_start: int,
    test_end: int,
    top_n: int = 25,
    min_closed_positions: int = 20,
    slippage_bps: int = 25,
    db_path: str = DEFAULT_DB_PATH,
) -> BacktestResult:
    assert train_end <= test_start, "train window must precede test window"

    train_metrics = compute_wallet_metrics(
        db_path=db_path, start_ts=train_start, end_ts=train_end
    )
    ranked = rank_wallets(train_metrics, min_closed=min_closed_positions)
    whales = [m.wallet for m in ranked[:top_n]]

    test_trades = _load_trades(db_path, whales, test_start, test_end)
    copy_trades = _simulate_follower(test_trades, slippage_bps)

    return BacktestResult(
        train_window=(train_start, train_end),
        test_window=(test_start, test_end),
        whales=whales,
        slippage_bps=slippage_bps,
        trades=copy_trades,
    )
