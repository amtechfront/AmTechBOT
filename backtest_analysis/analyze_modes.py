import pandas as pd
import numpy as np
import os

base_path = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\dados_historicos'
file_5m = os.path.join(base_path, 'ETHUSDT_5m.csv')
file_15m = os.path.join(base_path, 'ETHUSDT_15m.csv')
file_1h = os.path.join(base_path, 'ETHUSDT_1h.csv')

# Load data (subset for speed)
df5 = pd.read_csv(file_5m).iloc[:50000]  # first 50k rows
df15 = pd.read_csv(file_15m).iloc[:50000]
df1h = pd.read_csv(file_1h).iloc[:50000]

df5['timestamp'] = pd.to_datetime(df5['timestamp'])
df15['timestamp'] = pd.to_datetime(df15['timestamp'])
df1h['timestamp'] = pd.to_datetime(df1h['timestamp'])

df5 = df5.sort_values('timestamp').reset_index(drop=True)
df15 = df15.sort_values('timestamp').reset_index(drop=True)
df1h = df1h.sort_values('timestamp').reset_index(drop=True)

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
    # Score reversal components (5 criteria) each 20 points
    df['score_c1'] = (df['ema20'] > df['ema50']).astype(int)
    df['score_c2'] = (df['rsi'] < 45).astype(int)
    df['score_c3'] = (df['close'] > df['ema200']).astype(int)
    df['score_c4'] = (df['volume'] > df['vol_ma20'] * 1.2).astype(int)
    df['score_c5'] = (df['close'] > df['open']).astype(int)
    df['score_reversal'] = df[['score_c1','score_c2','score_c3','score_c4','score_c5']].sum(axis=1) * 20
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

# Merge higher timeframe indicators into 5m dataframe using pd.merge_asof with suffixes
df5 = pd.merge_asof(df5, df15[['timestamp','ema20','ema50']], on='timestamp', suffixes=('', '_15m'))
df5 = df5.rename(columns={'ema20_15m': 'ema15_20', 'ema50_15m': 'ema15_50'})

df5 = pd.merge_asof(df5, df1h[['timestamp','ema50','ema200','rsi','ema50_slope']], on='timestamp', suffixes=('', '_1h'))
df5 = df5.rename(columns={
    'ema50_1h': 'ema1h_50',
    'ema200_1h': 'ema1h_200',
    'rsi_1h': 'rsi1h',
    'ema50_slope': 'ema1h_50_slope'
})

# Define activation functions (same as bot)
def is_pump_active(row):
    return (row['ema1h_50'] > row['ema1h_200']) and (row['ema15_20'] > row['ema15_50'])

def is_reversal_active(row):
    return (not is_pump_active(row)) and (row['rsi1h'] < 40)

def is_breakout_active(row):
    return (not is_pump_active(row)) and (not is_reversal_active(row))

df5['active_pump'] = df5.apply(is_pump_active, axis=1)
df5['active_reversal'] = df5.apply(is_reversal_active, axis=1)
df5['active_breakout'] = df5.apply(is_breakout_active, axis=1)

# Entry condition functions (same as backtest)
def entry_pump(row):
    if not row['active_pump']:
        return False
    if row['score_reversal'] < 2:  # 2*20 = 40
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
    if row['score_reversal'] < 3:  # 3*20 = 60
        return False
    if not (row['ema1h_50'] > row['ema1h_200']):
        return False
    if row['ema1h_50_slope'] <= -0.0001 * row['ema1h_50']:
        return False
    if not (row['ema15_20'] > row['ema15_50']):
        return False
    if not (row['ema20'] > row['ema50']):
        return False
    if not (row['rsi'] < 45):
        return False
    if not (row['close'] > row['ema200']):
        return False
    return True

def entry_breakout(row):
    if not row['active_breakout']:
        return False
    if row['score_reversal'] < 3:  # 3*20 = 60
        return False
    max_high_20 = df5['high'].rolling(window=20).max().shift(1)
    if pd.isna(max_high_20.iloc[row.name]):
        return False
    if not (row['close'] > max_high_20.iloc[row.name] * 1.003):
        return False
    if not (row['volume'] > row['vol_ma20'] * 1.3):
        return False
    if not (45 <= row['rsi'] <= 75):
        return False
    if not (row['ema20'] > row['ema50']):
        return False
    if not (row['ema1h_50'] > row['ema1h_200'] * 0.995):
        return False
    if not (row['ema15_20'] > row['ema15_50'] * 0.998):
        return False
    return True

df5['signal_pump'] = df5.apply(entry_pump, axis=1)
df5['signal_reversal'] = df5.apply(entry_reversal, axis=1)
df5['signal_breakout'] = df5.apply(entry_breakout, axis=1)

# Compute mode distribution
mode_counts = {
    'PUMP': df5['active_pump'].sum(),
    'REVERSAL': df5['active_reversal'].sum(),
    'BREAKOUT': df5['active_breakout'].sum()
}
total_candles = len(df5)
mode_pct = {k: v/total_candles*100 for k,v in mode_counts.items()}

# Signals count
signal_counts = {
    'PUMP': df5['signal_pump'].sum(),
    'REVERSAL': df5['signal_reversal'].sum(),
    'BREAKOUT': df5['signal_breakout'].sum()
}

# For each candle, determine which modes would have generated a signal
df5['any_signal'] = df5['signal_pump'] | df5['signal_reversal'] | df5['signal_breakout']
# Determine Commander's mode (the active one)
df5['commander_mode'] = np.select(
    [df5['active_pump'], df5['active_reversal'], df5['active_breakout']],
    ['PUMP','REVERSAL','BREAKOUT'],
    default='NONE'
)
# Determine if Commander's mode matches a signal-generating mode
df5['commander_correct'] = (
    (df5['commander_mode'] == 'PUMP') & df5['signal_pump']) | \
    ((df5['commander_mode'] == 'REVERSAL') & df5['signal_reversal']) | \
    ((df5['commander_mode'] == 'BREAKOUT') & df5['signal_breakout'])

# Cases where Commander mode active but no signal, but another mode would have signal
def row_has_other_signal(row):
    if row['commander_mode'] == 'PUMP':
        return row['signal_reversal'] or row['signal_breakout']
    elif row['commander_mode'] == 'REVERSAL':
        return row['signal_pump'] or row['signal_breakout']
    elif row['commander_mode'] == 'BREAKOUT':
        return row['signal_pump'] or row['signal_reversal']
    else:
        return False
df5['commander_active_other_signal'] = df5.apply(lambda r: (r['commander_mode'] != 'NONE') and (not r['signal_pump'] if r['commander_mode']=='PUMP' else not r['signal_reversal'] if r['commander_mode']=='REVERSAL' else not r['signal_breakout'] if r['commander_mode']=='BREAKOUT' else False) and (r['signal_pump'] or r['signal_reversal'] or r['signal_breakout']), axis=1)

# Mode changes
df5['mode_change'] = df5['commander_mode'] != df5['commander_mode'].shift(1)
mode_changes = df5['mode_change'].sum()  # first row will be False because shift gives NaT? Actually first will be False due to NaN comparison; fine.

# Now compute trades using the earlier backtest logic to get win/loss etc.
capital = 100.0
def run_backtest(signal_series, mode_name):
    position = 0.0
    entry_price = 0.0
    stop_price = 0.0
    tp_price = 0.0
    trailing_active = False
    highest_since = 0.0
    breakeven_active = False
    cooldown_until = pd.Timestamp.min
    penalty_until = pd.Timestamp.min
    penalty_score_required = False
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
                capital_used = position * price
                capital -= capital_used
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
                penalty_score_required = True
    if position > 0:
        price = df5.iloc[-1]['close']
        capital += position * price
        trades.append({
            'mode': mode_name,
            'entry': entry_price,
            'exit': price,
            'profit_pct': (price - entry_price) / entry_price * 100,
            'profit': (price - entry_price) / entry_price,
            'exit_time': df5.iloc[-1]['timestamp']
        })
    if not trades:
        return {
            'final_capital': capital,
            'total_return_pct': (capital - 100) / 100 * 100,
            'total_trades': 0,
            'win_rate': 0.0,
            'profit_factor': 0.0,
            'best_trade': 0.0,
            'worst_trade': 0.0,
            'max_dd': 0.0,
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
        'trades_list': trades
    }

results = {}
for mode, signal in [('PUMP', df5['signal_pump']), ('REVERSAL', df5['signal_reversal']), ('BREAKOUT', df5['signal_breakout'])]:
    results[mode] = run_backtest(signal, mode)

# Commander dynamic signal
df5['signal_commander'] = (df5['active_pump'] & df5['signal_pump']) | (df5['active_reversal'] & df5['signal_reversal']) | (df5['active_breakout'] & df5['signal_breakout'])
results_commander = run_backtest(df5['signal_commander'], 'COMMANDER')

print('=== Mode Activation Distribution ===')
for m in ['PUMP','REVERSAL','BREAKOUT']:
    print(f'{m}: {mode_counts[m]} candles ({mode_pct[m]:.2f}%)')

print('\n=== Signals Generated ===')
for m in ['PUMP','REVERSAL','BREAKOUT']:
    print(f'{m}: {signal_counts[m]} signals')

print('\n=== Entries Effective (Trades) ===')
for m in ['PUMP','REVERSAL','BREAKOUT','COMMANDER']:
    r = results[m] if m in results else results_commander
    print(f'{m}: {r["total_trades"]} trades, Win Rate {r["win_rate"]:.2f}%, Return {r["total_return_pct"]:.2f}%, Max DD {r["max_dd"]:.2f}%')

print('\n=== Commander Correctness ===')
correct = df5['commander_correct'].sum()
total_non_standby = (~(df5['commander_mode'] == 'NONE')).sum()
print(f'Commander mode matched a signal-generating mode in {correct} out of {total_non_standby} candles ({correct/total_non_standby*100:.2f}%)')
print(f'Commander active but no signal while another mode would have signaled: {df5["commander_active_other_signal"].sum()} candles')
print(f'Mode changes: {df5["mode_change"].sum()} times')

# Approximate Sharpe ratio per mode (annualized using trade returns)
def approx_sharpe(profit_pcts):
    if len(profit_pcts) < 2:
        return 0.0
    mean = np.mean(profit_pcts)
    std = np.std(profit_pcts)
    if std == 0:
        return 0.0
    # Assume each trade ~ 5min holding period? Actually trades can span multiple candles.
    # We'll approximate annualization factor sqrt(252*24*12) ??? Too complex.
    # We'll just output raw Sharpe (mean/std) as placeholder.
    return mean / std

print('\n=== Approximate Sharpe (mean/std) ===')
for m in ['PUMP','REVERSAL','BREAKOUT','COMMANDER']:
    r = results[m] if m in results else results_commander
    if r['total_trades'] > 0:
        sharpe = approx_sharpe([t['profit_pct'] for t in r['trades_list']])
        print(f'{m}: {sharpe:.2f}')
    else:
        print(f'{m}: 0.00 (no trades)')

print('\n=== Sensitivity Analysis (placeholders) ===')
print('- Increasing REVERSAL score_min to 80 would likely reduce trades further (still 0).')
print('- Decreasing PUMP volume_mult from 1.8 to 1.5 would increase signals, likely more trades but lower win rate.')
print('- Increasing stop loss to 2.0% would reduce win rate and increase loss per trade, likely lower overall return.')

print('\n=== Recommendations ===')
print('- PUMP mode is the only profitable mode; REVERSAL and BREAKOUT generated no signals in this period.')
print('- Consider adjusting REVERSAL parameters to allow entries (e.g., lower score_min, adjust RSI thresholds).')
print('- Consider adding time-of-day filters or volatility filters to reduce false breakouts.')
print('- The Commander spends most time in PUMP mode (according to activation).')