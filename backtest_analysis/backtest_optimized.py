import pandas as pd
import numpy as np
import os

# Paths
base_path = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\dados_historicos'
file_5m = os.path.join(base_path, 'ETHUSDT_5m.csv')
file_15m = os.path.join(base_path, 'ETHUSDT_15m.csv')
file_1h = os.path.join(base_path, 'ETHUSDT_1h.csv')

# Load data (first 50000 rows)
df5 = pd.read_csv(file_5m).iloc[:50000].copy()
df15 = pd.read_csv(file_15m).iloc[:50000].copy()
df1h = pd.read_csv(file_1h).iloc[:50000].copy()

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
    delta = df['close'].diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    ma_up = up.ewm(span=14, adjust=False).mean()
    ma_down = down.ewm(span=14, adjust=False).mean()
    rs = ma_up / ma_down
    df['rsi'] = 100 - (100 / (1 + rs))
    df['bb_mid'] = df['close'].rolling(window=20).mean()
    df['bb_std'] = df['close'].rolling(window=20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
    df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']
    df['vol_ma20'] = df['volume'].rolling(window=20).mean()
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.ewm(span=14, adjust=False).mean()
    df['score_c1'] = (df['ema20'] > df['ema50']).astype(int)
    df['score_c2'] = (df['rsi'] < 45).astype(int)
    df['score_c3'] = (df['close'] > df['ema200']).astype(int)
    df['score_c4'] = (df['volume'] > df['vol_ma20'] * 1.2).astype(int)
    df['score_c5'] = (df['close'] > df['open']).astype(int)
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
    delta = df['close'].diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    ma_up = up.ewm(span=14, adjust=False).mean()
    ma_down = down.ewm(span=14, adjust=False).mean()
    rs = ma_up / ma_down
    df['rsi'] = 100 - (100 / (1 + rs))
    df['ema50_slope'] = df['ema50'].diff()
    return df

df1h = add_indicators_1h(df1h)

# Merge higher timeframe indicators into 5m dataframe
df5 = pd.merge_asof(df5, df15[['timestamp','ema20','ema50']], on='timestamp', suffixes=('', '_15m'))
df5 = df5.rename(columns={'ema20_15m': 'ema15_20', 'ema50_15m': 'ema15_50'})
df5 = pd.merge_asof(df5, df1h[['timestamp','ema50','ema200','rsi','ema50_slope']], on='timestamp', suffixes=('', '_1h'))
df5 = df5.rename(columns={
    'ema50_1h': 'ema1h_50',
    'ema200_1h': 'ema1h_200',
    'rsi_1h': 'rsi1h',
    'ema50_slope': 'ema1h_50_slope'
})

# Activation functions
def is_pump_active(r):
    return (r['ema1h_50'] > r['ema1h_200']) and (r['ema15_20'] > r['ema15_50'])

def is_reversal_active(r):
    return (not is_pump_active(r)) and (r['rsi1h'] < 50)

def is_breakout_active(r):
    return (not is_pump_active(r)) and (not is_reversal_active(r))

df5['active_pump'] = df5.apply(is_pump_active, axis=1)
df5['active_reversal'] = df5.apply(is_reversal_active, axis=1)
df5['active_breakout'] = df5.apply(is_breakout_active, axis=1)

# Entry functions with optimized parameters
def entry_pump(r):
    if not r['active_pump']:
        return False
    if r['score_reversal'] < 2:  # need at least 2 of 5 criteria
        return False
    return (r['close'] > r['bb_upper']) and \
           (r['volume'] > r['vol_ma20'] * 1.5) and \
           (r['close'] > r['ema50']) and \
           (50 <= r['rsi'] <= 75) and \
           (r['close'] > r['open'])

def entry_reversal(r):
    if not r['active_reversal']:
        return False
    if r['score_reversal'] < 2:
        return False
    if not (r['ema1h_50'] > r['ema1h_200']):
        return False
    if r['ema1h_50_slope'] <= -0.0001 * r['ema1h_50']:
        return False
    if not (r['ema15_20'] > r['ema15_50']):
        return False
    # slope EMA20 >=0 approximated by ema15_20 > ema15_50 (already)
    if not (r['ema20'] > r['ema50']):
        return False
    if not (r['rsi'] < 45):
        return False
    if not (r['close'] > r['ema200']):
        return False
    return True

def entry_breakout(r):
    if not r['active_breakout']:
        return False
    if r['score_reversal'] < 2:
        return False
    N = 15
    margin = 0.002
    max_high_N = df5['high'].rolling(window=N).max().shift(1)
    if pd.isna(max_high_N.iloc[r.name]):
        return False
    if not (r['close'] > max_high_N.iloc[r.name] * (1 + margin)):
        return False
    if not (r['volume'] > r['vol_ma20'] * 1.1):
        return False
    if not (45 <= r['rsi'] <= 75):
        return False
    if not (r['ema20'] > r['ema50']):
        return False
    if not (r['ema1h_50'] > r['ema1h_200'] * 0.995):
        return False
    if not (r['ema15_20'] > r['ema15_50'] * 0.998):
        return False
    return True

df5['signal_pump'] = df5.apply(entry_pump, axis=1)
df5['signal_reversal'] = df5.apply(entry_reversal, axis=1)
df5['signal_breakout'] = df5.apply(entry_breakout, axis=1)

# Backtest function
def run_backtest(signal_series, mode_name):
    capital = 100.0
    position = 0.0
    entry_price = 0.0
    stop_price = 0.0
    tp_price = 0.0
    trailing_active = False
    highest_since = 0.0
    breakeven_active = False
    cooldown_until = pd.Timestamp.min
    penalty_until = pd.Timestamp.min
    trades = []
    for idx, row in df5.iterrows():
        ts = row['timestamp']
        price = row['close']
        atr = row['atr'] if not pd.isna(row['atr']) else 0
        in_cooldown = ts < cooldown_until
        in_penalty = ts < penalty_until
        if position == 0:
            can_entry = True
            if in_cooldown:
                can_entry = False
            if in_penalty:
                if row['score_reversal'] < 5:
                    can_entry = False
            if can_entry and signal_series.iloc[idx]:
                position = capital / price
                entry_price = price
                stop_price = price * (1 - 0.015)
                tp_price = price * (1 + 0.025)
                trailing_active = False
                highest_since = price
                breakeven_active = False
                capital -= position * price
        else:
            if price > highest_since:
                highest_since = price
            profit_pct = (price - entry_price) / entry_price
            if profit_pct >= 0.008 and not breakeven_active:
                new_stop = entry_price * (1 + 0.002)
                if new_stop > stop_price:
                    stop_price = new_stop
                breakeven_active = True
            if profit_pct >= 0.015 and not trailing_active:
                trailing_active = True
            if trailing_active:
                new_stop = highest_since - (atr * 2.5)
                if new_stop > stop_price:
                    stop_price = new_stop
            if price >= tp_price and position > 0:
                sell_size = position * 0.5
                capital += sell_size * price
                position -= sell_size
            if price <= stop_price:
                capital += position * price
                trades.append({
                    'mode': mode_name,
                    'entry': entry_price,
                    'exit': price,
                    'profit_pct': (price - entry_price) / entry_price * 100,
                    'profit': (price - entry_price) / entry_price,
                    'entry_time': df5.loc[idx - len(trades) if len(trades)>0 else idx, 'timestamp'] if len(trades)>0 else row['timestamp'],
                    'exit_time': ts
                })
                position = 0.0
                entry_price = 0.0
                stop_price = 0.0
                tp_price = 0.0
                trailing_active = False
                highest_since = 0.0
                breakeven_active = False
                cooldown_until = ts + pd.Timedelta(seconds=360)
                penalty_until = ts + pd.Timedelta(seconds=3600)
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
    cum = [1.0]
    for p in profits:
        cum.append(cum[-1] * (1 + p))
    cum = np.array(cum)
    running_max = np.maximum.accumulate(cum)
    drawdown = (cum - running_max) / running_max
    max_dd = np.min(drawdown) * 100 if len(drawdown) > 0 else 0
    return {
        'final_capital': capital,
        'total_return_pct': (capital - 100) / 100 * 100,
        'total_trades': len(trades),
        'win_rate': win_rate,
        'profit_factor': profit_factor,
        'best_trade': best_trade,
        'worst_trade': worst_trade,
        'max_dd': max_dd,
        'avg_trade_duration': 0,
        'stop_loss_count': 0,
        'tp_count': 0,
        'trailing_count': 0,
        'breakeven_count': 0,
        'open_trades': 0,
        'trades_list': trades
    }

# Run backtests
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

print('\n=== RESULTS (OPTIMIZED PARAMS) ===')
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
    print(f'  Stop Loss Count: {r["stop_loss_count"]}')
    print(f'  Take Profit Count: {r["tp_count"]}')
    print(f'  Trailing Stop Count: {r["trailing_count"]}')
    print(f'  Breakeven Count: {r["breakeven_count"]}')
    print(f'  Open Trades at End: {r["open_trades"]}')

print(f'\nBuy & Hold:')
print(f'  Final Capital: ${buy_hold_final:.2f}')
print(f'  Total Return: {buy_hold_return:.2f}%')

# Summary table
summary = pd.DataFrame({
    'Modo': ['PUMP','REVERSAL','BREAKOUT','Buy & Hold'],
    'Saldo Final ($)': [results['PUMP']['final_capital'], results['REVERSAL']['final_capital'], results['BREAKOUT']['final_capital'], buy_hold_final],
    'Total Trades': [results['PUMP']['total_trades'], results['REVERSAL']['total_trades'], results['BREAKOUT']['total_trades'], '-'],
    'Win Rate (%)': [results['PUMP']['win_rate'], results['REVERSAL']['win_rate'], results['BREAKOUT']['win_rate'], '-'],
    'Sharpe (approx)': ['-', '-', '-', '-'],
    'Max DD (%)': [results['PUMP']['max_dd'], results['REVERSAL']['max_dd'], results['BREAKOUT']['max_dd'], '-']
})
print('\n=== Comparativo Final (OTIMIZADO) ===')
print(summary.to_string(index=False))

# Save trades CSV
for mode in ['PUMP','REVERSAL','BREAKOUT']:
    trades_df = pd.DataFrame(results[mode]['trades_list'])
    if not trades_df.empty:
        trades_df.to_csv(f'trades_{mode.lower()}_optimized.csv', index=False)
    else:
        pd.DataFrame().to_csv(f'trades_{mode.lower()}_optimized.csv')
print('\nTrade details saved to trades_pump_optimized.csv, etc.')

# Activation counts
pump_active = df5['active_pump'].sum()
rev_active = df5['active_reversal'].sum()
bre_active = df5['active_breakout'].sum
total_rows = len(df5)
print(f'\n=== Ativação dos modos (candles) ===')
print(f'PUMP ativo: {pump_active} candles ({pump_active/total_rows*100:.2f}%)')
print(f'REVERSAL ativo: {rev_active} candles ({rev_active/total_rows*100:.2f}%)')
print(f'BREAKOUT ativo: {bre_active} candles ({bre_active/total_rows*100:.2f}%)')
print(f'PUMP gerou trades? {"Sim" if results["PUMP"]["total_trades"]>0 else "Não"}')
print(f'REVERSAL gerou trades? {"Sim" if results["REVERSAL"]["total_trades"]>0 else "Não"}')
print(f'BREAKOUT gerou trades? {"Sim" if results["BREAKOUT"]["total_trades"]>0 else "Não"}')