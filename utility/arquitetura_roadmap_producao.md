# ARQUITETURA E ROADMAP PARA PRODUÇÃO — AmtechBot SaaS

## Contexto e mudança de escala

Até agora o AmtechBot rodava como ferramenta pessoal — um usuário, uma máquina, SQLite local. Virar SaaS público muda a natureza do problema: você passa a custodiar credenciais de exchange de terceiros e a responsabilidade por bugs deixa de ser "perco meu próprio dinheiro" para "perco o dinheiro de um cliente que confiou no sistema". Isso reordena prioridades — coisas que eram "nice to have" (audit log, isolamento de processos, monitoramento) viram bloqueadores de lançamento.

O roadmap abaixo está em 6 fases, cada uma com objetivo claro e critério de saída — não avança para a próxima fase sem fechar a anterior.

---

## FASE 0 — Fundação que já está pronta

O trabalho de segurança feito até aqui não é descartado, é a base:

- Envelope Encryption (DEK+KEK AES-256-GCM) para credenciais de API
- Argon2id + Pepper para senhas
- 2FA obrigatório, rate limiting, CSRF, CSP
- Schema do banco com constraints corretas (UNIQUE, NOT NULL, foreign keys)
- Comandante v3 com detecção de regime de mercado

Isso é raro — a maioria dos projetos chega no estágio de "virar produto" com dívida técnica de segurança grande. Você está começando a fase SaaS com a parte mais difícil de security já madura.

---

## FASE 1 — Isolamento multiusuário real (2-3 semanas)

**Problema atual:** o bot roda como processo único por usuário via `bot_watcher.py` fazendo polling no SQLite. Isso funciona para 1-3 usuários. Não escala e não isola falhas.

**O que precisa mudar:**

1. **Processo por usuário isolado** — cada bot de usuário deve rodar em processo (ou container) separado, sem compartilhar memória/estado com outros usuários. Se o bot do usuário A travar, não pode afetar o B.

2. **Fila de jobs em vez de polling direto** — `bot_watcher.py` faz polling no banco a cada 30s. Em escala, isso vira gargalo. Trocar por uma fila real (Redis Queue / Celery) onde cada usuário tem seu worker dedicado.

3. **Migração SQLite → PostgreSQL** — SQLite trava em concorrência de escrita (você já viu isso com o `_write_lock` no `db_manager.py`). Com múltiplos usuários escrevendo trades simultaneamente, SQLite vira ponto de falha. PostgreSQL resolve concorrência nativa e dá suporte a connection pooling.

4. **Connection pooling** — com Postgres, usar SQLAlchemy com pool configurado (`pool_size`, `max_overflow`) para não esgotar conexões com múltiplos workers.

**Critério de saída da fase:** 5 usuários simulados rodando bots simultâneos sem degradação cruzada, banco aguentando escrita concorrente sem lock.

---

## FASE 2 — Observabilidade e auditoria (1-2 semanas)

Sem isso, você não vai saber que algo quebrou até o usuário reclamar — inaceitável quando tem dinheiro real envolvido.

1. **Audit log estruturado** — toda ação sensível (login, mudança de API key, start/stop do bot, trade executado) grava em tabela própria com `user_id`, `ip`, `timestamp`, `ação`, `resultado`. Isso já estava na auditoria anterior como pendência — vira obrigatório agora.

2. **Logging centralizado** — múltiplos processos de bot gerando logs separados é inviável de debugar. Migrar para logging estruturado (JSON) enviado a um agregador (mínimo: arquivo único rotacionado; ideal: Loki/Grafana ou similar).

3. **Alertas automáticos** — se o bot de um usuário crashar, ou se uma posição ficar sem gestão (igual ao incidente do `bot_watcher.py` parado que você teve), o sistema precisa avisar — não esperar o usuário notar o prejuízo.

4. **Health checks** — endpoint `/health` que verifica: banco respondendo, Redis respondendo, processos de bot ativos esperados vs reais.

**Critério de saída da fase:** consegue responder "o que aconteceu com a conta do usuário X às 14:32" só olhando logs, sem acesso ao código.

---

## FASE 3 — Infraestrutura de produção (1-2 semanas)

1. **HTTPS obrigatório** — Let's Encrypt via Certbot ou Caddy (mais simples). Sem isso, credenciais de exchange trafegam em texto claro na rede.

2. **Reverse proxy (Nginx/Caddy)** — na frente do Flask, fazendo TLS termination, rate limiting de borda, e servindo arquivos estáticos sem passar pelo Python.

3. **Process manager** — Flask com `app.run()` não é production-grade. Trocar para Gunicorn/uWSGI atrás do reverse proxy, com múltiplos workers.

4. **Backups automáticos e testados** — não basta ter backup, precisa testar restore periodicamente. Backup do Postgres (pg_dump agendado) + backup das chaves (`.env`) em local separado e criptografado (não no mesmo VPS).

5. **Firewall e hardening do VPS** — fail2ban, SSH só por chave (sem senha), portas fechadas exceto 443/80/22, usuário não-root rodando a aplicação.

6. **Variáveis de ambiente via secrets manager** — em vez de `.env` em texto plano no disco do VPS, considerar Doppler, Infisical, ou no mínimo permissões de arquivo restritas (chmod 600) com criptografia de disco (LUKS).

**Critério de saída da fase:** um pentest básico (nmap + tentativas manuais óbvias) não encontra porta aberta desnecessária nem secret exposto.

---

## FASE 4 — Compliance e responsabilidade legal (paralelo às fases 1-3)

Isso é frequentemente esquecido e é o que mais gera problema depois.

1. **Termos de uso e política de privacidade** — claros sobre: você não garante lucro, riscos de trading automatizado, como as chaves são armazenadas, o que acontece em caso de bug do sistema.

2. **Disclaimer de risco financeiro** — trading automatizado tem risco real de perda total. Isso precisa estar explícito antes do usuário conectar a API key dele.

3. **LGPD (se usuários no Brasil)** — dados pessoais (email, etc) precisam de base legal, política de retenção, e direito de exclusão.

4. **Permissões de API mínimas necessárias** — orientar o usuário a criar API keys na CoinEx **sem permissão de saque** — só trade e leitura. Isso limita o dano máximo possível mesmo se sua infraestrutura for comprometida.

5. **Seguro/reserva para incidentes** — considerar se você quer ter algum tipo de fundo de contingência caso um bug cause prejuízo real a um usuário.

**Critério de saída:** você consultou um advogado (mesmo que rápido/online) sobre os termos antes do primeiro usuário pagante.

---

## FASE 5 — Onboarding e produto (2-3 semanas, pode rodar em paralelo)

1. **Fluxo de cadastro completo** — verificação de email, aceite de termos, tutorial de como gerar API key segura na CoinEx.

2. **Sandbox/modo demo** — deixar o usuário testar o bot em modo simulado antes de conectar dinheiro real. Isso reduz drasticamente suporte e reclamações.

3. **Dashboard de billing** (se for cobrar) — Stripe/similar, com plano free limitado e planos pagos.

4. **Suporte** — canal mínimo (Discord, email) para o usuário reportar problemas. Em SaaS financeiro, resposta lenta a um problema gera desconfiança rápida.

**Critério de saída:** um usuário externo (não você) consegue se cadastrar, configurar e rodar o bot sem sua ajuda direta.

---

## FASE 6 — Beta fechado antes do lançamento público (2-4 semanas)

Não pula essa etapa. Convida 5-10 pessoas de confiança, com **capital pequeno e que elas aceitam arriscar**, antes de abrir para qualquer um.

- Monitora ativamente os primeiros dias
- Corrige os bugs reais que só aparecem com uso diverso (timezone diferente, conexão instável, comportamento de mercado que você não previu)
- Só depois disso abre cadastro público

---

## Resumo visual da sequência

```
FASE 0 (pronto) ──→ FASE 1 (isolamento) ──→ FASE 2 (observabilidade)
                                                      │
                          ┌───────────────────────────┘
                          ▼
                    FASE 3 (infra prod) ──→ FASE 6 (beta fechado) ──→ LANÇAMENTO
                          ▲
                          │
FASE 4 (legal) ───────────┤
FASE 5 (onboarding) ──────┘
        (paralelas às fases 1-3)
```

---

## Próximo passo concreto

Antes de tocar em qualquer infraestrutura nova, a decisão mais importante é: **SQLite → PostgreSQL**. Essa migração toca todo o `db_manager.py`, então é a base de tudo que vem depois (isolamento, observabilidade, infra).

Quer que eu comece desenhando essa migração — schema PostgreSQL equivalente, estratégia de migração de dados, e ajuste do `db_manager.py`?
