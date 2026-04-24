import argparse
import csv
import logging
import sys
from datetime import datetime, timezone

from .backtest import run_holdout_backtest
from .config import DEFAULT_DB_PATH
from .indexer import index_markets, index_wallet
from .metrics import compute_wallet_metrics, rank_wallets
from .storage import init_db


def _parse_ts(value: str) -> int:
    if value.isdigit():
        return int(value)
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _cmd_init(args: argparse.Namespace) -> int:
    init_db(args.db)
    print(f"initialized {args.db}")
    return 0


def _cmd_index_markets(args: argparse.Namespace) -> int:
    n = index_markets(db_path=args.db, max_pages=args.max_pages)
    print(f"upserted {n} markets")
    return 0


def _cmd_index_wallet(args: argparse.Namespace) -> int:
    total = 0
    for wallet in args.wallets:
        total += index_wallet(wallet, db_path=args.db)
    print(f"indexed {total} new trades across {len(args.wallets)} wallet(s)")
    return 0


def _cmd_rank(args: argparse.Namespace) -> int:
    start = _parse_ts(args.start) if args.start else None
    end = _parse_ts(args.end) if args.end else None
    metrics = compute_wallet_metrics(db_path=args.db, start_ts=start, end_ts=end)
    ranked = rank_wallets(metrics, min_closed=args.min_closed, min_markets=args.min_markets)[: args.top]
    writer = csv.DictWriter(sys.stdout, fieldnames=list(ranked[0].as_row().keys())) if ranked else None
    if not writer:
        print("no wallets met the filter criteria", file=sys.stderr)
        return 1
    writer.writeheader()
    for m in ranked:
        writer.writerow(m.as_row())
    return 0


def _cmd_backtest(args: argparse.Namespace) -> int:
    result = run_holdout_backtest(
        train_start=_parse_ts(args.train_start),
        train_end=_parse_ts(args.train_end),
        test_start=_parse_ts(args.test_start),
        test_end=_parse_ts(args.test_end),
        top_n=args.top,
        min_closed_positions=args.min_closed,
        slippage_bps=args.slippage_bps,
        db_path=args.db,
    )
    summary = result.summary()
    for k, v in summary.items():
        print(f"{k}: {v}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pmw", description="Polymarket whale research toolkit (Phase 1)")
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="Initialize SQLite schema")
    p.set_defaults(func=_cmd_init)

    p = sub.add_parser("index-markets", help="Pull market metadata")
    p.add_argument("--max-pages", type=int, default=20)
    p.set_defaults(func=_cmd_index_markets)

    p = sub.add_parser("index-wallet", help="Pull trade history for one or more wallets")
    p.add_argument("wallets", nargs="+")
    p.set_defaults(func=_cmd_index_wallet)

    p = sub.add_parser("rank", help="Rank indexed wallets over a time window")
    p.add_argument("--start", help="ISO timestamp or unix seconds")
    p.add_argument("--end", help="ISO timestamp or unix seconds")
    p.add_argument("--top", type=int, default=50)
    p.add_argument("--min-closed", type=int, default=20)
    p.add_argument("--min-markets", type=int, default=5)
    p.set_defaults(func=_cmd_rank)

    p = sub.add_parser("backtest", help="Time-split holdout backtest")
    p.add_argument("--train-start", required=True)
    p.add_argument("--train-end", required=True)
    p.add_argument("--test-start", required=True)
    p.add_argument("--test-end", required=True)
    p.add_argument("--top", type=int, default=25)
    p.add_argument("--min-closed", type=int, default=20)
    p.add_argument("--slippage-bps", type=int, default=25)
    p.set_defaults(func=_cmd_backtest)

    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
