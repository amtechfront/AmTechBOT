"""
Download de dados históricos do Ethereum (ETH/USDT) da Binance
Timeframes: 5min, 15min, 1h
Salva em arquivos CSV separados
"""

from binance.client import Client
import pandas as pd
from datetime import datetime, timedelta
import time
import os

# ============================================================
# CONFIGURAÇÕES
# ============================================================
SYMBOL = 'ETHUSDT'
TIMEFRAMES = {
    '5m': Client.KLINE_INTERVAL_5MINUTE,
    '15m': Client.KLINE_INTERVAL_15MINUTE,
    '1h': Client.KLINE_INTERVAL_1HOUR
}

# Período desejado (últimos 12 meses)
END_DATE = datetime.now()
START_DATE = END_DATE - timedelta(days=365)

# ONDE SALVAR
OUTPUT_DIR = 'dados_historicos'
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ============================================================
# FUNÇÕES
# ============================================================
def fetch_all_candles(client, symbol, interval, start_str, end_str):
    """
    Busca TODOS os candles entre duas datas
    A função get_historical_klines já lida com paginação automaticamente
    """
    print(f"⏳ Buscando {interval}...")
    
    klines = client.get_historical_klines(
        symbol=symbol,
        interval=interval,
        start_str=start_str,
        end_str=end_str
    )
    
    print(f"   → {len(klines)} candles encontrados")
    return klines

def klines_to_dataframe(klines):
    """Converte o array da Binance para DataFrame pandas"""
    data = []
    for k in klines:
        data.append({
            'timestamp': datetime.fromtimestamp(k[0] / 1000),
            'open': float(k[1]),
            'high': float(k[2]),
            'low': float(k[3]),
            'close': float(k[4]),
            'volume': float(k[5]),
            'close_time': datetime.fromtimestamp(k[6] / 1000),
            'quote_asset_volume': float(k[7]),
            'number_of_trades': int(k[8]),
            'taker_buy_base_asset_volume': float(k[9]),
            'taker_buy_quote_asset_volume': float(k[10]),
            'ignore': float(k[11])
        })
    return pd.DataFrame(data)

# ============================================================
# EXECUÇÃO PRINCIPAL
# ============================================================
print("="*60)
print(f"🚀 Baixando dados históricos do {SYMBOL}")
print(f"📅 Período: {START_DATE.strftime('%Y-%m-%d')} até {END_DATE.strftime('%Y-%m-%d')}")
print(f"⏱️  Timeframes: {', '.join(TIMEFRAMES.keys())}")
print("="*60 + "\n")

# Conecta ao cliente da Binance (sem API key para dados públicos)
client = Client()

# Converte datas para string no formato aceito
start_str = START_DATE.strftime("%d %b %Y %H:%M:%S")
end_str = END_DATE.strftime("%d %b %Y %H:%M:%S")

# Para cada timeframe, baixa e salva
for tf_name, tf_enum in TIMEFRAMES.items():
    print(f"\n📊 Processando timeframe: {tf_name}")
    print("-" * 40)
    
    try:
        # Busca os candles
        klines = fetch_all_candles(client, SYMBOL, tf_enum, start_str, end_str)
        
        if klines:
            # Converte para DataFrame
            df = klines_to_dataframe(klines)
            
            # Salva como CSV
            filename = os.path.join(OUTPUT_DIR, f"{SYMBOL}_{tf_name}.csv")
            df.to_csv(filename, index=False)
            print(f"✅ Salvo: {filename}")
            print(f"   📊 Primeiro candle: {df['timestamp'].iloc[0]}")
            print(f"   📊 Último candle: {df['timestamp'].iloc[-1]}")
        else:
            print(f"⚠️ Nenhum dado encontrado para {tf_name}")
            
    except Exception as e:
        print(f"❌ Erro ao baixar {tf_name}: {e}")
    
    # Pausa para respeitar rate limits
    time.sleep(1)

print("\n" + "="*60)
print("🎉 Download concluído!")
print(f"📁 Arquivos salvos em: {OUTPUT_DIR}/")
print("="*60)

# Mostra resumo dos arquivos criados
print("\n📋 RESUMO DOS ARQUIVOS:")
for tf_name in TIMEFRAMES.keys():
    filename = os.path.join(OUTPUT_DIR, f"{SYMBOL}_{tf_name}.csv")
    if os.path.exists(filename):
        df = pd.read_csv(filename)
        print(f"   ✅ {SYMBOL}_{tf_name}.csv - {len(df)} candles")
    else:
        print(f"   ❌ {SYMBOL}_{tf_name}.csv - não encontrado")