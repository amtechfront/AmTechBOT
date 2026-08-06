# PROMPT DE OTIMIZAÇÃO DE PARÂMETROS — AmtechBot v6.7

## CONTEXTO E OBJETIVO

Você é um sistema de otimização de estratégias de trading. O bot AmtechBot v6.7 opera ETH/USDT em candles de 5min com 3 modos: PUMP, REVERSAL e BREAKOUT. Os resultados atuais no dataset completo (100k candles) são ruins:

| Modo | Trades | Win Rate | Avg Win | Avg Loss | R:R | Situação |
|---|---|---|---|---|---|---|
| REVERSAL | 194 | 51.0% | +0.77% | -0.93% | 0.83 | ❌ R:R negativo |
| PUMP | 181 | 48.6% | +0.95% | -0.90% | 1.06 | ⚠️ WR abaixo de 50% |
| BREAKOUT | 18 | 50.0% | +0.27% | -0.74% | 0.37 | ❌ Inutilizável |
| **Total** | **393** | **49.9%** | | | | **-41% retorno** |

**Meta**: Encontrar a combinação de parâmetros que maximiza o retorno total no dataset completo com:
- Win rate ≥ 55%
- R:R ≥ 1.0 em pelo menos 2 modos
- Max drawdown ≤ 30%
- Profit factor ≥ 1.3

---

## ARQUITETURA DO BOT (o que você pode otimizar)

### 1. PARÂMETROS DE RISCO (impactam TODOS os trades)

```python
STOP_LOSS_PERCENT       = 0.013   # stop fixo na entrada
BREAKEVEN_TRIGGER_PCT   = 0.009   # lucro para mover stop para breakeven
BREAKEVEN_FEE_BUFFER    = 0.002   # buffer acima do preço de entrada no breakeven
MIN_PROFIT_TO_TRAIL     = 0.016   # lucro para ativar trailing stop
ATR_STOP_MULTIPLIER     = 2.2     # multiplicador ATR no trailing (max_price - ATR×mult)
TAKE_PROFIT_PARTIAL_PCT = 0.025   # % lucro para TP parcial
TAKE_PROFIT_PARTIAL_QTY = 0.50    # % da posição vendida no TP parcial
```

### 2. PARÂMETROS DO COMANDANTE (controla qual modo é ativo)

```python
CONF_THRESHOLD = 40    # score mínimo (0-100) para sair do STANDBY
MIN_MODE_BARS  = 6     # candles mínimos antes de trocar de modo
```

**Como funciona o score de cada modo (0-100, 5 critérios × 20pts):**

PUMP score:
- ADX > 25 → +20
- Preço > EMA50 AND RSI > 55 → +20
- Volume > 1.5× VolMA20 → +20
- Preço > BB Upper → +20
- RSI < 78 → +20

REVERSAL score:
- ADX < 20 OR -DI > +DI → +20
- RSI < 40 → +20
- Preço < EMA20 → +20
- Volume < 0.8× VolMA20 → +20
- Candle de alta (close > open) → +20

BREAKOUT score:
- Preço > máxima 20 barras × (1 + 0.002) → +20
- Volume > 1.2× VolMA20 → +20
- RSI entre 45-75 → +20
- EMA20 > EMA50 → +20
- ADX > 15 → +20

### 3. FILTROS DE ENTRADA DO PUMP (detect_pump)

```python
# Atual: 5 condições AND
close > BB_Upper (2.0σ)
volume > VolMA20 × 1.8
close > EMA50
RSI entre 55-78
close > close_anterior
```

### 4. FILTROS DE ENTRADA DO REVERSAL (score_reversal)

Score mínimo = 3 (ou 5 após stop penalty). Pontuação acumulada:
- RSI < 42 virando para cima → +2
- Padrão de engolfo (candle baixista seguido de altista) → +2
- Pavio longo inferior (> 2× corpo, sem pavio superior) → +2
- Cruzamento MACD (linha cruzou sinal para cima) → +2
- Preço na BB inferior × 1.01 → +1
- Price move > 0.3% + volume spike > 1.5× → +3

### 5. FILTROS DE ENTRADA DO BREAKOUT (detect_breakout)

```python
BREAKOUT_RESISTANCE_BARS = 15    # barras para calcular resistência
BREAKOUT_MARGIN          = 0.002  # preço deve superar resistência em +0.2%
BREAKOUT_VOL_MULT        = 1.1   # volume mínimo
BREAKOUT_RSI_MIN         = 45    # RSI mínimo
BREAKOUT_RSI_MAX         = 75    # RSI máximo
# + EMA20 > EMA50 no 5min
```

### 6. FILTROS MTF — is_higher_tf_aligned (impactam todos os modos)

REVERSAL bloqueado se:
- EMA50(1h) < EMA200(1h) × 0.98 (colapso macro)
- Slope EMA50(1h) < -0.5% (queda acelerada)
- Slope EMA20(15m) < -0.3% (queda acelerada no 15min)

PUMP bloqueado se:
- EMA50(1h) < EMA200(1h) × 0.990

BREAKOUT bloqueado se:
- EMA50(1h) < EMA200(1h) × 0.995
- EMA20(15m) < EMA50(15m) × 0.998

### 7. FILTRO is_market_safe (impacta REVERSAL e BREAKOUT)

Bloqueado se:
- Preço < EMA200(5m) × 0.995
- EMA20(5m) < EMA50(5m) (só REVERSAL)
- RSI(5m) ≥ 45 (só REVERSAL, ou ≥ 38 após stop penalty)
- ATR% > 3.0% (5.0% para PUMP)
- RSI > 80

---

## O QUE VOCÊ DEVE FAZER

### FASE 1 — Busca aleatória de parâmetros de risco

Execute **500 combinações aleatórias** dos parâmetros abaixo no dataset completo (100k candles 5m + 35k candles 15m + 8.7k candles 1h):

```python
# Intervalos de busca
STOP_LOSS_PERCENT:       [0.008, 0.010, 0.012, 0.013, 0.015, 0.018, 0.020]
BREAKEVEN_TRIGGER_PCT:   [0.005, 0.007, 0.009, 0.010, 0.012, 0.015]
MIN_PROFIT_TO_TRAIL:     [0.010, 0.012, 0.015, 0.016, 0.018, 0.020, 0.025]
ATR_STOP_MULTIPLIER:     [1.5, 1.8, 2.0, 2.2, 2.5, 3.0]
TAKE_PROFIT_PARTIAL_PCT: [0.020, 0.025, 0.030, 0.035, 0.040]
CONF_THRESHOLD:          [30, 35, 40, 45, 50, 55, 60]
MIN_MODE_BARS:           [3, 4, 6, 8, 10, 12]
```

**Métrica de score composto** para ranquear as combinações:
```
score = (
    total_return_pct × 0.35
    + win_rate × 0.25
    + profit_factor × 10 × 0.20
    - max_drawdown_pct × 0.15
    + sharpe_ratio × 5 × 0.05
)
```

Filtre combinações que:
- Gerem menos de 50 trades (estatisticamente irrelevante)
- Tenham drawdown > 50%
- Tenham profit factor < 0.8

### FASE 2 — Refinamento dos top 10

Para as 10 melhores combinações da Fase 1, execute uma busca em grade fina ao redor dos valores encontrados (±20% dos melhores parâmetros, passo menor).

### FASE 3 — Validação out-of-sample

Para o melhor conjunto de parâmetros, valide em:
- Primeiros 50k candles (in-sample)
- Últimos 50k candles (out-of-sample)

Se o resultado out-of-sample for > 70% do in-sample, considere robusto.

---

## FORMATO DO RELATÓRIO ESPERADO

Ao final, me retorne:

```
=== TOP 5 COMBINAÇÕES ===

#1 — Score: XX.XX
  STOP_LOSS_PERCENT:       X.XXX
  BREAKEVEN_TRIGGER_PCT:   X.XXX
  MIN_PROFIT_TO_TRAIL:     X.XXX
  ATR_STOP_MULTIPLIER:     X.X
  TAKE_PROFIT_PARTIAL_PCT: X.XXX
  CONF_THRESHOLD:          XX
  MIN_MODE_BARS:           X
  ---
  Total trades:    XXX
  Win rate:        XX.X%
  Total return:    +XX.XX%
  Profit factor:   X.XX
  Max drawdown:    -XX.XX%
  Sharpe:          X.XX
  Por modo: PUMP XX trades XX% WR | REVERSAL XX trades XX% WR | BREAKOUT XX trades XX% WR

[repetir para #2 a #5]

=== VALIDAÇÃO OUT-OF-SAMPLE (#1) ===
  In-sample (primeiros 50k):   +XX.XX%
  Out-of-sample (últimos 50k): +XX.XX%
  Robustez: XX% (meta: ≥ 70%)

=== RECOMENDAÇÃO FINAL ===
  [Parâmetros recomendados com justificativa]
```

---

## DADOS DISPONÍVEIS

- `dados_historicos/ethusdt_5m.csv` — ~100k candles 5min (jun/2025 a jun/2026)
- `dados_historicos/ethusdt_15m.csv` — ~35k candles 15min
- `dados_historicos/ethusdt_1h.csv` — ~8.7k candles 1h

Formato: `timestamp, open, high, low, close, volume, close_time, quote_asset_volume, ...` (sem header, ou com header `timestamp`)

---

## RESTRIÇÕES IMPORTANTES

1. **Não altere a lógica dos sinais** — apenas os parâmetros numéricos listados acima
2. **Use o dataset completo** (100k candles), não amostras de 30k
3. **Mantenha is_market_safe e is_higher_tf_aligned ativos** — são filtros de proteção
4. **Capital inicial: $1000, fee: 0.1%** — mesmas condições do backtest de referência
5. Se o melhor resultado ainda for negativo, me informe claramente e sugira quais **sinais** (não parâmetros) deveriam ser revisados

---

## BASELINE PARA COMPARAÇÃO

O resultado atual com os parâmetros padrão é:
- Retorno: **-41.87%**
- Win rate: **49.9%**
- Profit factor: **0.77**
- Max drawdown: **-69.85%**
- 393 trades

Qualquer combinação que gere retorno positivo com drawdown < 30% e profit factor > 1.2 é um avanço significativo.
