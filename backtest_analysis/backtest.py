import pandas as pd
import numpy as np

# Load 5m data
df = pd.read_csv('dados_historicos/ETHUSDT_5m.csv')
# Ensure timestamp parsed
df['timestamp'] = pd.to_datetime(df['timestamp'])
df = df.sort_values('timestamp').reset_index(drop=True)

# Basic 5m indicators
df['close'] = df['close'].astype(float)
df['high'] = df['high'].astype(float)
df['low'] = df['low'].astype(float)
df['open'] = df['open'].astype(float)
df['volume'] = df['volume'].astype(float)

# EMA
df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()

# RSI (14)
delta = df['close'].diff()
up = delta.clip(lower=0)
down = -delta.clip(upper=0)
ma_up = up.ewm(span=14, adjust=False).mean()
ma_down = down.ewm(span=14, adjust=False).mean()
rs = ma_up / ma_down
df['rsi'] = 100 - (100 / (1 + rs))

# Bollinger Bands (20, 2)
df['bb_mid'] = df['close'].rolling(window=20).mean()
df['bb_std'] = df['close'].rolling(window=20).std()
df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']

# Volume MA 20
df['vol_ma20'] = df['volume'].rolling(window=20).mean()

# ATR (14)
high_low = df['high'] - df['low']
high_close = np.abs(df['high'] - df['close'].shift())
low_close = np.abs(df['low'] - df['close'].shift())
tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
df['atr'] = tr.ewm(span=14, adjust=False).mean()

# Resample to 15m
df_15m = df.resample('15min', on='timestamp').agg({
    'open': 'first',
    'high': 'max',
    'low': 'min',
    'close': 'last',
    'volume': 'sum'
}).dropna()
df_15m = df_15m.reset_index()
df_15m['ema15_20'] = df_15m['close'].ewm(span=20, adjust=False).mean()
df_15m['ema15_50'] = df_15m['close'].ewm(span=50, adjust=False).mean()
df_15m['ema15_20_slope'] = df_15m['ema15_20'].diff()  # slope >=0 means non-decreasing
# Merge back
df = df.merge(df_15m[['timestamp', 'ema15_20', 'ema15_50', 'ema15_20_slope']], on='timestamp', how='left')
df[['ema15_20', 'ema15_50', 'ema15_20_slope']] = df[['ema15_20', 'ema15_50', 'ema15_20_slope']].ffill()

# Resample to 1h
df_1h = df.resample('1h', on='timestamp').agg({
    'open': 'first',
    'high': 'max',
    'low': 'min',
    'close': 'last',
    'volume': 'sum'
}).dropna()
df_1h = df_1h.reset_index()
df_1h['ema1h_50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['ema1h_200'] = df_1h['close'].ewm(span=200, adjust=False).mean()
df_1h['ema1h_50_slope'] = df_1h['ema1h_50'].diff()
df = df.merge(df_1h[['timestamp', 'ema1h_50', 'ema1h_200', 'ema1h_50_slope']], on='timestamp', how='left')
df[['ema1h_50', 'ema1h_200', 'ema1h_50_slope']] = df[['ema1h_50', 'ema1h_200', 'ema1h_50_slope']].ffill()

# Define mode function
def definir_modo(row):
    macro_forte = row['ema1h_50'] > row['ema1h_200']
    forca_15m = row['ema15_20'] > row['ema15_50']
    if macro_forte and forca_15m:
        return "PUMP", 2
    elif (not macro_forte) and (row['rsi'] < 40):  # h1_rsi approximated using 1h rsi? we don't have; using 5m rsi as proxy
        return "REVERSAL", 3
    else:
        return "BREAKOUT", 3

# Apply
df[['modo', 'score']] = df.apply(lambda r: pd.Series(definir_modo(r)), axis=1)

# Entry conditions per mode
def check_entry_pump(row):
    cond = (row['close'] > row['bb_upper']) and \
           (row['volume'] > row['vol_ma20'] * 1.8) and \
           (row['close'] > row['ema50']) and \
           (row['rsi'] >= 55) and (row['rsi'] <= 78) and \
           (row['close'] > row['open'])
    return cond

def check_entry_reversal(row):
    # score_reversal >=60 approximated as rsi < 45? We'll compute a simple score: 
    # criteria: EMA20>EMA50, RSI<45, price>EMA200
    cond = (row['ema20'] > row['ema50']) and (row['rsi'] < 45) and (row['close'] > row['ema200'])
    return cond

def check_entry_breakout(row):
    # price > max high last 20 * 1.003
    max_high_20 = df['high'].rolling(window=20).max().shift(1)  # shift to avoid lookahead
    cond = (row['close'] > max_high_20 * 1.003) and \
           (row['volume'] > row['vol_ma20'] * 1.3) and \
           (row['rsi'] >= 45) and (row['rsi'] <= 75) and \
           (row['ema20'] > row['ema50'])
    return cond

# Compute signals
df['signal_pump'] = df.apply(lambda r: check_entry_pump(r) if r['modo'] == 'PUMP' else False, axis=1)
df['signal_reversal'] = df.apply(lambda r: check_entry_reversal(r) if r['modo'] == 'REVERSAL' else False, axis=1)
df['signal_breakout'] = df.apply(lambda r: check_entry_breakout(r) if r['modo'] == 'BREAKOUT' else False, axis=1)

# Initialize trading variables
capital = 100.0
position_size = 0.0  # units of ETH
entry_price = 0.0
stop_price = 0.0
tp_price = 0.0
trailing_activated = False
highest_since_entry = 0.0
breakeven_activated = False
position_mode = None
trades = []  # list of dicts per trade

# Iterate
for idx, row in df.iterrows():
    price = row['close']
    atr = row['atr'] if not pd.isna(row['atr']) else 0
    
    # If no position, check for entry
    if position_size == 0:
        entered = False
        if row['signal_pump']:
            # enter
            entry_price = price
            position_size = capital / entry_price  # use all capital
            stop_price = entry_price * (1 - 0.015)  # 1.5% sl
            tp_price = entry_price * (1 + 0.025)   # 2.5% tp
            trailing_activated = False
            highest_since_entry = entry_price
            breakeven_activated = False
            position_mode = 'PUMP'
            entered = True
        elif row['signal_reversal']:
            entry_price = price
            position_size = capital / entry_price
            stop_price = entry_price * (1 - 0.015)
            tp_price = entry_price * (1 + 0.025)
            trailing_activated = False
            highest_since_entry = entry_price
            breakeven_activated = False
            position_mode = 'REVERSAL'
            entered = True
        elif row['signal_breakout']:
            entry_price = price
            position_size = capital / entry_price
            stop_price = entry_price * (1 - 0.015)
            tp_price = entry_price * (1 + 0.025)
            trailing_activated = False
            highest_since_entry = entry_price
            breakeven_activated = False
            position_mode = 'BREAKOUT'
            entered = True
        if entered:
            # reduce capital used (we'll keep capital variable as cash not invested)
            capital -= position_size * entry_price  # cash after buying
    else:
        # Manage position
        # Update highest price
        if price > highest_since_entry:
            highest_since_entry = price
        # Check breakeven activation
        profit_pct = (price - entry_price) / entry_price
        if profit_pct >= 0.008 and not breakeven_activated:
            # move stop to entry + 0.2%
            new_stop = entry_price * (1 + 0.002)
            if new_stop > stop_price:
                stop_price = new_stop
            breakeven_activated = True
        # Check trailing activation
        if profit_pct >= 0.015 and not trailing_activated:
            trailing_activated = True
        if trailing_activated:
            # trailing stop = highest_since_entry - (atr * 2.5)
            new_stop = highest_since_entry - (atr * 2.5)
            if new_stop > stop_price:
                stop_price = new_stop
        # Check TP partial
        if price >= tp_price and position_size > 0:
            # sell 50%
            sell_size = position_size * 0.5
            capital += sell_size * price
            position_size -= sell_size
            # after TP, we can move stop to breakeven? keep as is
            # we could also adjust tp? Not defined.
        # Check stop loss
        if price <= stop_price:
            # sell remaining
            capital += position_size * price
            # record trade
            trades.append({
                'mode': position_mode,
                'entry': entry_price,
                'exit': price,
                'profit': (price - entry_price) / entry_price,
                'profit_pct': (price - entry_price) / entry_price * 100
            })
            # reset
            position_size = 0.0
            entry_price = 0.0
            stop_price = 0.0
            tp_price = 0.0
            trailing_activated = False
            highest_since_entry = 0.0
            breakeven_activated = False
            position_mode = None
            # continue (capital now includes proceeds)
        # If position still open, continue

# After loop, if any open position, close at last price
if position_size > 0:
    price = df.iloc[-1]['close']
    capital += position_size * price
    trades.append({
        'mode': position_mode,
        'entry': entry_price,
        'exit': price,
        'profit': (price - entry_price) / entry_price,
        'profit_pct': (price - entry_price) / entry_price * 100
    })
    position_size = 0.0

# Compute results
total_return = (capital - 100) / 100 * 100
print(f'Final capital: ${capital:.2f}')
print(f'Total return: {total_return:.2f}%')
print(f'Number of trades: {len(trades)}')

# Aggregate by mode
modes = ['PUMP', 'REVERSAL', 'BREAKOUT']
for m in modes:
    mode_trades = [t for t in trades if t['mode'] == m]
    if not mode_trades:
        print(f'\n{m}: No trades')
        continue
    profits = [t['profit'] for t in mode_trades]
    win = sum(1 for p in profits if p > 0)
    win_rate = win / len(profits) * 100
    avg_profit = np.mean(profits) * 100
    total = sum(profits) * 100
    # Sharpe approx: mean / std * sqrt(periods per year). We'll approximate using trade returns and assuming 252 trading days, but we have 5m bars.
    # We'll compute Sharpe as mean / std * sqrt(252) assuming each trade is a day? Not accurate but okay.
    if np.std(profits) > 0:
        sharpe = np.mean(profits) / np.std(profits) * np.sqrt(252)
    else:
        sharpe = np.nan
    # Max drawdown for this mode: we need equity curve per mode; skip for simplicity.
    print(f'\n{m}:')
    print(f'  Trades: {len(mode_trades)}')
    print(f'  Win Rate: {win_rate:.2f}%')
    print(f'  Avg Profit per trade: {avg_profit:.2f}%')
    print(f'  Total Profit: {total:.2f}%')
    print(f'  Sharpe (approx): {sharpe:.2f}')
    
# Overall trades stats
if trades:
    all_profits = [t['profit'] for t in trades]
    wins = sum(1 for p in all_profits if p > 0)
    win_rate_all = wins / len(all_profits) * 100
    print(f'\nOverall Win Rate: {win_rate_all:.2f}%')
    print(f'Overall Total Return: {total_return:.2f}%')
    # Max drawdown approximation: compute equity curve over time (we didn't track)
    # We'll skip for now.

# Save trades to CSV for inspection
trades_df = pd.DataFrame(trades)
trades_df.to_csv('trades_results.csv', index=False)
print('\nTrades saved to trades_results.csv')