import os
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest

load_dotenv()

api_key    = os.environ.get("ALPACA_API_KEY", "")
secret_key = os.environ.get("ALPACA_SECRET_KEY", "")
base_url   = os.environ.get("ALPACA_BASE_URL", "")

print("---------------------------------------")
print("  Alpaca Paper Trading - Connection Test")
print("---------------------------------------")
print("API Key:   " + api_key[:6] + "..." + api_key[-4:])
print("Secret:    " + secret_key[:6] + "..." + secret_key[-4:])
print("Base URL:  " + base_url)
print()

trading = TradingClient(api_key, secret_key, paper=True)
account = trading.get_account()

print("Account ID:       " + str(account.id))
print("Status:           " + str(account.status))
print("Buying Power:     $" + f"{float(account.buying_power):,.2f}")
print("Cash:             $" + f"{float(account.cash):,.2f}")
print("Portfolio Value:  $" + f"{float(account.portfolio_value):,.2f}")
print("Paper Mode:       True")
print()

data  = StockHistoricalDataClient(api_key, secret_key)
req   = StockLatestQuoteRequest(symbol_or_symbols="GME")
quote = data.get_stock_latest_quote(req)["GME"]
ask   = float(quote.ask_price)
bid   = float(quote.bid_price)
mid   = (ask + bid) / 2

print("GME Ask:   $" + f"{ask:.4f}")
print("GME Bid:   $" + f"{bid:.4f}")
print("GME Mid:   $" + f"{mid:.4f}")
print()
print("Connection OK")
print("---------------------------------------")
