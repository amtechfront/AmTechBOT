# Prompt — Auditoria de Estratégia e Novas Implementações (AmtechBot)

Cole isso no início de uma conversa, junto com os arquivos relevantes
(`bot_v6.py` no mínimo; `coinex_api.py`, `engine_context.py`, `config.py`,
`security.py` se for revisar também segurança).

---

Quero uma auditoria completa da estratégia de trading do meu bot (ETHUSDT,
CoinEx, Python/Flask — "AmtechBot"). Aja como um quant/trader experiente
revisando o código de um colega, não como um assistente genérico.

## Contexto que você precisa saber antes de começar

- Meu risco posture confirmado: **prioridade absoluta é proteção de capital**.
  Prefiro sair no lucro mínimo a arriscar virar prejuízo. Não sugira mudanças
  que aumentem exposição a perdas maiores em troca de "média melhor" sem
  deixar isso MUITO explícito como trade-off, e nunca implemente isso sem eu
  confirmar antes.
- Modos ativos hoje: REVERSAL e PUMP (BREAKOUT foi removido — análise
  out-of-sample mostrou desalinhamento estrutural com regime lateral/baixa
  volatilidade).
- Gestão de risco em camadas: stop ATR inicial → breakeven (trigger adaptativo
  por ATR, ancorado num valor configurável pelo usuário) → ratchet do nível de
  breakeven → trailing stop ATR normal.
- Já existe: cooldown pós-STOP (perda) e pós-BREAKEVEN (lucro pequeno),
  whitelist de mercado (só ETHUSDT), RSI como pré-requisito obrigatório de
  entrada (não apenas voto).

## O que fazer

### 1. Auditoria da lógica de entrada
- Releia `detect_pump()`, `detect_market_regime()` e qualquer outra função de
  sinal. Para cada indicador usado, classifique: mede "algo está acontecendo
  agora" (aceleração/volume/momentum) ou mede "ainda há espaço pra continuar"
  (RSI, distância de bandas, estrutura de tendência)? Aponte se o critério
  de confirmação (ex: X de Y condições) está desbalanceado — muitos
  indicadores do primeiro tipo, poucos do segundo, é receita pra comprar topo.
- Verifique se existe alguma proteção contra reentrada imediata na MESMA
  direção do movimento que acabou de gerar STOP ou BREAKEVEN (ex: comprar de
  novo perto da máxima que você acabou de vender).
- Verifique se `detect_market_regime()` está sendo checado ANTES de qualquer
  sinal de entrada específico de modo (não adianta ter sinal de PUMP bom se o
  regime geral não sustenta).

### 2. Auditoria da lógica de saída
- Confira a cadeia stop→breakeven→trailing por bugs de precedência (ex: um
  `min()`/`max()` trocado pode neutralizar uma camada inteira sem gerar erro
  visível — já aconteceu aqui uma vez, procure especificamente por isso).
  cotas.
- Avalie se o trailing está capturando o suficiente dos trades vencedores
  comparado ao breakeven (proporção de saídas TRAIL vs BREAKEVEN e o tamanho
  médio de cada uma). Se BREAKEVEN domina e captura ganhos muito pequenos,
  investigue se o trigger está cedo demais ou se o ratchet está apertado
  demais.
- Verifique se há alguma saída baseada em tempo (ex: posição aberta há muito
  tempo sem atingir breakeven nem stop — "morta" no book).

### 3. Matemática de risco/retorno
- Se eu colar um histórico de trades (tabela WIN/LOSS/%/$/motivo), calcule:
  taxa de acerto, ganho médio por win, perda média por loss, razão
  ganho/perda, e diga se a estratégia depende de uma taxa de acerto alta pra
  ser lucrativa (baixa margem de segurança) ou se tem edge mesmo com taxa de
  acerto mais baixa (relação ganho/perda favorável).
- Aponte qual "alavanca" (trigger de breakeven, multiplicador de ATR do
  trailing, threshold de confirmação de entrada) teria mais impacto se eu
  quisesse melhorar essa razão, e o trade-off de cada uma.

### 4. Novas implementações — me pergunte antes de implementar
Depois da auditoria, me pergunte (uma pergunta por vez, com poucas opções)
qual das melhorias identificadas eu quero implementar primeiro. Não
implemente nada automaticamente — a auditoria é só diagnóstico até eu
confirmar o que priorizar. Para cada implementação:
- Mostre o trecho de código atual relevante antes de mudar.
- Explique o "porquê" da mudança em 2-3 frases, não um ensaio.
- Aplique a mudança já no arquivo, valide sintaxe (`py_compile`), e entregue
  o arquivo corrigido.
- Se a mudança tiver algum trade-off de risco, deixe isso explícito antes de
  eu confirmar.

### 5. Formato da resposta
- Direto ao ponto, sem enrolação. Acho útil tabela quando for comparar
  números (win rate, $ médio, etc).
- Pode me perguntar 1 coisa por vez quando a resposta certa depender de
  preferência minha (ex: risco vs retorno), mas não trave a auditoria toda
  esperando resposta — primeiro me dá o diagnóstico completo, decisões vêm
  depois.
