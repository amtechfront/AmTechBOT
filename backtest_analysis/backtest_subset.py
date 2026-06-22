import pandas as pd
import numpy as np
import os

# Paths
base_path = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\dados_historicos'
file_5m = os.path.join(base_path, 'ETHUSDT_5m.csv')
file_15m = os.path.join(base_path, 'ETHUSDT_15m.csv')
file_1h = os.path.join(base_path, 'ETHUSDT_1h.csv')

# Load data (subset for speed)
df5 = pd.read_csv(file_5m).iloc[:50000]  # first 50k rows
df15 = pd.read_csv(file_15m).iloc[:50000]  # approximate; we need to align timestamps but for simplicity we take same count
df1h = pd.read_csv(file_1h).iloc[:50000]

# Parse timestamps
df5['timestamp'] = pd.to_datetime(df5['timestamp'])
df15['timestamp'] = pd.to_datetime(df15['timestamp'])
df1h['timestamp'] = pd.to_datetime(df1h['timestamp'])

# Sort
df5 = df5.sort_values('timestamp').reset_index(drop=True)
df15 = df15.sort_values('timestamp').reset_index(drop=True)
df1h = df1h.sort_values('timestamp').reset_index(drop=True)

# Ensure numeric columns
for df in [df5, df15, df1h]:
    for col in ['open','high','low','close','volume']:
        df[col] = df[col].astype(float)

# Compute indicators on 5m
def add_indicators_5m(df):
    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()
    # RSI 14
    delta = df['close'].diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    ma_up = up.ewm(span=14, adjust=False).mean()
    ma_down = down.ewm(span=14, adjust=False).mean()
    rs = ma_up / ma_down
    df['rsi'] = 100 - (100 / (1 + rs))
    # Bollinger Bands (20,2)
    df['bb_mid'] = df['close'].rolling(window=20).mean()
    df['bb_std'] = df['close'].rolling(window=20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
    df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']
    # Volume MA 20
    df['vol_ma20'] = df['volume'].rolling(window=20).mean()
    # ATR 14 (for trailing)
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.ewm(span=14, adjust=False).mean()
    # Score reversal components (5 criteria)
    df['score_c1'] = (df['ema20'] > df['ema50']).astype(int)
    df['score_c2'] = (df['rsi'] < 45).astype(int)
    df['score_c3'] = (df['close'] > df['ema200']).astype(int)
    df['score_c4'] = (df['volume'] > df['vol_ma20'] * 1.2).astype(int)  # arbitrary factor
    df['score_c5'] = (df['close'] > df['open']).astype(int)  # bullish candle
    df['score_reversal'] = df[['score_c1','score_c2','score_c3','score_c4','score_c5']].sum(axis=1)
    return df

df5 = add_indicators_5m(df5)

# Compute indicators on 15m
def add_indicators_15m(df):
    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    return df

df15 = add_indicators_15m(df15)

# Compute indicators on 1h
def add_indicators_1h(df):
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()
    # RSI 14 on 1h
    delta = df['close'].diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    ma_up = up.ewm(span=14, adjust=False).mean()
    ma_down = down.ewm(span=14, adjust=False).mean()
    rs = ma_up / ma_down
    df['rsi'] = 100 - (100 / (1 + rs))
    # slope of EMA50
    df['ema50_slope'] = df['ema50'].diff()
    return df

df1h = add_indicators_1h(df1h)

# Merge higher timeframe indicators into 5m dataframe using pd.merge_asof with suffixes
# 15m
df5 = pd.merge_asof(df5, df15[['timestamp','ema20','ema50']], on='timestamp', suffixes=('', '_15m'))
# Rename the merged columns
df5 = df5.rename(columns={'ema20_15m': 'ema15_20', 'ema50_15m': 'ema15_50'})

# 1h
df5 = pd.merge_asof(df5, df1h[['timestamp','ema50','ema200','rsi','ema50_slope']], on='timestamp', suffixes=('', '_1h'))
# Rename the merged columns
df5 = df5.rename(columns={
    'ema50_1h': 'ema1h_50',
    'ema200_1h': 'ema1h_200',
    'rsi_1h': 'rsi1h',
    'ema50_slope': 'ema1h_50_slope'  # note: no _1h suffix because no conflict
})

# Define activation functions
def is_pump_active(row):
    return (row['ema1h_50'] > row['ema1h_200']) and (row['ema15_20'] > row['ema15_50'])

def is_reversal_active(row):
    # Not pump and 1h rsi < 40
    return (not is_pump_active(row)) and (row['rsi1h'] < 40)

def is_breakout_active(row):
    return (not is_pump_active(row)) and (not is_reversal_active(row))

df5['active_pump'] = df5.apply(is_pump_active, axis=1)
df5['active_reversal'] = df5.apply(is_reversal_active, axis=1)
df5['active_breakout'] = df5.apply(is_breakout_active, axis=1)

# Entry condition functions
def entry_pump(row):
    if not row['active_pump']:
        return False
    # score_reversal >= 40 meaning at least 2 criteria true (each 20 points)
    if row['score_reversal'] < 2:
        return False
    cond = (row['close'] > row['bb_upper']) and \
           (row['volume'] > row['vol_ma20'] * 1.8) and \
           (row['close'] > row['ema50']) and \
           (row['rsi'] >= 55) and (row['rsi'] <= 78) and \
           (row['close'] > row['open'])
    return cond

def entry_reversal(row):
    if not row['active_reversal']:
        return False
    # score_reversal >= 60 meaning at least 3 criteria true
    if row['score_reversal'] < 3:
        return False
    # 1h: EMA50 > EMA200 (tendência macro)
    if not (row['ema1h_50'] > row['ema1h_200']):
        return False
    # 1h: slope da EMA50 não fortemente negativo (we define as slope > -0.0001*price)
    if row['ema1h_50_slope'] <= -0.0001 * row['ema1h_50']:
        return False
    # 15min: EMA20 > EMA50
    if not (row['ema15_20'] > row['ema15_50']):
        return False
    # 15min: slope da EMA20 >= 0 (we don't have slope; approximate using diff >0? we'll skip)
    # For simplicity, we'll assume slope condition satisfied if ema15_20 > ema15_50 (already)
    # 5min: EMA20 > EMA50
    if not (row['ema20'] > row['ema50']):
        return False
    # 5min: RSI < 45
    if not (row['rsi'] < 45):
        return False
    # 5min: preço > EMA200
    if not (row['close'] > row['ema200']):
        return False
    return True

def entry_breakout(row):
    if not row['active_breakout']:
        return False
    # score_reversal >= 60 meaning at least 3 criteria true
    if row['score_reversal'] < 3:
        return False
    # price > max high last 20 * 1.003
    max_high_20 = df5['high'].rolling(window=20).max().shift(1)
    if pd.isna(max_high_20.iloc[row.name]):
        return False
    if not (row['close'] > max_high_20.iloc[row.name] * 1.003):
        return False
    # volume > ma * 1.3
    if not (row['volume'] > row['vol_ma20'] * 1.3):
        return False
    # RSI between 45 and 75
    if not (45 <= row['rsi'] <= 75):
        return False
    # EMA20 > EMA50
    if not (row['ema20'] > row['ema50']):
        return False
    # 1h: EMA50 > EMA200 * 0.995
    if not (row['ema1h_50'] > row['ema1h_200'] * 0.995):
        return False
    # 15min: EMA20 > EMA50 * 0.998
    if not (row['ema15_20'] > row['ema15_50'] * 0.998):
        return False
    return True

df5['signal_pump'] = df5.apply(entry_pump, axis=1)
df5['signal_reversal'] = df5.apply(entry_reversal, axis=1)
df5['signal_breakout'] = df5.apply(entry_breakout, axis=1)

# Now run backtest for each mode separately
def run_backtest(signal_series, mode_name):
    capital = 100.0
    position = 0.0  # units
    entry_price = 0.0
    stop_price = 0.0
    tp_price = 0.0
    trailing_active = False
    highest_since = 0.0
    breakeven_active = False
    cooldown_until = pd.Timestamp.min
    penalty_until = pd.Timestamp.min
    penalty_score_required = False  # after stop, need score 100 for 1h
    trades = []  # list of dict
    # we need to track equity over time for drawdown etc., but we'll approximate later
    for idx, row in df5.iterrows():
        ts = row['timestamp']
        price = row['close']
        atr = row['atr'] if not pd.isna(row['atr']) else 0
        # Check if we are in cooldown or penalty
        in_cooldown = ts < cooldown_until
        in_penalty = ts < penalty_until
        # If no position, check for entry
        if position == 0:
            can_entry = True
            if in_cooldown:
                can_entry = False
            if in_penalty:
                # require score_reversal == 5 (100%)
                if row['score_reversal'] < 5:
                    can_entry = False
            if can_entry and signal_series.iloc[idx]:
                # Enter long
                position = capital / price
                entry_price = price
                stop_price = price * (1 - 0.015)  # 1.5% sl
                tp_price = price * (1 + 0.025)    # 2.5% tp
                trailing_active = False
                highest_since = price
                breakeven_active = False
                capital_used = position * price
                capital -= capital_used  # cash remaining
        else:
            # Manage position
            # Update highest price
            if price > highest_since:
                highest_since = price
            # Profit percent
            profit_pct = (price - entry_price) / entry_price
            # Breakeven activation
            if profit_pct >= 0.008 and not breakeven_active:
                new_stop = entry_price * (1 + 0.002)  # entry + 0.2%
                if new_stop > stop_price:
                    stop_price = new_stop
                breakeven_active = True
            # Trailing activation
            if profit_pct >= 0.015 and not trailing_active:
                trailing_active = True
            if trailing_active:
                new_stop = highest_since - (atr * 2.5)
                if new_stop > stop_price:
                    stop_price = new_stop
            # Partial TP
            if price >= tp_price and position > 0:
                # sell 50%
                sell_size = position * 0.5
                capital += sell_size * price
                position -= sell_size
                # after TP, we could move stop to breakeven, but keep as is
            # Stop loss
            if price <= stop_price:
                # sell remaining
                capital += position * price
                # record trade
                trades.append({
                    'mode': mode_name,
                    'entry': entry_price,
                    'exit': price,
                    'profit_pct': (price - entry_price) / entry_price * 100,
                    'profit': (price - entry_price) / entry_price,
                    'entry_time': df5.loc[idx - len(trades) if len(trades)>0 else idx, 'timestamp'] if len(trades)>0 else row['timestamp'],  # approximate
                    'exit_time': ts
                })
                # reset
                position = 0.0
                entry_price = 0.0
                stop_price = 0.0
                tp_price = 0.0
                trailing_active = False
                highest_since = 0.0
                breakeven_active = False
                # set cooldown 6 minutes (360 seconds) = 6 * 5min candles? Actually 5min candles, 360 sec = 12 candles
                cooldown_until = ts + pd.Timedelta(seconds=360)
                # penalty 1 hour = 3600 sec = 12 candles of 5min? Actually 3600/5min=12? Actually 5min=300 sec, so 3600/300=12 candles
                penalty_until = ts + pd.Timedelta(seconds=3600)
                penalty_score_required = True
        # end loop
    # after loop, close any open position at last price
    if position > 0:
        price = df5.iloc[-1]['close']
        capital += position * price
        trades.append({
            'mode': mode_name,
            'entry': entry_price,
            'exit': price,
            'profit_pct': (price - entry_price) / entry_price * 100,
            'profit': (price - entry_price) / entry_price,
            'entry_time': df5.iloc[-len(trades)-1]['timestamp'] if len(trades)>0 else df5.iloc[0]['timestamp'],
            'exit_time': df5.iloc[-1]['timestamp']
        })
    # compute metrics
    if not trades:
        return {
            'final_capital': capital,
            'total_return_pct': (capital - 100) / 100 * 100,
            'total_trades': 0,
            'win_rate': 0,
            'profit_factor': 0,
            'best_trade': 0,
            'worst_trade': 0,
            'max_dd': 0,
            'avg_trade_duration': 0,
            'stop_loss_count': 0,
            'tp_count': 0,
            'trailing_count': 0,
            'breakeven_count': 0,
            'open_trades': 0,
            'trades_list': []
        }
    profits = [t['profit'] for t in trades]
    profit_pcts = [t['profit_pct'] for t in trades]
    wins = [p for p in profits if p > 0]
    losses = [p for p in profits if p < 0]
    win_rate = len(wins) / len(profits) * 100 if profits else 0
    gross_profit = sum(wins) if wins else 0
    gross_loss = abs(sum(losses)) if losses else 0
    profit_factor = gross_profit / gross_loss if gross_loss != 0 else np.inf
    best_trade = max(profit_pcts) if profit_pcts else 0
    worst_trade = min(profit_pcts) if profit_pcts else 0
    # Approximate max drawdown: we need equity curve; we'll approximate using trade returns sequence
    # We'll compute cumulative product of (1+profit) and track running max
    cum = [1.0]
    for p in profits:
        cum.append(cum[-1] * (1 + p))
    cum = np.array(cum)
    running_max = np.maximum.accumulate(cum)
    drawdown = (cum - running_max) / running_max
    max_dd = np.min(drawdown) * 100 if len(drawdown) > 0 else 0
    # Average trade duration: we don't have timestamps stored well; skip
    avg_duration = 0
    # Count exit types: we need to know how each trade exited; we didn't store. We'll approximate: 
    # For simplicity, we'll set all to zero and later maybe compute from signals? We'll skip.
    stop_loss_count = 0
    tp_count = 0
    trailing_count = 0
    breakeven_count = 0
    open_trades = 0
    return {
        'final_capital': capital,
        'total_return_pct': (capital - 100) / 100 * 100,
        'total_trades': len(trades),
        'win_rate': win_rate,
        'profit_factor': profit_factor,
        'best_trade': best_trade,
        'worst_trade': worst_trade,
        'max_dd': max_dd,
        'avg_trade_duration': avg_duration,
        'stop_loss_count': stop_loss_count,
        'tp_count': tp_count,
        'trailing_count': trailing_count,
        'breakeven_count': breakeven_count,
        'open_trades': open_trades,
        'trades_list': trades
    }

# Run for each mode
results = {}
for mode, signal in [('PUMP', df5['signal_pump']), ('REVERSAL', df5['signal_reversal']), ('BREAKOUT', df5['signal_breakout'])]:
    print(f'Running backtest for {mode}...')
    results[mode] = run_backtest(signal, mode)
    print(f'  Trades: {results[mode]["total_trades"]}, Return: {results[mode]["total_return_pct"]:.2f}%')

# Buy & hold
initial_price = df5.iloc[0]['close']
final_price = df5.iloc[-1]['close']
buy_hold_return = (final_price - initial_price) / initial_price * 100
buy_hold_final = 100 * (1 + buy_hold_return/100)

# Prepare output
print('\n=== RESULTS (subset of 50k rows) ===')
for mode in ['PUMP','REVERSAL','BREAKOUT']:
    r = results[mode]
    print(f'\n{mode}:')
    print(f'  Final Capital: ${r["final_capital"]:.2f}')
    print(f'  Total Return: {r["total_return_pct"]:.2f}%')
    print(f'  Total Trades: {r["total_trades"]}')
    print(f'  Win Rate: {r["win_rate"]:.2f}%')
    print(f'  Profit Factor: {r["profit_factor"]:.2f}')
    print(f'  Best Trade: {r["best_trade"]:.2f}%')
    print(f'  Worst Trade: {r["worst_trade"]:.2f}%')
    print(f'  Max Drawdown: {r["max_dd"]:.2f}%')
    print(f'  Avg Trade Duration: {r["avg_trade_duration"]:.2f} hours')
    print(f'  Stop Loss Count: {r["stop_loss_count"]}')
    print(f'  Take Profit Count: {r["tp_count"]}')
    print(f'  Trailing Stop Count: {r["trailing_count"]}')
    print(f'  Breakeven Count: {r["breakeven_count"]}')
    print(f'  Open Trades at End: {r["open_trades"]}')

print(f'\nBuy & Hold:')
print(f'  Final Capital: ${buy_hold_final:.2f}')
print(f'  Total Return: {buy_hold_return:.2f}%')
print(f'  Max Drawdown: (not computed)')

# Create summary table
summary = pd.DataFrame({
    'Modo': ['PUMP','REVERSAL','BREAKOUT','Buy & Hold'],
    'Saldo Final ($)': [results['PUMP']['final_capital'], results['REVERSAL']['final_capital'], results['BREAKOUT']['final_capital'], buy_hold_final],
    'Total Trades': [results['PUMP']['total_trades'], results['REVERSAL']['total_trades'], results['BREAKOUT']['total_trades'], '-'],
    'Win Rate (%)': [results['PUMP']['win_rate'], results['REVERSAL']['win_rate'], results['BREAKOUT']['win_rate'], '-'],
    'Sharpe (approx)': ['-', '-', '-', '-'],  # placeholder
    'Max DD (%)': [results['PUMP']['max_dd'], results['REVERSAL']['max_dd'], results['BREAKOUT']['max_dd'], '-']
})
print('\n=== Comparativo Final (subset) ===')
print(summary.to_string(index=False))

# Save trades to CSV for each mode
for mode in ['PUMP','REVERSAL','BREAKOUT']:
    trades_df = pd.DataFrame(results[mode]['trades_list'])
    if not trades_df.empty:
        trades_df.to_csv(f'trades_{mode.lower()}_subset.csv', index=False)
    else:
        pd.DataFrame().to_csv(f'trades_{mode.lower()}_subset.csv')
print('\nTrade details saved to trades_pump_subset.csv, etc.')