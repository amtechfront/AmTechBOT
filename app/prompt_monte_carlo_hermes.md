# PROMPT — SIMULAÇÃO MONTE CARLO AMTECHBOT v6.7
## Para: Hermes | Tarefa: Validação robusta do Comandante v3 + parâmetros de risco

---

## CONTEXTO

O bot passou por uma refatoração completa do Comandante (v2 → v3):
- Scores **contínuos** (0–100) — substituíram os binários (0/20/100)
- Detecção de **regime de mercado** (`detect_market_regime`) — bloqueia PUMP/BREAKOUT em lateralização
- Apenas **2 modos ativos**: REVERSAL e PUMP (BREAKOUT removido)
- **STANDBY** como estado padrão quando nenhum score ≥ 45

O objetivo desta simulação é encontrar os parâmetros ótimos robustos — que funcionam bem em múltiplos regimes de mercado, não apenas em um período específico.

---

## DADOS

```
dados_historicos/
  ethusdt_5m.csv    — ~133 686 candles  (12 jun 2025 → 26 mai 2026)
  ethusdt_15m.csv   — timeframe 15min
  ethusdt_1h.csv    — timeframe 1h

Split obrigatório:
  IN-SAMPLE  : primeiros 70% dos candles 5m (índice 0 → 93 580)
  OUT-OF-SAMPLE: últimos 30%             (índice 93 580 → 133 686)

Nunca otimize usando dados OOS. Valide apenas no final.
```

---

## FUNÇÕES DO BOT A USAR (já implementadas em bot_v6.py)

```python
# Importar do bot_v6.py (copie as funções abaixo para o script de backtest):
detect_market_regime(df5, mtf_context)   # retorna dict com vol/dir/modos_permitidos
calcular_scores_modo(df5, mtf, modos_permitidos)  # retorna {REVERSAL: float, PUMP: float}
definir_modo_operacional(mtf_context, df5, symbol, trades_recentes)  # retorna (modo, conf)
is_market_safe(price, indicators, config, mode, after_stop_cooldown)  # retorna (bool, reason)
is_market_trending_up(df, pump_mode)     # retorna bool
```

---

## PARÂMETROS A VARIAR (espaço de busca Monte Carlo)

Gere **N = 500 combinações aleatórias** dentro dos ranges abaixo.
Use `numpy.random.uniform` ou `numpy.random.choice` conforme o tipo.

```python
param_space = {
    # ── Gestão de risco ───────────────────────────────────────────────────────
    "STOP_LOSS_PERCENT":       uniform(0.010, 0.025),   # 1.0% – 2.5%
    "BREAKEVEN_TRIGGER_PCT":   uniform(0.007, 0.020),   # 0.7% – 2.0%
    "MIN_PROFIT_TO_TRAIL":     uniform(0.008, 0.018),   # 0.8% – 1.8%
    "ATR_STOP_MULTIPLIER":     uniform(1.2,   3.5),     # multiplicador ATR
    "TAKE_PROFIT_PARTIAL_PCT": uniform(0.015, 0.045),   # 1.5% – 4.5%

    # ── Comandante v3 ─────────────────────────────────────────────────────────
    "CONF_THRESHOLD":          choice([35, 40, 45, 50, 55]),  # threshold de entrada
    "CONF_HOLD_THRESHOLD":     choice([25, 30, 35, 40]),      # threshold de permanência
    "MIN_MODE_BARS":           choice([4, 6, 8, 10, 12]),     # candles mínimos no modo

    # ── Regime de mercado ─────────────────────────────────────────────────────
    "REGIME_ATR_LOW_PCT":      uniform(0.0015, 0.004),  # threshold de baixa volatilidade
    "REGIME_SLOPE_FLAT":       uniform(0.0005, 0.002),  # threshold de lateralização
}

# Restrição obrigatória — descartar combinações inválidas:
assert params["CONF_HOLD_THRESHOLD"] < params["CONF_THRESHOLD"]
assert params["MIN_PROFIT_TO_TRAIL"] >= params["STOP_LOSS_PERCENT"]
assert params["BREAKEVEN_TRIGGER_PCT"] <= params["MIN_PROFIT_TO_TRAIL"]
```

---

## LÓGICA DO BACKTEST (por combinação de parâmetros)

```python
def run_backtest(df5, df15, df1h, params, initial_capital=1000.0, fee_pct=0.001):
    """
    Backtest realista com MTF simulado.
    
    Fluxo por candle fechado (5min):
      1. Monta MtfContext usando df15 e df1h até o candle atual (sem look-ahead)
      2. Chama detect_market_regime(df5[:i], mtf) — obtém modos permitidos
      3. Chama calcular_scores_modo(df5[:i], mtf, modos_permitidos)
      4. Se max(scores) >= CONF_THRESHOLD e sem posição aberta → verifica entrada
      5. Entrada: chama is_market_safe e is_market_trending_up antes de abrir
      6. Gestão: trailing stop, breakeven, take profit parcial no candle de saída
      7. Fee aplicado na entrada e saída

    IMPORTANTE — sem look-ahead:
      - Preço de entrada = open do candle SEGUINTE ao sinal (realismo de execução)
      - Stop e trailing calculados sobre candles posteriores à entrada
      - MtfContext construído apenas com dados até o candle atual
    """
```

---

## MÉTRICAS A CALCULAR (por simulação)

```python
metrics = {
    # Obrigatórias
    "total_return_pct":    float,   # retorno % sobre capital inicial
    "max_drawdown_pct":    float,   # drawdown máximo em %
    "profit_factor":       float,   # soma ganhos / soma perdas absolutas
    "win_rate":            float,   # % de trades vencedores
    "sharpe_ratio":        float,   # retorno anualizado / std retornos diários
    "n_trades":            int,     # número total de trades
    "n_reversal":          int,     # trades no modo REVERSAL
    "n_pump":              int,     # trades no modo PUMP
    "n_standby_pct":       float,   # % do tempo em STANDBY (capital protegido)

    # Para análise de regime
    "reversal_win_rate":   float,
    "pump_win_rate":       float,
    "reversal_pf":         float,   # profit factor REVERSAL
    "pump_pf":             float,   # profit factor PUMP
}
```

---

## CRITÉRIO DE SELEÇÃO (função objetivo)

Não otimize para retorno máximo. Otimize para **robustez**:

```python
def objective(m):
    """
    Score composto que premia retorno, penaliza drawdown e exige n mínimo.
    Combinações com < 20 trades são descartadas (sem significância estatística).
    """
    if m["n_trades"] < 20:
        return -999.0
    if m["max_drawdown_pct"] < -30.0:
        return -999.0  # drawdown inaceitável
    if m["profit_factor"] < 1.0:
        return -999.0  # expectativa negativa

    score = (
        m["sharpe_ratio"]       * 0.35 +   # qualidade ajustada ao risco
        m["profit_factor"]      * 0.30 +   # consistência
        m["win_rate"]           * 0.20 +   # acertos
        m["n_standby_pct"]      * 0.15     # capital protegido quando não há sinal
    )
    # Penalidade proporcional ao drawdown
    score *= (1 - abs(m["max_drawdown_pct"]) / 100)
    return score
```

---

## VALIDAÇÃO OOS (apenas para o Top 10)

Após rankear as 500 simulações pelo `objective`:

1. Selecione o **Top 10** pelo score in-sample
2. Rode cada um **sem reotimização** no OOS (últimos 30%)
3. Calcule o **decay ratio** = `oos_sharpe / is_sharpe`
   - decay > 0.7 → parâmetros robustos
   - decay < 0.5 → overfitting, descartar
4. Selecione o candidato com **maior `oos_sharpe * decay_ratio`** como vencedor

---

## ANÁLISE ADICIONAL OBRIGATÓRIA

### A. Estabilidade por regime
Para o conjunto vencedor, quebrar a performance por período de regime:
```
Período lateral (ATR < 0.3%, slope flat) → win_rate, PF, n_trades
Período tendência (ATR > 0.3%, slope definido) → win_rate, PF, n_trades
```

### B. Walk-forward validation (3 janelas)
```
Janela 1: treino meses 1-4, teste mês 5
Janela 2: treino meses 2-5, teste mês 6
Janela 3: treino meses 3-6, teste mês 7
```
Reportar mean ± std do Sharpe nas 3 janelas de teste.

### C. Distribuição dos scores do Comandante v3
Histograma de `score_REVERSAL` e `score_PUMP` ao longo de todo o histórico:
- Quantos candles tiveram REVERSAL score > 45?
- Quantos candles tiveram PUMP score > 45?
- Distribuição dos scores nos trades que resultaram em win vs loss

---

## FORMATO DO RELATÓRIO FINAL

```
RELATÓRIO MONTE CARLO — AMTECHBOT v6.7 COMANDANTE v3
Simulações executadas: 500
Combinações válidas (n_trades >= 20, DD < 30%, PF > 1): N

TOP 5 IN-SAMPLE:
| Rank | Return | Sharpe | WinRate | PF  | MaxDD | n_trades | Params resumidos |
|------|--------|--------|---------|-----|-------|----------|-----------------|

TOP 5 VALIDAÇÃO OOS (dos top 10 IS):
| Rank | IS_Sharpe | OOS_Sharpe | Decay | OOS_Return | OOS_DD | Veredito |
|------|-----------|------------|-------|------------|--------|---------|

PARÂMETROS VENCEDORES (maior oos_sharpe * decay):
{dict completo dos params}

PERFORMANCE DETALHADA DO VENCEDOR:
  In-sample:  return=X%, sharpe=X, WR=X%, PF=X, MaxDD=X%, n=X
  Out-sample: return=X%, sharpe=X, WR=X%, PF=X, MaxDD=X%, n=X

ANÁLISE DE REGIME (vencedor, período completo):
  Lateral: WR=X%, PF=X, n=X trades, % tempo=X%
  Tendência: WR=X%, PF=X, n=X trades, % tempo=X%

WALK-FORWARD (3 janelas):
  Sharpe médio: X ± X
  Pior janela: X | Melhor janela: X

DISTRIBUIÇÃO SCORES COMANDANTE v3:
  REVERSAL > 45: X% dos candles | Precision win: X%
  PUMP > 45:     X% dos candles | Precision win: X%

RECOMENDAÇÃO FINAL:
  [Veredito sobre robustez dos parâmetros — pronto para produção ou não]
```

---

## ARQUIVOS PARA GERAR

- `monte_carlo_results.csv` — todas as 500 simulações com métricas e params
- `top10_oos_validation.csv` — validação OOS do top 10
- `winner_equity_curve.csv` — curva de equity do vencedor (IS + OOS concatenados)
- `winner_trades.csv` — todos os trades do vencedor com modo, entrada, saída, PnL

---

## NOTAS DE IMPLEMENTAÇÃO

1. Use `numpy.random.seed(42)` para reprodutibilidade
2. O MtfContext mínimo para backtest (sem API real):
```python
@dataclass
class MtfContext:
    h1_ok: bool = False
    m15_ok: bool = False
    h1_ema50: float = 0.0
    h1_ema200: float = 0.0
    h1_rsi: float = 50.0
    h1_slope: float = 0.0
    m15_ema20: float = 0.0
    m15_ema50: float = 0.0
    m15_slope: float = 0.0
```
3. Para cada candle i no backtest, construa o MtfContext usando os dados
   de df15 e df1h **até o timestamp do candle i** — sem look-ahead.
4. Limite o df5 slice a no máximo 500 candles para calcular indicadores
   (janela rolante) — evita recalcular EMA200 sobre 133k candles a cada step.
5. Paralelize as 500 simulações com `multiprocessing.Pool` ou `joblib.Parallel`
   para reduzir tempo de execução.

---

**Execute e retorne o relatório completo no formato acima.**
