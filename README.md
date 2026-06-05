AmTechBot ETH 🚀
O AmTechBot ETH é um sistema de trading automatizado de alta performance, projetado para operar reversões de tendência no ativo Ethereum (ETH). O bot combina análise de múltiplos timeframes (M5, M15 e H1) com um sistema rigoroso de gestão de risco e controle de volatilidade.

⚙️ Visão Geral do Sistema
O sistema foi construído para identificar zonas de exaustão vendedora e executar entradas com base em confluência técnica, minimizando a exposição a mercados em tendência de baixa macro.

Funcionalidades Principais
Análise Multi-Timeframe: Filtros de tendência em H1 (EMA200) e exaustão em M15 para validar sinais do M5.

Gestão de Risco Dinâmica: * Ajuste de Stop Loss baseado no ATR (Average True Range).

Breakeven automático para proteção de capital.

Modo de Proteção (Cool Down): Sistema de bloqueio automático após stops para evitar "trading de vingança" ou reentradas em mercados desfavoráveis.

Auditoria de Mercado: Registro detalhado de logs para análise de eficiência das operações.

🛠️ Arquitetura do Bot
bot_v6.py: Motor central de execução e lógica de decisão.

security.py: Camada de segurança e validação de confluência (filtros).

db_manager.py: Persistência de dados, histórico de posições e estados do bot.

dashboard.js: Frontend de monitoramento em tempo real.

🚀 Como Colocar em Operação
Ambiente: Certifique-se de ter o Python instalado.

Dependências: Execute pip install -r requirements.txt.

Configuração: Defina suas credenciais no arquivo de variáveis de ambiente (.env).

Banco de Dados: O sistema cria a estrutura necessária automaticamente na primeira inicialização.

Execução: Inicie o bot com python bot_v6.py.

🛡️ Aviso Legal
Este bot é uma ferramenta de auxílio à tomada de decisão. O mercado de criptoativos é altamente volátil. O uso de automação não garante lucros e pode resultar em perdas financeiras. Utilize sempre com capital de risco e monitore as operações.