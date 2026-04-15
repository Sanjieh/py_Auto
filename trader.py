"""
Alpaca Paper Trading Script
============================
Automated market-open trading strategy using Alpaca paper trading API.

Behavior:
  - At 08:29:30 AM ET, places a GTC limit BUY order at market price - 0.1%
  - At market open (09:30 AM ET), checks if BUY filled within 1-2s
  - If filled: places GTC limit SELL at +0.5% above the buy reference price
  - Monitors SELL for up to 30 hours
  - If SELL not filled in 30h: cancels and places immediate market SELL
  - Logs all trades to CSV

Security:
  - ALL testing in paper trading mode only (paper=True)
  - Credentials via .env file (ALPACA_API_KEY, ALPACA_SECRET_KEY)
  - .env must be gitignored

Usage:
  python trader.py                  # uses .env credentials
  python trader.py --symbol AAPL    # override symbol
  python trader.py --qty 2          # override quantity
"""

import os
import csv
import time
import logging
import argparse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import LimitOrderRequest, MarketOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce, OrderStatus
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest

# ── Config (edit top of file or use .env) ────────────────────────────────────
STOCKSYM = "GME"    # easily editable
QTY      = 1        # easily editable

BUY_OFFSET_PCT  = 0.001   # 0.1% below market
SELL_OFFSET_PCT = 0.005   # 0.5% above buy reference
FILL_CHECK_WAIT = 2       # seconds after open to check fill
MONITOR_HOURS   = 30      # hours to monitor SELL before forcing close
LOG_FILE        = "trades.csv"

ET = ZoneInfo("America/New_York")

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("trader.log"),
    ]
)
log = logging.getLogger(__name__)


# ── CSV trade log ─────────────────────────────────────────────────────────────
def log_trade(row: dict):
    fieldnames = [
        "Order Placed Date", "Stock Symbol", "Limit Buy Price",
        "Buy Filled Time", "Profit Stop Price", "Notes"
    ]
    file_exists = os.path.isfile(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)
    log.info(f"Trade logged to {LOG_FILE}")


# ── Credential loading ────────────────────────────────────────────────────────
def load_credentials() -> tuple[str, str]:
    load_dotenv()
    api_key    = os.environ.get("ALPACA_API_KEY", "").strip()
    secret_key = os.environ.get("ALPACA_SECRET_KEY", "").strip()
    if not api_key or not secret_key:
        raise RuntimeError(
            "ALPACA_API_KEY and ALPACA_SECRET_KEY must be set in .env"
        )
    return api_key, secret_key


# ── Alpaca connection + connection test ───────────────────────────────────────
def connect(api_key: str, secret_key: str) -> tuple[TradingClient, StockHistoricalDataClient]:
    log.info("Connecting to Alpaca paper trading account...")
    trading = TradingClient(api_key, secret_key, paper=True)
    data    = StockHistoricalDataClient(api_key, secret_key)

    # Connection test: fetch account info
    account = trading.get_account()
    log.info(
        f"Connected | account_id={account.id} "
        f"status={account.status} "
        f"buying_power=${float(account.buying_power):,.2f} "
        f"paper=True"
    )
    return trading, data


# ── Market price fetch ────────────────────────────────────────────────────────
def get_market_price(data: StockHistoricalDataClient, symbol: str) -> float:
    req      = StockLatestQuoteRequest(symbol_or_symbols=symbol)
    response = data.get_stock_latest_quote(req)
    quote    = response[symbol]
    # Use midpoint of ask/bid; fall back to ask or bid alone
    ask = float(quote.ask_price) if quote.ask_price else 0.0
    bid = float(quote.bid_price) if quote.bid_price else 0.0
    if ask > 0 and bid > 0:
        price = (ask + bid) / 2
    elif ask > 0:
        price = ask
    elif bid > 0:
        price = bid
    else:
        raise ValueError(f"Could not get valid quote for {symbol}: ask={ask} bid={bid}")
    log.info(f"Market price for {symbol}: ${price:.4f}  (ask=${ask:.4f} bid=${bid:.4f})")
    return price


# ── Order helpers ─────────────────────────────────────────────────────────────
def place_buy_order(trading: TradingClient, symbol: str, qty: int, limit_price: float) -> str:
    req = LimitOrderRequest(
        symbol=symbol,
        qty=qty,
        side=OrderSide.BUY,
        time_in_force=TimeInForce.GTC,
        limit_price=round(limit_price, 2),
    )
    order = trading.submit_order(req)
    log.info(f"BUY order placed | symbol={symbol} qty={qty} limit=${limit_price:.4f} id={order.id}")
    return str(order.id)


def place_sell_order(trading: TradingClient, symbol: str, qty: int, limit_price: float) -> str:
    req = LimitOrderRequest(
        symbol=symbol,
        qty=qty,
        side=OrderSide.SELL,
        time_in_force=TimeInForce.GTC,
        limit_price=round(limit_price, 2),
    )
    order = trading.submit_order(req)
    log.info(f"SELL order placed | symbol={symbol} qty={qty} limit=${limit_price:.4f} id={order.id}")
    return str(order.id)


def place_market_sell(trading: TradingClient, symbol: str, qty: int) -> str:
    req = MarketOrderRequest(
        symbol=symbol,
        qty=qty,
        side=OrderSide.SELL,
        time_in_force=TimeInForce.DAY,
    )
    order = trading.submit_order(req)
    log.warning(f"MARKET SELL placed (30h timeout) | symbol={symbol} qty={qty} id={order.id}")
    return str(order.id)


def cancel_order(trading: TradingClient, order_id: str):
    try:
        trading.cancel_order_by_id(order_id)
        log.info(f"Order {order_id} cancelled")
    except Exception as e:
        log.error(f"Failed to cancel order {order_id}: {e}")


def is_order_filled(trading: TradingClient, order_id: str) -> bool:
    try:
        order = trading.get_order_by_id(order_id)
        return order.status == OrderStatus.FILLED
    except Exception as e:
        log.warning(f"Error checking fill status for {order_id}: {e}")
    return False


def get_filled_price(trading: TradingClient, order_id: str) -> float:
    try:
        order = trading.get_order_by_id(order_id)
        if order.filled_avg_price:
            return float(order.filled_avg_price)
    except Exception:
        pass
    return 0.0


# ── Timing helpers ────────────────────────────────────────────────────────────
def wait_until(target: datetime):
    now   = datetime.now(ET)
    delta = (target - now).total_seconds()
    if delta > 0:
        log.info(f"Waiting {delta:.1f}s until {target.strftime('%H:%M:%S')} ET...")
        time.sleep(delta)


def today_at(hour: int, minute: int, second: int) -> datetime:
    now = datetime.now(ET)
    return now.replace(hour=hour, minute=minute, second=second, microsecond=0)


# ── Main trading logic ────────────────────────────────────────────────────────
def run(symbol: str, qty: int, trading: TradingClient, data: StockHistoricalDataClient):
    log.info(f"=== Starting session | symbol={symbol} qty={qty} ===")

    # ── Step 1: Wait until 08:29:30 ET ───────────────────────────────────────
    buy_time = today_at(8, 29, 30)
    wait_until(buy_time)

    # ── Step 2: Get market price and place BUY ────────────────────────────────
    ref_price   = get_market_price(data, symbol)
    buy_price   = ref_price * (1 - BUY_OFFSET_PCT)
    sell_target = ref_price * (1 + SELL_OFFSET_PCT)

    log.info(f"Reference price: ${ref_price:.4f}")
    log.info(f"BUY limit:       ${buy_price:.4f}  (-0.1%)")
    log.info(f"SELL target:     ${sell_target:.4f} (+0.5%)")

    placed_at = datetime.now(ET)
    buy_id    = place_buy_order(trading, symbol, qty, buy_price)

    trade_row = {
        "Order Placed Date": placed_at.strftime("%Y-%m-%d %H:%M:%S ET"),
        "Stock Symbol":      symbol,
        "Limit Buy Price":   f"{buy_price:.4f}",
        "Buy Filled Time":   "",
        "Profit Stop Price": f"{sell_target:.4f}",
        "Notes":             "Pending fill check",
    }

    # ── Step 3: Wait for market open (09:30 ET) then check fill ──────────────
    open_time = today_at(9, 30, 0)
    wait_until(open_time)
    time.sleep(FILL_CHECK_WAIT)

    if not is_order_filled(trading, buy_id):
        log.warning("BUY order not filled at open. Cancelling and exiting.")
        cancel_order(trading, buy_id)
        trade_row["Notes"] = "BUY not filled - cancelled"
        log_trade(trade_row)
        return

    # ── Step 4: BUY filled — place SELL ──────────────────────────────────────
    filled_at    = datetime.now(ET)
    filled_price = get_filled_price(trading, buy_id) or buy_price

    log.info(f"BUY filled at ${filled_price:.4f} at {filled_at.strftime('%H:%M:%S')}")
    trade_row["Buy Filled Time"] = filled_at.strftime("%Y-%m-%d %H:%M:%S ET")

    sell_id = place_sell_order(trading, symbol, qty, sell_target)

    # ── Step 5: Monitor SELL for up to 30 hours ───────────────────────────────
    deadline = filled_at + timedelta(hours=MONITOR_HOURS)
    log.info(f"Monitoring SELL order until {deadline.strftime('%Y-%m-%d %H:%M:%S')} ET")

    poll_interval = 30  # seconds
    while datetime.now(ET) < deadline:
        if is_order_filled(trading, sell_id):
            log.info("SELL order filled! Trade complete.")
            trade_row["Notes"] = f"SELL filled at ${sell_target:.4f}"
            log_trade(trade_row)
            return
        time.sleep(poll_interval)

    # ── Step 6: 30h timeout — cancel SELL, market sell ───────────────────────
    log.warning("30-hour window expired. Forcing market SELL.")
    cancel_order(trading, sell_id)
    time.sleep(1)
    place_market_sell(trading, symbol, qty)
    trade_row["Notes"] = "SELL timeout - market sell executed"
    log_trade(trade_row)


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Alpaca Paper Trading Script")
    parser.add_argument("--symbol", default=STOCKSYM, help="Stock ticker symbol")
    parser.add_argument("--qty",    default=QTY, type=int, help="Number of shares")
    args = parser.parse_args()

    print("\n" + "="*55)
    print("  ALPACA AUTOMATED TRADING SCRIPT")
    print("  MODE: PAPER TRADING ONLY")
    print(f"  Symbol: {args.symbol}  |  Qty: {args.qty}")
    print("="*55 + "\n")

    api_key, secret_key = load_credentials()
    trading, data       = connect(api_key, secret_key)
    run(symbol=args.symbol, qty=args.qty, trading=trading, data=data)
