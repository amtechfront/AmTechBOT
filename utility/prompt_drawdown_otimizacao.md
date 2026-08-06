# PROMPT — FASE 2: REDUÇÃO DE DRAWDOWN + IDENTIFICAÇÃO DE ENTRADAS RUINS

## CONTEXTO

A otimização anterior (Fase 1) encontrou parâmetros que geraram +28.64% com robustez de 84%. Porém o drawdown de -48.52% é inaceitável para produção. O objetivo desta fase é:

1. **Reduzir o drawdown para < 25%** mantendo retorno positivo (meta > +15%)
2. **Identificar e corrigir os padrões de entrada que causam as perdas**
3. **Propor ajustes específicos nos filtros de entrada** (não só nos parâmetros de risco)

---

## DIAGNÓSTICO DOS DADOS (análise já realizada)

### Distribuição de losses no baseline
```
< -0.5%:  151 trades (todos viram stop)
< -1.0%:  147 trades
< -1.3%:   21 trades  ← passou do stop de 1.3%: slippage/gap
< -1.5%:    5 trades
< -2.0%:    2 trades
```
**Insight crítico**: 147 de 197 losses chegam perto ou no stop máximo — não são breakevens. O bot está entrando e indo direto ao stop.

### Maior período de drawdown: trades 377–391 (junho 2026)
```
REVERSAL 2026-05-27  -1.020%  RSI=36.2  vol=0.72
REVERSAL 2026-05-29  -1.023%  RSI=28.7  vol=0.55
REVERSAL 2026-06-01  -1.191%  RSI=39.4  vol=1.72
BREAKOUT 2026-06-06  -1.118%  RSI=73.0  vol=1.58
REVERSAL 2026-06-07  -1.052%  RSI=39.3  vol=0.31
REVERSAL 2026-06-08  -1.078%  RSI=36.7  vol=0.68
REVERSAL 2026-06-08  -1.182%  RSI=35.4  vol=4.56
```
Período de tendência baixista forte — o bot continuou entrando em REVERSAL apesar do mercado cair sistematicamente.

### Diferenças entre WINS e LOSSES no REVERSAL

| Indicador | Wins | Losses > 1% |
|---|---|---|
| RSI médio | 34.9 | 33.9 (similar!) |
| vol_ratio | 0.95 | 1.07 (similar!) |
| body_pct | 0.0007 | 0.0005 (similar!) |
| ema20>ema50 | 100% | 100% (igual!) |
| ema50>ema200 | 99% | 100% (igual!) |

**Conclusão**: Os indicadores atuais (RSI, volume, EMA) não discriminam entradas boas de ruins no REVERSAL. O bot entra com os mesmos indicadores e às vezes ganha, às vezes perde — resultado aleatório.

### Padrão das LOSSES grandes no PUMP
- **body_pct**: wins=0.0028 vs losses=0.0005 — candle fraco na entrada é sinal negativo
- **vol_ratio**: wins=3.03 vs losses=2.53 — volume menor nas losses

---

## TAREFA 1 — BUSCA DE PARÂMETROS COM FOCO EM DRAWDOWN

Use os parâmetros do **#1 da Fase 1** como ponto de partida:
```python
STOP_LOSS_PERCENT       = 0.020
BREAKEVEN_TRIGGER_PCT   = 0.005
MIN_PROFIT_TO_TRAIL     = 0.016
ATR_STOP_MULTIPLIER     = 3.0
TAKE_PROFIT_PARTIAL_PCT = 0.040
CONF_THRESHOLD          = 30
MIN_MODE_BARS           = 10
```

Execute **300 combinações** variando apenas os parâmetros de **saída** (gestão de risco), com a restrição explícita de **drawdown < 30%**:

```python
# Intervalos de busca — foco em saída mais agressiva
STOP_LOSS_PERCENT:       [0.008, 0.010, 0.012, 0.015, 0.018, 0.020]
BREAKEVEN_TRIGGER_PCT:   [0.003, 0.004, 0.005, 0.006, 0.007, 0.008]
MIN_PROFIT_TO_TRAIL:     [0.008, 0.010, 0.012, 0.014, 0.016, 0.018]
ATR_STOP_MULTIPLIER:     [1.5, 2.0, 2.5, 3.0, 3.5]
TAKE_PROFIT_PARTIAL_PCT: [0.025, 0.030, 0.035, 0.040]
TAKE_PROFIT_PARTIAL_QTY: [0.30, 0.40, 0.50, 0.60, 0.75]

# FIXO (melhor da Fase 1)
CONF_THRESHOLD = 30
MIN_MODE_BARS  = 10
```

**Filtros obrigatórios**:
- Drawdown < 30% ← **prioridade máxima**
- Trades ≥ 40
- Profit factor ≥ 1.1
- Retorno total > 0%

**Métrica de score** (prioriza drawdown baixo):
```
score = (
    total_return_pct    × 0.30
    + win_rate          × 0.20
    + profit_factor×10  × 0.20
    - max_drawdown_pct  × 0.25   ← peso maior no drawdown
    + sharpe_ratio×5    × 0.05
)
```

---

## TAREFA 2 — ANÁLISE DE ENTRADAS RUINS (obrigatória)

Para as **197 trades com profit < 0** no dataset completo, analise:

### 2a. Correlação de indicadores com resultado

Para cada indicador abaixo, calcule a **correlação de Spearman com profit_pct** e o valor médio em wins vs losses:

- `entry_rsi`
- `entry_vol_ratio`  
- `entry_body_pct` (tamanho do corpo do candle / abertura)
- `entry_upper_wick_pct` (pavio superior / abertura)
- `entry_lower_wick_pct` (pavio inferior / abertura)
- `entry_ema20_gt_ema50` (bool)
- `entry_ema50_gt_ema200` (bool)

### 2b. Padrões específicos por modo

**Para REVERSAL** — identifique:
1. Qual faixa de RSI tem maior win rate? (teste faixas: <30, 30-35, 35-40, 40-45)
2. Qual vol_ratio tem maior win rate? (teste: <0.5, 0.5-0.8, 0.8-1.2, 1.2-1.8, >1.8)
3. O body_pct mínimo discrimina? (teste thresholds: 0.001, 0.002, 0.003, 0.005)
4. O pavio inferior (lower_wick_pct) discrimina? (teste >0.002, >0.003, >0.005)

**Para PUMP** — identifique:
1. Qual RSI range tem maior win rate? (55-60, 60-65, 65-70, 70-75, 75-78)
2. Qual vol_ratio mínimo discrimina? (>1.5, >2.0, >2.5, >3.0, >3.5)
3. body_pct mínimo? (>0.001, >0.002, >0.003, >0.005)

### 2c. Análise temporal — quando o bot erra mais?

Calcule win rate por:
- Hora UTC de entrada (0h-4h, 4h-8h, 8h-12h, 12h-16h, 16h-20h, 20h-24h)
- Se há períodos consistentemente ruins → sugira filtro de horário

### 2d. Análise de contexto de mercado nas entradas ruins

Para os 50 piores trades (maior loss), verifique:
- `entry_ema50_gt_ema200`: qual % é False? (mercado baixista)
- `entry_rsi_lt_45`: qual % é True? (já em sobrevenda — reversão fraca)
- Sequência: há muitos losses consecutivos? (sinal de regime de mercado ruim)

---

## TAREFA 3 — PROPOSTA DE NOVOS FILTROS

Com base na análise da Tarefa 2, proponha **até 3 novos filtros de entrada** no formato exato abaixo para cada modo:

```python
# EXEMPLO DE FORMATO ESPERADO:

# REVERSAL — filtro adicional proposto
REVERSAL_BODY_PCT_MIN   = 0.002   # candle de alta com corpo mínimo de 0.2%
REVERSAL_LOWER_WICK_MIN = 0.003   # pavio inferior mínimo (sinal de rejeição)
REVERSAL_RSI_MAX        = 38      # RSI mais restritivo que 45 atual

# PUMP — filtro adicional proposto  
PUMP_BODY_PCT_MIN  = 0.003   # exige candle forte (corpo > 0.3%)
PUMP_VOL_RATIO_MIN = 2.5     # volume mais seletivo que 1.8x atual
```

Para cada filtro proposto, informe:
- **Quantos trades seriam filtrados** do dataset atual
- **Win rate dos trades restantes** após o filtro
- **Impacto no retorno total** (em % de diferença)

---

## DADOS DISPONÍVEIS

1. `dados_historicos/ETHUSDT_5m.csv` — 100k candles (dataset completo)
2. `dados_historicos/ETHUSDT_15m.csv` + `ethusdt_1h.csv`
3. `backtest_v6.py` — script de backtest com Comandante v2, is_market_safe e is_higher_tf_aligned ativos
4. `trades_results.csv` — log completo dos 393 trades do baseline (inclui todos os indicadores na entrada)

O arquivo `trades_results.csv` tem as colunas:
```
mode, entry, exit, profit, profit_pct,
entry_rsi, entry_ema20, entry_ema50, entry_ema200,
entry_vol_ma20, entry_vol_ratio, entry_body_pct,
entry_upper_wick_pct, entry_lower_wick_pct,
entry_ema20_gt_ema50, entry_ema50_gt_ema200,
entry_rsi_lt_45, entry_price_gt_ema200,
entry_mode, entry_timestamp, exit_timestamp, exit_reason
```

---

## FORMATO DO RELATÓRIO FINAL

```
=== TAREFA 1: MELHOR COMBINAÇÃO COM DRAWDOWN < 30% ===

Parâmetros:
  STOP_LOSS_PERCENT:       X.XXX
  BREAKEVEN_TRIGGER_PCT:   X.XXX
  MIN_PROFIT_TO_TRAIL:     X.XXX
  ATR_STOP_MULTIPLIER:     X.X
  TAKE_PROFIT_PARTIAL_PCT: X.XXX
  TAKE_PROFIT_PARTIAL_QTY: X.XX

Resultados:
  Total trades:   XX
  Win rate:       XX.X%
  Total return:   +XX.XX%
  Profit factor:  X.XX
  Max drawdown:   -XX.XX%
  Sharpe:         X.XX

=== TAREFA 2: INDICADORES QUE DISCRIMINAM ENTRADAS ===

REVERSAL:
  Melhor faixa RSI:        XX-XX (win rate XX%)
  Melhor vol_ratio range:  X.X-X.X (win rate XX%)
  body_pct threshold:      > X.XXX (filtra XX trades, WR sobe de XX% para XX%)
  lower_wick threshold:    > X.XXX (filtra XX trades, WR sobe de XX% para XX%)
  Pior horário UTC:        Xh-Xh (win rate XX% — filtrar?)

PUMP:
  Melhor RSI range:        XX-XX (win rate XX%)
  vol_ratio mínimo:        > X.X (win rate XX%)
  body_pct threshold:      > X.XXX (win rate XX%)

=== TAREFA 3: FILTROS PROPOSTOS ===

Filtro 1 — [NOME]:
  Código: [condição Python]
  Trades filtrados: XX de XXX (XX%)
  Win rate antes: XX.X% → depois: XX.X%
  Impacto retorno: [+/-]XX.XX%

[repetir para filtros 2 e 3]

=== COMBINAÇÃO FINAL RECOMENDADA ===
  [Parâmetros Tarefa 1] + [Filtros Tarefa 3]
  Resultado esperado: retorno ~+XX%, drawdown ~-XX%, win rate ~XX%
```

---

## RESTRIÇÃO PRINCIPAL

O drawdown < 30% é **não negociável**. Se nenhuma combinação atingir essa meta mantendo retorno positivo, informe claramente quais são os trade-offs e qual é o melhor resultado possível dentro da restrição.
