# Changelog — AmTechBot (Bybit)

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).

## [6.8] — 2026-09-20

Correções pós-migração da CoinEx para a Bybit (spot, conta Unified Trading).
Primeiro ciclo completo (compra → registro → trailing → venda) validado em conta real.

### Corrigido

#### 1. Compra executada, mas posição não registrada (crítico)
- **Arquivo:** `bot_v6.py` — `_execute_buy`
- **Sintoma:** a ordem era aceita pela Bybit, mas o log registrava `❌ Compra ETHUSDT` e o dashboard
  mostrava "Sem posição aberta". Sem posição registrada, o bot não aplicava stop, trailing nem breakeven.
- **Causa:** a resposta era lida no formato da CoinEx (`resp.get("code") == 0`,
  `resp["data"]["filled_amount"]`). A Bybit v5 responde `{"retCode": 0, "result": {"orderId": ...}}`
  e não devolve preço médio nem quantidade preenchida.
- **Correção:** valida `retCode == 0` + `orderId`, consulta a execução real com `get_order_fill()` e só
  então grava a posição, usando a quantidade líquida (a taxa do spot é descontada do ETH recebido).
  Se a consulta falhar, a posição é registrada mesmo assim (saldo real ou estimativa) com log `CRITICAL`,
  porque a ordem já foi executada.

#### 2. Venda com o mesmo bug de formato de resposta (crítico)
- **Arquivo:** `bot_v6.py` — `place_sell_with_retry`
- **Sintoma:** mesmo padrão da compra. A venda executaria na Bybit, o bot acharia que falhou,
  repetiria a ordem (até 3 tentativas) e manteria a posição "aberta" na memória.
- **Correção:** valida `retCode == 0` + `orderId` e retorna na hora, sem retry. O preço de saída vem do
  preenchimento real; se a consulta falhar, usa o preço do ticker.

#### 3. `qty=0 após step` impedia qualquer venda (crítico)
- **Arquivo:** `bot_v6.py` — `round_qty`
- **Sintoma:** `❌ ETHUSDT: qty=0 após step` a cada ciclo; o bot não conseguia sair da posição.
- **Causa:** as casas decimais eram deduzidas de `str(step)`. Para `step = 0.00001`, o Python escreve
  `'1e-05'` (sem ponto), as casas viravam 0 e `round(0.00854, 0)` resultava em `0.0`.
- **Correção:** arredondamento para baixo com `Decimal`, sem depender da representação em texto do float.
- **Proteção adicional:** se o step ainda resultar em zero, o bot loga os valores
  (`intended`, `real`, `step`, `fast`) e tenta a venda com 6 casas decimais, em vez de desistir. Se a
  Bybit recusar, o `retCode`/`retMsg` real aparece no log.

#### 4. Dashboard mostrava o nível de trail errado
- **Arquivo:** `dashboard_server.py`
- **Sintoma:** o card da posição mostrava `Stop` e `Trail` com o mesmo valor (o stop evolutivo), enquanto o
  bot vendia pelo trail de ATR, mais alto.
- **Causa:** o trail de ATR (`max_price - ATR × 2.2`) não é gravado na posição.
- **Correção:** `trail_price` passa a ser o maior entre o trail de ATR e o `dynamic_stop` quando o trailing
  está ativo. Novo campo `trail_is_estimate`. É uma estimativa: o dashboard usa ATR(14) do gráfico e o bot
  usa as últimas 20 velas, então pode divergir por centavos do `ATR-Trail@` do `bot.log`.

### Adicionado

- **`get_order_fill()`** (`bybit_api.py`): consulta a execução de uma ordem por `orderId` (realtime →
  histórico) e devolve `qty_gross`, `qty_net` (descontada a taxa em ativo base), `avg_price`, `value`, `status`.
- **`get_recent_buy_avg_price()`** (`bybit_api.py`): preço médio das compras recentes que explicam uma
  quantidade em carteira (histórico de execuções da Bybit).
- **Adoção de posição órfã** (`bot_v6.py` — `_adopt_orphan_positions`, chamada no boot): se há ativo na
  carteira acima de `ADOPT_MIN_USD` (US$ 5) sem posição registrada, o bot registra a posição com stop e
  trailing normais, usando a média das compras recentes como preço de entrada (ou o preço atual se o
  histórico não estiver disponível). Log: `🧲 POSIÇÃO ÓRFÃ ADOTADA`.

### Alterado

- **`FEE_RATE_PER_SIDE`:** `0.002` (taxa da CoinEx) → `0.001` (taker spot padrão da Bybit, confirmado no
  histórico de ordens). Afeta apenas o PnL reportado.
- **Camada de IA confirmadora:** desativada (`AI_CONFIRM_ENABLED=0`) por timeouts recorrentes nas chaves
  gratuitas. As entradas por tick continuam usando `saldo × risco × AI_FAILSAFE_RISK_MULTIPLIER (0.6)`.

### Observações

- Sobra um resíduo mínimo de ETH após cada venda (< US$ 0,01): a quantidade é arredondada para baixo no
  passo do par e a taxa da compra é descontada do ETH. Está abaixo do limite de adoção e é ignorado.
- `BREAKEVEN_FEE_BUFFER = 0.008` foi calibrado com a taxa antiga da CoinEx e não foi alterado (decisão de
  estratégia, não de cálculo).
- `ATR_TRAIL_MULTIPLIER = 2.2` no dashboard espelha `ATR_STOP_MULTIPLIER` do `bot_v6.py`. Manter alinhados.

### Pendente

- Saídas por **stop-loss** ainda não foram exercitadas na Bybit em conta real (apenas saída por trailing).
- Rótulos "STOP -1.5% / TRAIL +1.5%" e linhas do gráfico no front-end não foram revisados.
- Mensagem de erro em `engine_context.py` ainda cita "chaves CoinEx" (apenas texto).

### Arquivos alterados

| Arquivo | Mudanças |
|---|---|
| `bot_v6.py` | compra, venda, `round_qty`, taxa, adoção de posição órfã |
| `bybit_api.py` | `get_order_fill`, `get_recent_buy_avg_price` |
| `dashboard_server.py` | `trail_price` e `trail_is_estimate` |
