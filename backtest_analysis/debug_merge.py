import pandas as pd
import numpy as np
import os

base_path = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\dados_historicos'
df5 = pd.read_csv(os.path.join(base_path, 'ETHUSDT_5m.csv'))
df15 = pd.read_csv(os.path.join(base_path, 'ETHUSDT_15m.csv'))
df1h = pd.read_csv(os.path.join(base_path, 'ETHUSDT_1h.csv'))

df5['timestamp'] = pd.to_datetime(df5['timestamp'])
df15['timestamp'] = pd.to_datetime(df15['timestamp'])
df1h['timestamp'] = pd.to_datetime(df1h['timestamp'])

# Compute indicators (same as before)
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
    return df

df5 = add_indicators_5m(df5)

def add_indicators_15m(df):
    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    return df

df15 = add_indicators_15m(df15)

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

print('df5 columns before merge:', df5.columns.tolist())
print('df15 columns:', df15.columns.tolist())
print('df1h columns:', df1h.columns.tolist())

# Merge
df5 = pd.merge_asof(df5, df15[['timestamp','ema20','ema50']], on='timestamp', suffixes=('', '_15m'))
print('After 15m merge columns:', df5.columns.tolist())
df5 = pd.merge_asof(df5, df1h[['timestamp','ema50','ema200','rsi','ema50_slope']], on='timestamp', suffixes=('', '_1h'))
print('After 1h merge columns:', df5.columns.tolist())