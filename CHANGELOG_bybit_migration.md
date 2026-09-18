# CHANGELOG — Migração CoinEx → Bybit + Filtro anti-VELOCITY_STOP

**Data:** Setembro/2026
**Motivo:** CoinEx encerrou o mercado à vista em 29/09/2026 (fechamento de
atividades anunciado); migração obrigatória de exchange antes do prazo.
Aproveitado o mesmo ciclo para aplicar uma correção de filtro de entrada
identificada por análise de dados dos trades históricos.

---

## 1. Migração de exchange: CoinEx → Bybit

### 1.1 Novo módulo: `app/api/bybit_api.py`
Substitui `app/api/coinex_api.py`. Reescrito duas vezes:
- **v1**: assinatura HMAC manual (espelhando a estrutura do `coinex_api.py`).
- **v2 (versão final)**: reescrito usando o SDK oficial **`pybit`**
  (`pybit.unified_trading.HTTP`), eliminando risco de bug na assinatura de
  requisições — quem mantém a lógica de auth agora é a própria Bybit.

Mantém as mesmas assinaturas/formato de retorno das funções que
`coinex_api.py` expunha, para troca "plug and play":
`fetch_candles`, `get_balance`, `place_market_order`, `cancel_all_orders`,
`get_position`, `get_symbol_info`, `get_symbol_price`,
`fetch_market_intelligence`.

**Dependência nova:** `pip install pybit`

**Whitelist de segurança preservada:** `ALLOWED_MARKETS = {"ETHUSDT"}` e
`MarketNotAllowedError` — nenhuma ordem é enviada à exchange para
qualquer mercado fora do whitelist, mesma proteção que existia na
versão CoinEx.

### 1.2 `app/api/config.py`
- Removidas as constantes `BASE_URL`, `BASE_URL_V1`, `BASE_URL_V2`
  (específicas da CoinEx, sem uso após a remoção de `coinex_api.py`).
- Adicionado `BYBIT_TESTNET` (bool). Usado durante a migração como
  `True` para validar contra a testnet da Bybit; **definido como
  `False` na versão final** (produção, `api.bybit.com`), usando chave
  gerada em bybit.com (não testnet.bybit.com — são contas/chaves
  totalmente separadas).

### 1.3 `app/dashboard/dashboard_server.py`
- Import trocado: `from app.api.coinex_api import ...` →
  `from app.api.bybit_api import ...`.
- `INSERT` de credenciais novas grava `exchange='bybit'` (era
  `'coinex'`). **Atenção:** linhas já existentes na tabela
  `api_credentials` com `exchange='coinex'` não são migradas
  automaticamente pelo `UPDATE` (que só toca `api_key`/`secret_key`) —
  rodar manualmente se necessário:
  ```sql
  UPDATE api_credentials SET exchange = 'bybit' WHERE user_id = <id>;
  ```
- Schema padrão da tabela (`CREATE TABLE IF NOT EXISTS`) atualizado:
  `exchange TEXT NOT NULL DEFAULT 'bybit'`.
- Endpoint `/auth/market_ticker` (ticker ETH/BTC/SOL) reescrito para
  usar `GET /v5/market/tickers?category=spot` da Bybit em vez do
  endpoint v1 da CoinEx — agora usa o campo `price24hPcnt` que a
  Bybit já entrega pronto, em vez de calcular a variação manualmente.
- Ticker principal (`market_ticker`, usado na faixa VAR/ÍNDICE/
  MÁX/MÍN/VOL do topo do gráfico) — mesma troca de endpoint.
- Docstrings/comentários que citavam "CoinEx" atualizados para "Bybit".
- **Correção de bug de ordem de colunas** (ver seção 2 abaixo).

### 1.4 `app/dashboard/dashboard.js`
- Mensagem de teste de conexão: "Testando conexão com a CoinEx..." →
  "...com a Bybit...".
- Fallback do dropdown de exchange: `data.exchange || 'coinex'` →
  `|| 'bybit'`.
- **Bug corrigido (não relacionado à migração, mas descoberto durante
  ela):** erros de validação retornados pelo backend em
  `data.errors` (formato array/objeto) eram descartados — o front só
  lia `data.message`/`data.error` (singular). Agora concatena e exibe
  `data.errors` também, então falhas de validação (ex: chave muito
  curta) aparecem de verdade na tela em vez do texto genérico
  "Erro ao salvar credenciais.".

### 1.5 `app/dashboard/dashboard.html`
- Os dois `<select id="cfg_exchange">` (desktop e mobile) trocaram
  `<option value="coinex">CoinEx</option>` por
  `<option value="bybit">Bybit</option>`.
- Título do terminal da aba API Settings: "API SETTINGS — COINEX" →
  "— BYBIT".

### 1.6 `app/security.py`
- `validate_credentials()`: limiar mínimo de `api_key` reduzido de
  **20 para 15 caracteres**. Motivo: chaves de API da Bybit costumam
  ter ~18 caracteres, mais curtas que as da CoinEx (32+); o limiar
  antigo rejeitava chaves válidas da Bybit. `secret_key` manteve o
  mínimo de 20 (secrets da Bybit têm ~36 caracteres, sem problema).

### 1.7 Bugs de integração encontrados e corrigidos durante os testes reais
1. **`ValueError: 7 columns passed, passed data had 6 columns`** —
   `fetch_candles()` não incluía o campo `amount`/turnover que
   `dashboard_server.py` esperava como 7ª coluna. Corrigido incluindo
   o campo de turnover que a Bybit já retorna nativamente no kline.
2. **`TypeError: '>' not supported between instances of 'str' and
   'float'`** — a Bybit devolve todos os campos do kline como
   **string**; o código seguinte esperava número. Corrigido convertendo
   explicitamente (`int`/`float`) dentro de `fetch_candles()`.
3. **Erro 401 `get_balance`** — causado por usar uma API key de
   produção contra `api-testnet.bybit.com` (`BYBIT_TESTNET=True`).
   Testnet e produção da Bybit são contas inteiramente separadas.
   Resolvido trocando para `BYBIT_TESTNET=False` com a chave de
   produção.
4. **Saldo retornando 0** — não era bug: fundos depositados na Bybit
   caem primeiro na carteira **Funding**, e só ficam visíveis para
   `get_wallet_balance(accountType="UNIFIED")` depois de uma
   transferência interna Funding → Unified Trading, feita manualmente
   no site/app da Bybit.
5. **`ErrCode 10002` (timestamp/recv_window) em loop**, terminando em
   `Bad request. retries exceeded maximum` — causado pelo relógio do
   Windows local dessincronizado com o servidor da Bybit. Corrigido:
   (a) `recv_window` da sessão `pybit` aumentado para 20000ms como
   margem extra; (b) relógio do Windows resincronizado via
   `w32tm /resync`.
6. **Ordem de colunas divergente entre `bot_v6.py` e
   `dashboard_server.py`** (o mais sério dos seis): `bot_v6.py` espera
   `[ts, open, high, low, close, volume, x]` (ordem OHLC padrão,
   igual à ordem nativa da Bybit) em pelo menos 7 pontos do código;
   `dashboard_server.py` esperava `[ts, open, close, high, low,
   volume, amount]` (ordem herdada de uma peculiaridade do formato
   bruto da CoinEx v1). Uma correção inicial ajustou `fetch_candles()`
   para bater com `dashboard_server.py`, o que quebrou `bot_v6.py` por
   trás (o processo do bot continuava crashando e escrevendo o
   traceback no log, mesmo com o dashboard "aparentando" funcionar).
   **Correção definitiva:** `fetch_candles()` passou a devolver a
   ordem OHLC padrão nativa da Bybit sem nenhuma reordenação manual
   (zero código de swap necessário — `bot_v6.py` já esperava
   exatamente esse formato), e os dois pontos em
   `dashboard_server.py` que montavam `pd.DataFrame(...)` foram
   corrigidos para ler nessa mesma ordem.

---

## 2. Filtro anti-VELOCITY_STOP (`app/bot_signals.py` + `app/bot_v6.py`)

Não relacionado à migração de exchange — feature separada, decidida a
partir de análise de dados do banco (`trading_bot.db`, tabela `trades`)
comparando indicadores de entrada entre trades que fecharam em
`VELOCITY_STOP` vs `BREAKEVEN`/`STOP` normal.

### Achado
Trades que fecharam em `VELOCITY_STOP` entraram "esticados" — h1_RSI
> 70 **e** preço > 3% acima da EMA50(1h) — em **40%** dos casos, contra
apenas 13-17% nos `WINNERS`/`STOP` normal. Padrão de "perseguir o pump
tarde demais".

### Simulação histórica (79 trades com indicadores válidos)
| | Real | Com filtro |
|---|---|---|
| PnL total | -$4.41 | -$2.31 (+$2.10) |
| Win rate | 55.7% | 59.4% |

### Implementação
- **`app/bot_signals.py`** — `is_higher_tf_aligned()` ganhou o
  parâmetro `price: float = 0.0` (opcional, default seguro). Dentro do
  bloco `mode == "PUMP"`, novo bloqueio: se `h1_rsi > 70` **e**
  `(price - h1_ema50) / h1_ema50 * 100 > 3`, a entrada é recusada com
  log explicando o motivo.
- **`app/bot_v6.py`** — as duas chamadas de `is_higher_tf_aligned(...,
  mode="PUMP")` (PUMP_TICK e PUMP normal) passaram a passar
  `price=price_tick` / `price=price` respectivamente.

---

## Arquivos alterados neste ciclo
```
app/api/bybit_api.py          (novo — substitui coinex_api.py)
app/api/config.py             (URLs CoinEx removidas, BYBIT_TESTNET adicionado)
app/dashboard/dashboard_server.py  (import, endpoints de ticker, ordem de colunas)
app/dashboard/dashboard.js     (mensagens, exibição de erros de validação)
app/dashboard/dashboard.html   (dropdown de exchange, título da aba API)
app/security.py               (limiar de tamanho da api_key)
app/bot_signals.py            (filtro anti-VELOCITY_STOP)
app/bot_v6.py                 (chamadas do filtro com price=)
```

## Arquivos removidos
```
app/api/coinex_api.py
```

## Pendências / próximos passos
- [ ] Rodar `UPDATE api_credentials SET exchange='bybit'` para usuários
      que já existiam antes da migração.
- [ ] Confirmar `get_position` e uma ordem de teste pequena
      (`place_market_order`) contra a conta de produção da Bybit.
- [ ] Acompanhar os logs de bloqueio do filtro anti-VELOCITY_STOP por
      alguns dias antes de considerar validado com dados novos (a
      simulação foi feita sobre um histórico relativamente pequeno).
- [ ] Portar aba "Suporte", drag-and-drop de cards e layout mobile do
      dashboard (pendências antigas, não relacionadas a este ciclo).
