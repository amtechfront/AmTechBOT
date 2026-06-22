import pandas as pd
import numpy as np
import os

# -------------------- Paths --------------------
base_path = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\dados_historicos'
file_5m = os.path.join(base_path, 'ETHUSDT_5m.csv')
file_15m = os.path.join(base_path, 'ETHUSDT_15m.csv')
file_1h = os.path.join(base_path, 'ETHUSDT_1h.csv')

# -------------------- Load data (subset for speed) --------------------
N = 20000  # first N candles ~ 69 days
df5 = pd.read_csv(file_5m).iloc[:N]
df15 = pd.read_csv(file_15m).iloc[:N]
df1h = pd.read_csv(file_1h).iloc[:N]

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

# -------------------- Indicators on 5m --------------------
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
    # Score components (each 20 points) as in earlier backtest
    df['score_c1'] = (df['ema20'] > df['ema50']).astype(int)
    df['score_c2'] = (df['rsi'] < 45).astype(int)
    df['score_c3'] = (df['close'] > df['ema200']).astype(int)
    df['score_c4'] = (df['volume'] > df['vol_ma20'] * 1.2).astype(int)
    df['score_c5'] = (df['close'] > df['open']).astype(int)
    df['score_reversal'] = (df[['score_c1','score_c2','score_c3','score_c4','score_c5']].sum(axis=1)) * 20
    return df

df5 = add_indicators_5m(df5)

# -------------------- Indicators on 15m --------------------
def add_indicators_15m(df):
    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    return df

df15 = add_indicators_15m(df15)

# -------------------- Indicators on 1h --------------------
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
    # slope of EMA50 (difference)
    df['ema50_slope'] = df['ema50'].diff()
    return df

df1h = add_indicators_1h(df1h)

# -------------------- Merge higher timeframe into 5m --------------------
df5 = pd.merge_asof(df5, df15[['timestamp','ema20','ema50']], on='timestamp', suffixes=('', '_15m'))
df5 = df5.rename(columns={'ema20_15m': 'ema15_20', 'ema50_15m': 'ema15_50'})

df5 = pd.merge_asof(df5, df1h[['timestamp','ema50','ema200','rsi','ema50_slope']], on='timestamp', suffixes=('', '_1h'))
df5 = df5.rename(columns={
    'ema50_1h': 'ema1h_50',
    'ema200_1h': 'ema1h_200',
    'rsi_1h': 'rsi1h',
    'ema50_slope': 'ema1h_50_slope'
})

# -------------------- Commander mode decision (same as bot_v6.py) --------------------
def definir_modo_operacional(row):
    macro_forte = row['ema1h_50'] > row['ema1h_200']
    forca_15m = row['ema15_20'] > row['ema15_50']
    if macro_forte and forca_15m:
        return "PUMP", 2
    elif not macro_forte and row['rsi1h'] < 40:
        return "REVERSAL", 3
    else:
        return "BREAKOUT", 3

modes = df5.apply(lambda r: definir_modo_operacional(r), axis=1)
df5['active_mode'] = modes.apply(lambda x: x[0])
df5['score_min']   = modes.apply(lambda x: x[1])

# -------------------- Entry functions (same as earlier backtest) --------------------
def entry_pump(row):
    if row['active_mode'] != 'PUMP':
        return False
    if row['score_min'] > 2:  # need score >= 2*20 = 40
        return False
    cond = (row['close'] > row['bb_upper']) and \
           (row['volume'] > row['vol_ma20'] * 1.8) and \
           (row['close'] > row['ema50']) and \
           (row['rsi'] >= 55) and (row['rsi'] <= 78) and \
           (row['close'] > row['open'])
    return cond

def entry_reversal(row):
    if row['active_mode'] != 'REVERSAL':
        return False
    if row['score_min'] > 3:  # need score >= 3*20 = 60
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
    if row['active_mode'] != 'BREAKOUT':
        return False
    if row['score_min'] > 3:  # need score >= 3*20 = 60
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

# For simplicity, we consider only the signal corresponding to active mode
df5['signal'] = np.where(df5['active_mode']=='PUMP', df5['signal_pump'],
                  np.where(df5['active_mode']=='REVERSAL', df5['signal_reversal'],
                  np.where(df5['active_mode']=='BREAKOUT', df5['signal_breakout'], False)))

# -------------------- Simple backtest (same risk management as earlier) --------------------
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
            if row['score_reversal'] < 5:  # need full score
                can_entry = False
        if can_entry and row['signal']:
            position = capital / price
            entry_price = price
            stop_price = price * (1 - 0.015)   # 1.5% SL
            tp_price = price * (1 + 0.025)     # 2.5% TP
            trailing_active = False
            highest_since = price
            breakeven_active = False
            capital_used = position * price
            capital -= capital_used
    else:
        if price > highest_since:
            highest_since = price
        profit_pct = (price - entry_price) / entry_price
        # Breakeven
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
            sell_size = position * 0.5
            capital += sell_size * price
            position -= sell_size
        # Stop loss
        if price <= stop_price:
            capital += position * price
            trades.append({
                'mode': row['active_mode'],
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

# Close any open position at end
if position > 0:
    price = df5.iloc[-1]['close']
    capital += position * price
    trades.append({
        'mode': df5.iloc[-1]['active_mode'],
        'entry': entry_price,
        'exit': price,
        'profit_pct': (price - entry_price) / entry_price * 100,
        'profit': (price - entry_price) / entry_price,
        'exit_time': df5.iloc[-1]['timestamp']
    })

# -------------------- Metrics --------------------
if not trades:
    print("Nenhum trade realizado.")
else:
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
    # Max drawdown approximation
    cum = [1.0]
    for p in profits:
        cum.append(cum[-1] * (1 + p))
    cum = np.array(cum)
    running_max = np.maximum.accumulate(cum)
    drawdown = (cum - running_max) / running_max
    max_dd = np.min(drawdown) * 100 if len(drawdown) > 0 else 0

    print(f"Trades realizados: {len(trades)}")
    print(f"Win Rate: {win_rate:.2f}%")
    print(f"Retorno total: {(capital - 100):.2f}%")
    print(f"Profit Factor: {profit_factor:.2f}")
    print(f"Melhor trade: {best_trade:.2f}%")
    print(f"Pior trade: {worst_trade:.2f}%")
    print(f"Max Drawdown: {max_dd:.2f}%")
    # Count by mode
    from collections import Counter
    mode_counts = Counter(t['mode'] for t in trades)
    print("Trades por modo:", dict(mode_counts))

    # Save trades to CSV
    out_dir = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\backtest_analysis'
    trades_df = pd.DataFrame(trades)
    trades_df.to_csv(os.path.join(out_dir, 'trades_comandante.csv'), index=False)
    print(f"Trades salvo em {os.path.join(out_dir, 'trades_comandante.csv')}")