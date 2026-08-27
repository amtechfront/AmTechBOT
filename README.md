# AmTechBOT ETH — Changelog v6.8

Correções feitas a partir da análise dos logs reais de produção
(`bot_darkpsy.log`, 21-27/ago). Todas mantêm o comportamento existente
onde não há um bug comprovado — nada foi "melhorado" por suposição.

---

## 1. Entrada comprando o topo do pump (`bot_signals.py`, `bot_v6.py`)

**Sintoma:** print do dashboard mostrando entrada em `PUMP_TICK` a
$2505.37, exatamente no topo do candle vertical, revertendo logo em
seguida.

**Causa:** o único filtro de "não perseguir movimento esticado"
(`VERTICAL_MAX_EXT_H1_EMA50`) mede distância até a EMA50 do gráfico de
**1 hora** — lenta demais pra reagir a um esticamento formado em poucos
minutos.

**Fix:** nova função `is_overextended_from_tick_low()` em
`bot_signals.py`, que mede a extensão do preço contra a mínima recente
do próprio gráfico de tick (15s). Chamada nos dois caminhos de entrada
(`PUMP_TICK` e `PUMP_TICK_VERTICAL`) em `bot_v6.py`.

**Exceção adicionada a pedido:** o gate NÃO bloqueia quando o sinal veio
via GRIND (`detect_pump_vertical` retornando `via_grind=True`, movimento
sustentado por vários candles) ou quando a força já é `muito_forte`
(aceleração/volume/momentum bem acima do mínimo — ex: pump de 18%).
Só trava a rajada isolada e já esgotada.

---

## 2. Atraso na confirmação de IA travando a ordem (`bot_v6.py`)

**Sintoma:** sinal de `PUMP_TICK` detectado a $2490.91, ordem só saiu
15s depois a $2505.37 — o preço correu ~0.6% enquanto o bot esperava
`ai_future.get(timeout=AI_CONFIRM_TIMEOUT_S)`.

**Fix (parcial, depois substituído — ver item 4):** a compra passou a
executar imediatamente com o multiplicador de risco conservador padrão
(`AI_FAILSAFE_RISK_MULTIPLIER`), e a IA só atualizava
dashboard/estado depois, via callback em background.

---

## 3. `'_Future' object has no attribute 'add_done_callback'` (`bot_v6.py`)

**Causa:** o objeto retornado por `get_ai_confirmation_async()` é uma
implementação própria (`_Future` do `bot_ai_confirm.py`), não
`concurrent.futures.Future` — não tem `add_done_callback`.

**Fix:** trocado por `threading.Thread(...)` chamando `.get()` em
background. (Depois removido de vez — ver item 4.)

---

## 4. IA removida dos caminhos de TICK (`bot_v6.py`)

**Motivo:** em produção a IA quase sempre estourava timeout (15s) ou
503 nos 3 provedores — não confirmava nada a tempo de fazer diferença,
e virou puro overhead (thread + chamada HTTP) sem efeito real na
decisão, já que a entrada não depende mais dela (item 2).

**Fix:** removida a chamada de IA de `PUMP_TICK` e
`PUMP_TICK_VERTICAL`. Entra direto com `AI_FAILSAFE_RISK_MULTIPLIER`.
A IA continua ativa **só** no caminho de candle de 5min
(`BREAKOUT`/`REVERSAL`), onde há mais tempo de sobra pra ela responder.

---

## 5. Breakeven — bug real de `BREAKEVEN→LOSS` (`bot_v6.py`)

**Sintoma:** vários trades saindo com o rótulo "BREAKEVEN" mas PnL
líquido negativo (ex: 29/jul 21:20, trigger 0.30%, loss 5s depois).

**Causa raiz:** `BREAKEVEN_TRIGGER_MIN_PCT` (0.3%) podia ficar **abaixo**
de `BREAKEVEN_FEE_BUFFER` (0.6% então). Quando isso acontecia, o
breakeven armava com o stop **acima** do preço atual — nascia furado e
vendia no prejuízo no tick seguinte.

**Fix:**
- `BREAKEVEN_FEE_BUFFER`: 0.6% → 0.8% (cobre taxa roundtrip + slippage
  observado no log).
- `BREAKEVEN_TRIGGER_MIN_PCT`: 0.3% → 1.0% (agora sempre ≥ o buffer,
  eliminando a possibilidade estrutural do bug).
- Slider do dashboard (`security.py`, `CONFIG_RULES`) alinhado: piso
  também subiu de 0.3% para 1.0%, pra não deixar o usuário configurar
  um valor que o bot ia ignorar por baixo do capô.

## 5b. Ratchet do breakeven travando lucro cedo demais

- `BREAKEVEN_RATCHET_ARM_BUFFER_PCT`: 0.15% → 0.08% — deixa o ratchet
  começar a proteger lucro mais cedo em vez de esperar o preço rodar
  mais antes de ativar.
- Removido o "duplo aperto" do `momentum_fraco`: antes ele reduzia o
  trigger de entrada **e** encolhia a distância do ratchet ao mesmo
  tempo. Agora só deixa o trigger mais sensível; a distância do ratchet
  já ativo não encolhe mais junto (pausa passageira ≠ reversão).

---

## 6. `VELOCITY_STOP` com perdas inconsistentes (-0.06% a -1.48%) (`bot_v6.py`)

**Causa:** `place_sell_with_retry()` sempre fazia
`safe_cancel_orders()` + `time.sleep(0.5)` antes de vender — inclusive
no velocity crash, onde cada décimo de segundo de atraso conta porque
o preço ainda está caindo rápido.

**Fix:** novo parâmetro `fast=True` em `place_sell_with_retry()`, que
pula o cancelamento+sleep. Usado só no caminho de `VELOCITY_STOP`; os
demais (breakeven, trail, TP parcial) continuam com o cancelamento
normal.

---

## 7. Debug de REVERSAL mostrando critérios errados (`bot_v6.py`)

**Sintoma:** log mostrava `score=3/4` mas o detalhamento logo abaixo
mostrava só 1 de 5 condições com ✅ — parecia bug de cálculo do score.

**Causa real:** o bloco de debug recalculava condições estáticas
(`RSI<=42`, `EMA20<EMA50`, `VOL>=0.5x`, `MACD>0`, `BB_low`) que **não
correspondem** aos critérios reais de `score_reversal()` em
`bot_signals.py` — que pontua cruzamentos/padrões (RSI virando pra
cima, engolfo de alta, pavio de martelo, cruzamento de MACD, toque na
banda inferior, spike de preço+volume). O score em si sempre esteve
certo; o log de diagnóstico é que mentia sobre o motivo.

**Fix:** debug reescrito pra calcular e mostrar exatamente os mesmos
critérios de `score_reversal()`, com o peso de cada um.

---

## 8. Crash `AttributeError: 'NoneType' object has no attribute 'strip'` (`bot_ai_confirm.py`)

**Causa:** quando o provedor retorna `content: null` (resposta vazia,
recusada, ou filtrada), `resp.json()["choices"][0]["message"]["content"].strip()`
quebrava com erro genérico, mascarado pelo `except Exception` — o log
não dizia o que realmente aconteceu.

**Fix:** checagem explícita de `content is None` e de `choices` vazio,
com log específico e o mesmo cooldown de sobrecarga
(`KEY_COOLDOWN_OVERLOAD_S`), em vez de estourar exceção genérica.

---

## 9. Chaves de IA esgotando com frequência (`bot_ai_confirm.py`)

**Causa:** `"Worker local total request limit reached (16/16)"` é
limite de **concorrência compartilhada no servidor do provedor**
(comum em tiers gratuitos) — não resolve rotacionando mais chaves,
porque o limite é do lado deles.

**Fix:**
- `KEY_COOLDOWN_OVERLOAD_S`: 300s → 900s — 5 minutos não era tempo
  suficiente pro slot liberar (log mostrava o mesmo provedor esgotando
  de novo pouco depois); 15min reduz quantas vezes o bot volta a bater
  num endpoint que já sabe que está cheio.
- `max_attempts_per_provider`: 2 → 1 — numa sobrecarga de concorrência,
  a segunda tentativa na mesma chave raramente ajuda (o slot continua
  cheio) e só queima `AI_CONFIRM_TIMEOUT_S` de novo à toa. Cai mais
  rápido pro próximo provedor.

**Limitação:** isso reduz o barulho e o desperdício de tempo, mas não
elimina o esgotamento em si — é um limite de infraestrutura do lado do
provedor. Se acontecer com frequência muito alta, a solução real é
usar uma chave paga/dedicada em vez do tier gratuito/community.

---

## 10. Refatoração de duplicação (`bot_v6.py`)

Sem mudança de comportamento — só organização. Extraídos:
- `_notify_sell_safe()` — bloco de notificação Telegram que se repetia
  4x idêntico.
- `_close_full_position()` — fecha posição com cooldown/penalty (usado
  por VELOCITY CRASH e STOP/BREAKEVEN normal).
- `_close_trail_position()` — fecha via TRAIL_ATR, mantido separado de
  propósito porque esse caminho não aplica cooldown nem reclassifica
  por loss no código original.

~140 linhas de duplicação removidas.

---

## Arquivos alterados

| Arquivo | Mudanças |
|---|---|
| `bot_signals.py` | `is_overextended_from_tick_low()` (novo), `detect_pump_vertical()` retorna `(ok, info)` com `via_grind`/`muito_forte` |
| `bot_v6.py` | gates de entrada, remoção da IA no TICK, fix breakeven/ratchet, `fast=True` no velocity stop, debug de REVERSAL corrigido, refatoração de duplicação |
| `bot_ai_confirm.py` | fix do `content: null`, cooldown de overload 300s→900s, `max_attempts_per_provider` 2→1 |
| `security.py` | piso do slider `breakeven_trigger_pct` 0.3%→1.0% (alinhado ao `bot_v6.py`) |

## Não alterado (fora do escopo desta sessão)

- `db_manager.py`, `dashboard_server.py`, `config.py` — revisados, sem
  bugs identificados relacionados aos sintomas reportados.
- O `while True` principal do `run_bot()` ainda é um loop grande (scan
  de entrada + gestão de posição juntos). Quebrar em funções
  (`scan_pump_entries()`, `manage_open_position()`) é o próximo passo
  natural de organização, mas foi deixado de fora por mexer em muito
  estado compartilhado (`positions`, `cooldown_until`, `mtf_tick`) — o
  risco de bug sutil é maior que o ganho de organização nesta rodada.
