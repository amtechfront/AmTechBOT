# Relatório de Estratégia — AmtechBot v6.6
**ETH/USDT · CoinEx Spot · Período: Abr–Mai 2026**

---

## 1. Visão Geral da Estratégia

O bot opera em **reversão de tendência de curto prazo** no par ETH/USDT. A lógica central é identificar pontos de exaustão vendedora após quedas no 5min, confirmar o contexto nos timeframes superiores (15min e 1h) e entrar com gestão de risco adaptativa.

**Tipo:** Swing intraday (4h–17h de duração média)
**Mercado alvo:** ETH/USDT em fase lateral ou recuperação
**Capital por trade:** até 95% do saldo disponível (1 trade simultâneo)

---

## 2. Arquitetura de Filtros (Hierarquia de Veto)

```
1h   →  EMA50 > EMA200           (tendência macro positiva)
         Slope EMA50 não negativo  (sem queda acelerada)
          ↓ VETO se falhar
15min →  EMA20 > EMA50           (momentum de curto prazo positivo)
         Slope EMA20 >= 0          (estabilizando ou subindo)
          ↓ VETO se falhar
5min  →  Score de reversão ≥ 3   (sinal técnico no gatilho)
         is_market_safe()          (filtros RSI, ATR, EMA200)
          ↓ EXECUTA se tudo aprovado
```

Cada camada tem **poder de veto total** — se o 1h estiver em downtrend, nenhum sinal do 5min é executado, independente do score.

---

## 3. Score de Reversão (0–12 pontos)

O score avalia a qualidade do ponto de entrada no 5min. Mínimo para entrada: **3 pontos** (5 em período de penalidade pós-STOP).

| Critério | Pontos | Descrição |
|---|---|---|
| RSI < 42 virando para cima | +2 | Saída de sobrevenda com momentum |
| Bullish engulfing | +2 | Candle de alta engole o candle de baixa anterior |
| Hammer (rejeição de mínima) | +2 | Sombra inferior > 2x o corpo |
| MACD cruzando para cima | +2 | Linha MACD cruza acima da signal |
| Preço na BB inferior | +1 | Preço tocando ou abaixo da banda inferior |
| Impulso com volume | +3 | Move de +0.3% nas últimas 3 barras com volume 1.5x acima da média |

---

## 4. Filtros de Segurança (is_market_safe)

Aplicados **após** o score, antes da ordem:

| Filtro | Condição de bloqueio |
|---|---|
| Tendência macro | Preço < EMA200(5min) × 0.995 |
| Tendência curto prazo | EMA20(5min) < EMA50(5min) — modo REVERSAL |
| Exaustão vendedora | RSI ≥ 45 (padrão) ou ≥ 38 (pós-STOP) |
| Volatilidade excessiva | ATR% > 3.0% |
| Sobrecompra | RSI > 80 |

Cada bloqueio gera log de auditoria com os valores exatos de EMA20, EMA50, RSI e ATR.

---

## 5. Gestão de Risco por Trade

### Stop Loss
- **Base:** `STOP_LOSS_PERCENT = 1.5%`
- **Dinâmico (ATR-based):** `stop = max(1.5%, ATR% × 1.5)` com cap em `3.0%`
- Calculado no momento da entrada e persistido no banco

### Breakeven (novo em v6.5)
- Ativado quando lucro ≥ **+0.8%**
- Stop movido para `entrada + 0.2%` (cobre taxas de taker)
- Garante que trades positivos não fechem no prejuízo

### Trailing Stop
- Ativado quando lucro ≥ **+1.5%**
- Offset: **0.8%** abaixo da máxima atingida
- Se breakeven ativo: trailing nunca fica abaixo do preço de breakeven

### Take Profit Parcial
- Gatilho: **+2.5%** de lucro
- Quantidade: **50%** da posição vendida
- Resto segue com trailing stop

---

## 6. Cooldown Pós-STOP

Após um STOP, dois mecanismos de proteção:

| Mecanismo | Duração | Efeito |
|---|---|---|
| Cooldown base | 6 minutos | Bloqueia qualquer nova entrada |
| Penalidade de score | 60 minutos | Score mínimo eleva de 3 → 5 e RSI < 38 exigido |

---

## 7. Performance Histórica (7 trades fechados)

| Métrica | Valor | Avaliação |
|---|---|---|
| Win Rate | **71.4%** | ✅ Sólido — acima do breakeven de 67% |
| Expectativa matemática | **+0.32% por trade** | ✅ Positiva |
| Risk/Reward (R:R) | **0.71:1** | ⚠️ Abaixo de 1:1 — risco de drawdown |
| Avg win | **+1.03%** | — |
| Avg loss | **-1.44%** | — |
| Duração média win | **8.4h** | Movimento real de 1h/4h confirmado |
| Duração média loss | **6.6h** | — |
| PnL total | **+$0.63** | Amostra pequena |

### Por Score de Entrada

| Score | Trades | Wins | Win Rate | Observação |
|---|---|---|---|---|
| Score 3 | 4 | 4 | **100%** | ✅ Todos os wins |
| Score 4 | 3 | 1 | **33%** | ❌ Ambos os stops foram score=4 |

**Insight crítico:** score alto (4) não é melhor que score baixo (3). Os dois stops aconteceram exatamente com score=4, em contextos onde o 1h/15min estavam em downtrend — contexto que o filtro MTF do v6.6 agora bloqueia.

---

## 8. Pontos Fortes

- **Trailing stop funciona:** todos os wins saíram por TRAIL — a mecânica de proteção de lucro está correta
- **Filtros MTF (v6.6):** os 2 stops históricos teriam sido bloqueados pelo filtro de 1h/15min
- **Breakeven (v6.5):** elimina o risco de devolver lucro de trades que já estiveram positivos
- **Stop dinâmico ATR:** evita ser estopado por ruído em candles de alta volatilidade

---

## 9. Pontos de Atenção

### R:R 0.71:1 — o maior risco estrutural
Com R:R abaixo de 1, o bot precisa manter WR > 58% indefinidamente para ser lucrativo. Uma sequência de 3–4 losses seguidos pode apagar semanas de ganhos. As melhorias do v6.5 (breakeven) devem elevar o R:R para ~0.85:1 ao cortar as perdas máximas.

### Amostra pequena (7 trades)
7 trades são estatisticamente insuficientes para conclusões definitivas. O WR de 71% pode ser sorte em janela curta. Recomendado: avaliar após 30+ trades para ter significância estatística.

### Score 4 = alerta, não confiança extra
O dado histórico sugere que score alto pode indicar falso positivo em mercado trending. O filtro MTF mitiga isso, mas vale monitorar se a correlação persiste nos próximos trades.

---

## 10. Melhorias Implementadas (v6.5 → v6.6)

| Versão | Melhoria | Impacto esperado |
|---|---|---|
| v6.5 | Breakeven em +0.8% | Elimina devolver lucro de trades positivos |
| v6.5 | Stop dinâmico ATR | Menos stops por ruído em mercados voláteis |
| v6.5 | Cooldown pós-STOP 60min | Evita reentrada precipitada após perda |
| v6.5 | Filtro RSI < 45 | Garante exaustão vendedora real antes de entrar |
| v6.5 | Filtro EMA20 < EMA50 | Bloqueia reversões contra tendência de curto prazo |
| v6.6 | MTF 1h + 15min | Veto estrutural — os 2 stops históricos seriam bloqueados |
| v6.6 | Score ajustado RSI < 42 | Harmonizado com filtro RSI < 45 do is_market_safe |

---

*Relatório gerado automaticamente com base no código `bot_v6.py` e nos 7 trades do histórico real.*
*Próxima revisão recomendada: após 30 trades acumulados.*
