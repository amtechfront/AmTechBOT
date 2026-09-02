# AmTechBOT ETH — Changelog

Correções feitas a partir da análise de logs reais de produção
(`bot_darkpsy.log`) e do histórico de trades (`amtechbot_historico_total.csv`).
Cada item referencia o trade/log real que expôs o problema — nada aqui foi
"melhorado" por suposição sem evidência.

---

## `bot_signals.py`

### 1. Entrada comprando o topo do pump
**Sintoma:** entrada em `PUMP_TICK` a $2505.37, exatamente no topo do candle
vertical, revertendo em seguida.
**Causa:** único filtro de extensão (`VERTICAL_MAX_EXT_H1_EMA50`) usa EMA50
de 1h — lenta demais pra um esticamento de poucos minutos.
**Fix:** nova função `is_overextended_from_tick_low()` — mede extensão
contra a mínima recente do próprio gráfico de tick (15s). Ignorada quando o
sinal é `via_grind` (movimento sustentado) ou `muito_forte` (ex: pump de
18%), pra não travar um pump real.

### 2. `detect_pump_vertical()` não expunha o motivo da confirmação
**Fix:** retorno mudou de `bool` para `tuple[bool, dict]` — `info` inclui
`via_grind` e `muito_forte`, usados pelos gates acima e pelo Comandante.
**⚠️ Breaking change:** todo call site precisa desempacotar a tupla.

### 3. Debug de REVERSAL mostrando critérios que não existem
**Sintoma:** log mostrava `score=3/4` mas o detalhamento logo abaixo mostrava
só 1 de 5 condições ✅ — parecia bug de cálculo.
**Causa real:** o bloco de debug recalculava condições estáticas (`RSI<=42`,
`EMA20<EMA50` etc.) que não têm nada a ver com os critérios reais de
`score_reversal()` (cruzamentos/padrões: RSI virando, engolfo, martelo, MACD,
banda, spike). O score sempre esteve certo; o log mentia sobre o motivo.
**Fix:** debug reescrito pra refletir exatamente os critérios de
`score_reversal()`.

### 4. Comandante — confiança congelada mesmo após stops repetidos
**Sintoma real (log 20-21/ago):** "PUMP confiança=90" por horas seguidas,
enquanto 2 stops seguidos aconteciam no mesmo regime.
**Fix:** `definir_modo_operacional()` ganhou parâmetro `em_stop_penalty:
bool`. Quando `True`, aplica multiplicador 0.75 na confiança final — regime
que já causou stop recente fica menos confiável.
**⚠️ Breaking change:** assinatura da função mudou (parâmetro novo,
opcional com default `False` — compatível com chamadas antigas).

### 5. Peso PUMP/REVERSAL ajustado com amostra pequena demais
**Causa:** `atualizar_pesos_por_performance()` só exigia 3 trades pra sair do
prior neutro (0.5) — 2/3 vs 1/3 já quase batia no limite só por ruído.
**Fix:** mínimo subiu de 3 para 8 trades.

---

## `bot_v6.py`

### 6. Atraso de 15s na confirmação de IA travando a ordem
**Sintoma:** sinal detectado a $2490.91, ordem só saiu 15s depois a
$2505.37 (preço correu 0.6% enquanto esperava
`ai_future.get(timeout=AI_CONFIRM_TIMEOUT_S)`).
**Fix (item 6) → substituído pelo item 7:** entrada passou a executar
imediato; IA só atualizava estado em background.

### 7. IA removida dos caminhos de TICK
**Motivo:** em produção a IA quase sempre estourava timeout/503 — não
confirmava a tempo de fazer diferença, virou overhead sem efeito real.
**Fix:** `PUMP_TICK`/`PUMP_TICK_VERTICAL` não chamam mais
`get_ai_confirmation_async()`. Entra direto com `AI_FAILSAFE_RISK_MULTIPLIER`.
IA continua ativa só no caminho de 5min (mais tempo de sobra).

### 8. `'_Future' object has no attribute 'add_done_callback'`
**Causa:** `_Future` do `bot_ai_confirm.py` não é `concurrent.futures.Future`.
**Fix:** removido de vez junto com o item 7 (não sobrou nenhum
`add_done_callback`/`threading.Thread` nos caminhos de TICK).

### 9. Breakeven armando com stop acima do preço atual (`BREAKEVEN→LOSS`)
**Sintoma real (log 29/jul 21:20):** trigger armou a 0.30%, stop nasceu em
$2350.20 (acima do preço $2345.06 no momento) — vendeu no prejuízo 4s depois,
com o rótulo "BREAKEVEN".
**Causa raiz:** `BREAKEVEN_TRIGGER_MIN_PCT` (0.3%) podia ficar abaixo de
`BREAKEVEN_FEE_BUFFER` (0.6% na época).
**Fix:** `BREAKEVEN_FEE_BUFFER` 0.6%→0.8%; `BREAKEVEN_TRIGGER_MIN_PCT`
0.3%→1.0% (sempre ≥ o buffer, elimina o bug estruturalmente).

### 10. Ratchet do breakeven travando lucro cedo demais + duplo aperto
- `BREAKEVEN_RATCHET_ARM_BUFFER_PCT`: 0.15%→0.08%.
- Removido duplo aperto do `momentum_fraco` (reduzia trigger E distância do
  ratchet ao mesmo tempo) — agora só o trigger fica mais sensível.

### 11. `VELOCITY_STOP` com perdas inconsistentes (-0.06% a -1.48%)
**Causa (1ª camada):** `place_sell_with_retry()` sempre fazia
`safe_cancel_orders()+sleep(0.5)` antes de vender, mesmo em crash.
**Fix (1ª camada):** parâmetro `fast=True` pulando cancelamento+sleep.
**Causa real (2ª camada, achada depois):** log mostrou 4-6s consistentes
entre detecção e execução MESMO com `fast=True` — o gargalo real eram 2
chamadas de API síncronas (`get_step_size`, `get_real_position_qty`) antes
da venda.
**Fix (2ª camada):** `get_step_size()` cacheado (stepSize não muda em
runtime); modo `fast` pula `get_real_position_qty()` e confia em
`pos["quantity"]` local.

### 12. STOP PENALTY cosmética nos caminhos de TICK
**Sintoma real (log 20-21/ago):** stop às 22:15 com penalidade "60min"
anunciada no log; nova entrada `PUMP_TICK` 33min depois sem nenhum filtro
extra, resultando em outro stop de -2%.
**Causa:** `_in_stop_penalty()`/`_effective_score_min()` só eram checados no
caminho REVERSAL (score-based) — nunca em `PUMP_TICK`/`VERTICAL`.
**Fix:** durante penalidade ativa, TICK só entra se `muito_forte`/`via_grind`.

### 13. Comandante nunca consultado pelos caminhos de TICK
**Achado:** a maioria das entradas reais (TICK) rodava cega ao regime que o
Comandante já tinha concluído (5min).
**Fix:** bloqueia `PUMP_TICK`/`VERTICAL` quando `_current_mode[symbol] ==
"REVERSAL"` (contradição clara), exceto se `muito_forte`/`via_grind`.
Chamada de `definir_modo_operacional()` passou a incluir
`em_stop_penalty=_in_stop_penalty(symbol)`.

### 14. `ModuleNotFoundError: pandas` em produção
**Causa:** não é bug de código — ambiente/interpretador errado rodando o
bot (ver fix em `bot_watcher.py`, item 17).

---

## `bot_ai_confirm.py`

### 15. Crash `AttributeError: 'NoneType' object has no attribute 'strip'`
**Causa:** `content: null` na resposta de um provedor (resposta
vazia/filtrada) quebrava em `.strip()`, mascarado por `except Exception`
genérico.
**Fix:** checagem explícita de `content is None` e `choices` vazio, com log
específico e mesmo cooldown de sobrecarga.

### 16. Chaves de IA esgotando com frequência
**Causa:** `"Worker local total request limit reached"` é limite de
concorrência do SERVIDOR do provedor — não resolve com mais chaves.
**Fix:** `KEY_COOLDOWN_OVERLOAD_S` 300s→900s;
`max_attempts_per_provider` 2→1 (retry na mesma chave raramente ajuda numa
sobrecarga de concorrência).
**Limitação conhecida:** reduz o desperdício, não elimina o esgotamento em
si (limite é de infraestrutura do provedor).

---

## `bot_watcher.py`

### 17. "1/2 bots ativos" no Telegram com apenas 1 esperado
**Causa raiz:** `start_bot()` usava `"python"` genérico do PATH — se esse
Python não fosse o venv com as dependências instaladas, o processo crashava
imediato (`ModuleNotFoundError: pandas`), entrava em backoff exponencial e
ficava preso pra sempre como "não vivo" na lista `active`, gerando a
contagem `ativos=1/2`.
**Fix:** `BOT_PYTHON = os.environ.get("BOT_PYTHON") or sys.executable` —
caminho explícito em vez de depender de resolução de PATH (que já quebrou
2x: 1ª vez apontando pro Python do Hermes, 2ª vez pro "python" genérico).
**Ação manual necessária:** limpar o estado torto no banco —
`SELECT id, username, bot_enabled FROM users;` e desativar manualmente
qualquer conta que não devia estar com `bot_enabled=1`.

---

## `security.py`

### 18. Piso do slider de breakeven dessincronizado do código real
**Causa:** `CONFIG_RULES["breakeven_trigger_pct"]` permitia 0.3%–5%, mas o
`bot_v6.py` já forçava piso de 1.0% (item 9) — usuário podia configurar um
valor que o bot ignorava silenciosamente.
**Fix:** piso do slider alinhado: 1.0%–5%.

---

## `coinex_api.py`

### 19. Painel "Inteligência de Mercado" media a janela de tempo errada
**Causa:** `fetch_market_intelligence()` calculava tudo a partir de UM
ticker de 24h — "trend" era só `last > open do dia`, "whale_activity" era
`volume do dia > 5000` (não detectava ordem grande nenhuma), "fear_greed"
era espelho de "buy_pressure". Nada no timeframe do bot (tick/5min).
**Fix — reescrita completa:**
- `trend`/`momentum`: candles de 5min (EMA9 vs EMA21, ATR-proxy) — mesmo
  timeframe do Comandante.
- `buy_pressure`: profundidade real do order book (`/v2/spot/depth`),
  schema confirmado na doc oficial (`data.depth.{bids,asks}`).
- `whale_activity`: trade individual real ≥ `WHALE_TRADE_USD` ($50k, chutado
  — calibrar) via `/v2/spot/deals`, agora com direção (`side`: buy/sell).
- `fear_greed`: composto (RSI 50% + buy_pressure 50%), 5 faixas em vez de 2.
- `volume_usd` (campo novo): volume real 24h em USDT (`value` do ticker).

### 20. `volume_ratio` nunca foi um ratio de verdade
**Sintoma:** gauge "VOL RATIO" mostrando `4508761.01x`.
**Causa:** campo sempre guardou volume bruto (primeiro em ETH, depois em
USDT no fix do item 19) — o frontend sempre esperou um multiplicador
(1x, 2x...), nunca foi calculado como tal.
**Fix:** `volume_ratio` = volume do candle atual (5min) / média dos últimos
20 — mesmo cálculo que `vol_crescendo` já usa em `bot_signals.py`.

---

## `dashboard.js`

### 21. Suporte/Resistência visual no gráfico
**Novo:** `calcSupportResistance()` — detecção de pivôs locais (lookback 6
candles) com clustering (agrupa toques a <0.15% de distância, ranqueia por
força/nº de toques). Renderizado via `createPriceLine` (Lightweight
Charts), mesma linguagem visual de TP/STOP/BREAKEVEN já existentes.
**Escopo:** puramente visual — não alimenta nenhuma decisão de trading
ainda (bot não consulta esses níveis).

---

## Resumo de arquivos alterados

| Arquivo | Nº de fixes | Breaking changes |
|---|---|---|
| `bot_signals.py` | 5 | `detect_pump_vertical()` retorna tupla; `definir_modo_operacional()` tem parâmetro novo |
| `bot_v6.py` | 9 | nenhum (só internos) |
| `bot_ai_confirm.py` | 2 | nenhum |
| `bot_watcher.py` | 1 | requer variável de ambiente `BOT_PYTHON` (opcional, tem fallback) |
| `security.py` | 1 | slider mais restritivo (config existente abaixo de 1.0% precisa ser resalva) |
| `coinex_api.py` | 2 | `fetch_market_intelligence()` retorna campo novo `volume_usd`; `volume_ratio` mudou de significado |
| `dashboard.js` | 1 | nenhum |

## Ação manual necessária antes/depois do deploy

1. Rodar `SELECT id, username, bot_enabled FROM users;` e corrigir contas
   com `bot_enabled=1` indevido (item 17).
2. Confirmar qual Python tem `pandas` instalado e exportar `BOT_PYTHON`
   antes de subir o `bot_watcher.py` (ou rodá-lo já dentro do venv certo).
3. Limpar `__pycache__` de `app/bot/` e `app/` antes do primeiro restart
   pós-deploy, pra evitar bytecode antigo.
4. Calibrar `WHALE_TRADE_USD` (item 19) observando `/v2/spot/deals` reais
   por alguns dias — 50k é estimativa inicial.
5. Qualquer usuário com `breakeven_trigger_pct` salvo abaixo de 1.0% no
   banco (de antes do item 18) deve resalvar a config pra respeitar o novo
   piso.

## Não alterado (fora do escopo desta sessão)

- `db_manager.py`, `dashboard_server.py`, `config.py` — revisados, sem bugs
  identificados relacionados aos sintomas reportados.
- O `while True` principal do `run_bot()` em `bot_v6.py` ainda é um loop
  grande (scan de entrada + gestão de posição juntos). Refatoração de
  duplicação já feita (helpers `_notify_sell_safe`, `_close_full_position`,
  `_close_trail_position`); quebra funcional maior (`scan_pump_entries()`,
  `manage_open_position()`) ficou fora por mexer em muito estado
  compartilhado — risco maior que o ganho de organização nesta rodada.
- Stop protetivo na exchange (ordem stop-limit nativa da CoinEx,
  independente do bot estar rodando) — discutido, não implementado.
  Continua sendo o maior risco estrutural em aberto: toda proteção hoje
  depende do processo Python estar de pé e respondendo a tempo.
