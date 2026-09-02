# ==============================================================================
# TRADER_BOT/app/bot/bot_ai_confirm.py
#
# Camada de CONFIRMAÇÃO por IA — auxiliar, não decide entrada sozinha.
# Suporta múltiplos PROVEDORES (mesma URL ou URLs diferentes, tanto faz —
# o que importa é MODEL diferente por bloco) com fallback em cascata: se
# todas as chaves do provedor 1 falharem, cai pro 2, depois pro 3.
#
# Por quê assim e não "IA decide tudo":
#   1. Latência: LLM leva 1-5s pra responder. PUMP_TICK reage a cada 15s —
#      se a entrada dependesse da IA, você perderia velocidade justo na
#      estratégia que mais precisa dela.
#   2. Backtestável: o Comandante (RSI/ADX/EMA/etc) você consegue rodar
#      contra histórico e saber o winrate. IA decidindo "compra ou não" via
#      prompt não dá pra validar contra o passado — só descobre com dinheiro
#      real rodando.
#   3. Não-determinismo: mesma situação de mercado pode gerar respostas
#      diferentes em dias diferentes.
#   4. Ponto de falha: se a decisão de comprar dependesse da API da IA além
#      da CoinEx, dobra o risco de travar bem na hora que o pump tá rolando
#      (LLM APIs também engasgam em pico de tráfego).
#
# Por isso o desenho aqui é: roda em PARALELO (thread separada, com timeout
# curto), NUNCA bloqueia a decisão do Comandante. Se responder a tempo, o
# resultado só AJUSTA o risk_per_trade daquele trade específico (ou vira uma
# linha extra de log pra você acompanhar acerto/erro da IA ao longo do
# tempo). Se não responder a tempo (ou todos os provedores falharem), o bot
# segue exatamente como seguiria sem esse módulo — fail-open.
#
# Config via .env — cada AI_PROVIDER_N é um bloco independente, tentado NA
# ORDEM (1, depois 2, depois 3...). Pode repetir a mesma URL em todos e só
# trocar o MODEL:
#
#   AI_PROVIDER_1_URL=https://api.z.ai/api/paas/v4/chat/completions
#   AI_PROVIDER_1_MODEL=glm-4.6
#   AI_PROVIDER_1_KEYS=chave1,chave2
#
#   AI_PROVIDER_2_URL=https://api.z.ai/api/paas/v4/chat/completions
#   AI_PROVIDER_2_MODEL=glm-4-flash
#   AI_PROVIDER_2_KEYS=chave3,chave4
#
#   AI_PROVIDER_3_URL=https://api.z.ai/api/paas/v4/chat/completions
#   AI_PROVIDER_3_MODEL=glm-4-air
#   AI_PROVIDER_3_KEYS=chave5,chave6
#
# Integração no bot_v6.py (import já deixado pronto, mas desativado por
# padrão via AI_CONFIRM_ENABLED — ver seção no fim do arquivo):
#
#   from app.bot.bot_ai_confirm import get_ai_confirmation_async, AI_CONFIRM_ENABLED
#
#   if AI_CONFIRM_ENABLED:
#       ai_future = get_ai_confirmation_async(symbol, trade_mode, indicators_snapshot)
#       ...  # segue decidindo normalmente com o Comandante, sem esperar
#       ai_result = ai_future.get(timeout=AI_CONFIRM_TIMEOUT_S)  # None se não deu tempo
#       if ai_result:
#           notional *= ai_result["risk_multiplier"]
#           logger.info(f"🤖 IA [{ai_result['provider']}]: {ai_result['verdict']} "
#                       f"(conf={ai_result['confidence']}) → risk_multiplier={ai_result['risk_multiplier']}")
# ==============================================================================

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from itertools import cycle
from typing import Optional

import requests

logger = logging.getLogger("bot-v6-eth")


# ══════════════════════════════════════════════════════════════════════════════
# ⚙️  CONFIG
# ══════════════════════════════════════════════════════════════════════════════

# Liga/desliga a camada inteira sem tirar o código — começa desligado até
# você validar as respostas da IA em log por um tempo antes de deixar
# influenciar risk_per_trade de verdade.
AI_CONFIRM_ENABLED = os.getenv("AI_CONFIRM_ENABLED", "0") == "1"

# Timeout duro: se a IA não responder nesse tempo, o bot segue sem ela.
# Curto de propósito — isso é auxiliar, não pode virar gargalo do PUMP_TICK.
AI_CONFIRM_TIMEOUT_S = float(os.getenv("AI_CONFIRM_TIMEOUT_S", "3.0"))

# Multiplicador aplicado quando a IA está LIGADA mas NENHUM provedor respondeu
# a tempo (timeout, 503, JSON inválido — todos esgotados). Achado no log de
# 20-21/ago: a única entrada sem confirmação nenhuma da IA foi também a que
# mais perdeu (-2.00%, tamanho cheio), enquanto todo trade em que a IA
# respondeu — mesmo em "doubt" — teve o risk_multiplier cortando o tamanho
# e limitando o dano. "Sem resposta" não deveria ser tratado como "tudo bem,
# segue no tamanho cheio" — é literalmente a situação de MENOS informação
# disponível, o oposto de quando deveria arriscar mais.
# Continua fail-open (nunca bloqueia a entrada), só não fica mais permissivo
# que uma resposta em dúvida real.
AI_FAILSAFE_RISK_MULTIPLIER = float(os.getenv("AI_FAILSAFE_RISK_MULTIPLIER", "0.6"))

# Suas chaves, organizadas por PROVEDOR (não por modelo genérico) — cada
# provedor tem sua própria URL, modelo e lista de chaves. A ordem da lista
# é a ordem de fallback: tenta o provedor 1 primeiro; se todas as chaves dele
# falharem (rate limit, 5xx, timeout, fora do ar), cai pro 2, depois o 3.
# Dentro de cada provedor ainda rotaciona entre as chaves dele normalmente.
#
# Configura via .env, ex:
#   AI_PROVIDER_1_URL=https://api.z.ai/api/paas/v4/chat/completions
#   AI_PROVIDER_1_MODEL=glm-4.6
#   AI_PROVIDER_1_KEYS=chave1,chave2,chave3,chave4
#
#   AI_PROVIDER_2_URL=https://api.openai.com/v1/chat/completions
#   AI_PROVIDER_2_MODEL=gpt-4o-mini
#   AI_PROVIDER_2_KEYS=chave5,chave6,chave7
#
#   AI_PROVIDER_3_URL=https://api.deepseek.com/chat/completions
#   AI_PROVIDER_3_MODEL=deepseek-chat
#   AI_PROVIDER_3_KEYS=chave8,chave9,chave10
#
# Se só configurar AI_PROVIDER_1_*, funciona igual antes (rotação simples,
# sem fallback pra outro provedor).
def _load_providers() -> list[dict]:
    providers = []
    i = 1
    while True:
        url   = os.getenv(f"AI_PROVIDER_{i}_URL")
        model = os.getenv(f"AI_PROVIDER_{i}_MODEL")
        keys  = os.getenv(f"AI_PROVIDER_{i}_KEYS", "")
        if not url or not model:
            break
        key_list = [k.strip() for k in keys.split(",") if k.strip()]
        if key_list:
            providers.append({"name": f"provider_{i}", "url": url, "model": model, "keys": key_list})
        i += 1
    return providers


AI_PROVIDERS = _load_providers()

# Cooldown de uma chave depois que ela falha (rate limit, 401, timeout) —
# evita bater na mesma chave morta em sequência dentro da rotação.
KEY_COOLDOWN_S = 60

# Cooldown mais longo pra "limite de concorrência esgotado" (ex: NVIDIA NIM
# free tier: "Worker local total request limit reached (16/16)"). Diferente
# de rate-limit por tempo (60s já resolve), isso é limite de slots
# concorrentes compartilhado — tentar de novo em 60s costuma bater no mesmo
# limite de novo, porque o "worker" já tá lotado de outras origens, não só
# do teu bot. Um corpo vazio (JSONDecodeError logo após POST bem-sucedido)
# costuma ser a mesma causa se manifestando diferente — o provedor aceitou
# a conexão mas não teve capacidade de gerar resposta.
KEY_COOLDOWN_OVERLOAD_S = 900  # era 300 — log real mostrou o mesmo provedor
# esgotando de novo poucos minutos depois do cooldown anterior, confirmando
# que 5min não é tempo suficiente pro slot compartilhado liberar. 15min reduz
# quantas vezes o bot volta a bater num endpoint que já sabemos que tá cheio.


# ══════════════════════════════════════════════════════════════════════════════
# 🔑 ROTAÇÃO DE CHAVES (uma pool por provedor)
# ══════════════════════════════════════════════════════════════════════════════
@dataclass
class _KeyPool:
    keys: list = field(default_factory=list)
    _cooldown_until: dict = field(default_factory=dict)
    _cycle_lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self):
        self._cycler = cycle(self.keys) if self.keys else None

    def next_available(self) -> Optional[str]:
        """Devolve a próxima chave que não esteja em cooldown, ou None se
        todas estiverem indisponíveis no momento."""
        if not self._cycler:
            return None
        with self._cycle_lock:
            for _ in range(len(self.keys)):
                k = next(self._cycler)
                until = self._cooldown_until.get(k, 0)
                if time.time() >= until:
                    return k
        return None

    def mark_failed(self, key: str, cooldown_s: float = KEY_COOLDOWN_S) -> None:
        self._cooldown_until[key] = time.time() + cooldown_s


# Uma pool de chaves por provedor, na mesma ordem de AI_PROVIDERS (fallback).
_pools = [_KeyPool(keys=p["keys"]) for p in AI_PROVIDERS]


# ══════════════════════════════════════════════════════════════════════════════
# 📝 PROMPT
# ══════════════════════════════════════════════════════════════════════════════
def _build_prompt(symbol: str, mode: str, indicators: dict) -> str:
    """
    Monta o prompt com o snapshot de indicadores que o Comandante já
    calculou (não recalcula nada aqui — só formata o que já existe).

    `indicators` esperado (chaves opcionais, usa o que tiver):
        price, rsi, rsi_prev, adx, ema20, ema50, atr_pct, volume_ratio,
        candle_range_pct, minutes_in_zone
    """
    linhas = [f"{k}: {v}" for k, v in indicators.items() if v is not None]
    contexto = "\n".join(linhas)

    return f"""Você é um confirmador de sinal para um bot de trade quantitativo em {symbol}.
O bot (Comandante, baseado em regras fixas: RSI/ADX/EMA/ATR/volume) já decidiu
que o sinal atual é modo "{mode}" e está PRESTES A ENTRAR. Sua resposta NÃO
bloqueia a entrada — ela só ajusta o tamanho da posição.

Contexto atual:
{contexto}

Responda em JSON puro, sem markdown, sem texto fora do JSON:
{{
  "verdict": "confirm" | "doubt" | "reject",
  "confidence": <0-100>,
  "risk_multiplier": <0.0-1.0>,
  "reason": "<uma frase curta>"
}}

Guia:
- "confirm" + risk_multiplier alto (0.8-1.0): momentum genuíno, sem sinal de exaustão.
- "doubt" + risk_multiplier médio (0.3-0.6): sinal válido mas com ruído (ex: RSI muito
  esticado E já ficou muito tempo na zona, ou divergência leve entre preço e RSI).
- "reject" + risk_multiplier baixo (0.0-0.2): forte sinal de exaustão/reversão iminente
  (ex: preço fazendo topo mais alto com RSI fazendo topo mais baixo).

Não invente dado que não está no contexto. Se faltar informação, penalize a confiança
em vez de assumir."""


# ══════════════════════════════════════════════════════════════════════════════
# 🌐 CHAMADA COM FALLBACK ENTRE PROVEDORES + ROTAÇÃO DE CHAVES
# ══════════════════════════════════════════════════════════════════════════════
def _call_one_provider(provider: dict, pool: "_KeyPool", prompt: str, max_attempts: int) -> Optional[dict]:
    """Tenta um provedor específico, rotacionando entre as chaves DELE.
    Retorna None se todas as chaves desse provedor falharem."""
    for _ in range(max_attempts):
        key = pool.next_available()
        if not key:
            return None  # todas as chaves deste provedor em cooldown
        try:
            resp = requests.post(
                provider["url"],
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": provider["model"],
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "max_tokens": 200,
                },
                timeout=AI_CONFIRM_TIMEOUT_S,
            )
            if resp.status_code == 429 or resp.status_code >= 500:
                # "ResourceExhausted"/"request limit reached" é limite de
                # concorrência compartilhado (não é só do teu bot) — 60s não
                # costuma ser suficiente pro slot liberar, então usa cooldown
                # mais longo especificamente pra esse caso.
                _body_lower = resp.text[:300].lower()
                if "resourceexhausted" in _body_lower or "request limit" in _body_lower:
                    pool.mark_failed(key, cooldown_s=KEY_COOLDOWN_OVERLOAD_S)
                    logger.warning(
                        f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: "
                        f"SOBRECARGA (HTTP {resp.status_code}) — cooldown estendido "
                        f"{KEY_COOLDOWN_OVERLOAD_S}s. {resp.text[:200]}"
                    )
                else:
                    pool.mark_failed(key)
                    logger.warning(
                        f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: "
                        f"HTTP {resp.status_code} — {resp.text[:200]}"
                    )
                continue
            if resp.status_code in (401, 403):
                # Erro de auth não é transitório (rate limit/queda) — é chave errada,
                # header errado, ou endpoint errado. Loga o corpo pra diagnosticar
                # exatamente o que o provedor tá reclamando, sem precisar adivinhar.
                pool.mark_failed(key)
                logger.error(
                    f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: "
                    f"AUTH FALHOU (HTTP {resp.status_code}) — confira AI_PROVIDER_*_URL/"
                    f"KEYS no .env. Resposta: {resp.text[:300]}"
                )
                continue
            resp.raise_for_status()
            _choices = resp.json().get("choices") or []
            if not _choices:
                logger.warning(
                    f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: "
                    f"resposta sem 'choices' — payload inesperado do provedor"
                )
                pool.mark_failed(key, cooldown_s=KEY_COOLDOWN_OVERLOAD_S)
                continue
            raw_content = _choices[0].get("message", {}).get("content")
            if raw_content is None:
                # Visto no log com provider_3 (NVIDIA NIM): content vem null —
                # resposta vazia/recusada/filtrada ou saiu como tool_calls em
                # vez de texto. Antes isso caía no .strip() e explodia com
                # AttributeError genérico, sem dizer o que realmente houve.
                logger.warning(
                    f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: "
                    f"content vazio (null) na resposta — provável filtro/recusa do modelo"
                )
                pool.mark_failed(key, cooldown_s=KEY_COOLDOWN_OVERLOAD_S)
                continue
            text = raw_content.strip()
            text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            data = json.loads(text)

            data["confidence"] = max(0, min(100, float(data.get("confidence", 0))))
            data["risk_multiplier"] = max(0.0, min(1.0, float(data.get("risk_multiplier", 0))))
            if data.get("verdict") not in ("confirm", "doubt", "reject"):
                data["verdict"] = "doubt"
            data["provider"] = provider["name"]
            return data
        except requests.exceptions.Timeout:
            logger.warning(f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: timeout ({AI_CONFIRM_TIMEOUT_S}s)")
            pool.mark_failed(key)
            continue
        except json.JSONDecodeError:
            # HTTP 200 mas corpo vazio/inválido — na prática visto junto com
            # sobrecarga do provedor (aceita a conexão mas não gera resposta
            # a tempo). Trata com o mesmo cooldown longo do 503, em vez do
            # padrão de 60s que não dá tempo do provedor se recuperar.
            logger.warning(
                f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: "
                f"resposta vazia/inválida (provável sobrecarga) — cooldown estendido {KEY_COOLDOWN_OVERLOAD_S}s"
            )
            pool.mark_failed(key, cooldown_s=KEY_COOLDOWN_OVERLOAD_S)
            continue
        except Exception as e:
            logger.warning(f"🤖 IA confirm [{provider['name']}] chave ...{key[-4:]}: {type(e).__name__}: {e}")
            pool.mark_failed(key)
            continue
    return None


def _call_ai(prompt: str, max_attempts_per_provider: int = 1) -> Optional[dict]:
    """
    Percorre os provedores NA ORDEM configurada (AI_PROVIDER_1, 2, 3...).
    Só passa pro próximo provedor se o atual esgotar as tentativas com TODAS
    as chaves dele — ou seja, é fallback de verdade (redundância), não um
    round-robin misturando modelos diferentes numa lista só.

    max_attempts_per_provider=1 (era 2): quando o erro é "limite de
    concorrência esgotado" (ver KEY_COOLDOWN_OVERLOAD_S acima), uma segunda
    tentativa na mesma chave dentro do mesmo request quase nunca ajuda — o
    slot continua cheio — e só queima tempo (cada tentativa já espera até
    AI_CONFIRM_TIMEOUT_S). Cai mais rápido pro próximo provedor.
    """
    for provider, pool in zip(AI_PROVIDERS, _pools):
        result = _call_one_provider(provider, pool, prompt, max_attempts_per_provider)
        if result:
            return result
        logger.warning(f"🤖 IA confirm: provedor '{provider['name']}' esgotado, tentando o próximo")
    return None


# ══════════════════════════════════════════════════════════════════════════════
# 🚀 API PÚBLICA — não-bloqueante
# ══════════════════════════════════════════════════════════════════════════════
class _Future:
    """Future simples só pra não trazer dependência extra (concurrent.futures
    funcionaria igual, isso é só pra ficar explícito o contrato de uso)."""

    def __init__(self):
        self._event = threading.Event()
        self._result = None

    def _set(self, value):
        self._result = value
        self._event.set()

    def get(self, timeout: Optional[float] = None):
        """Bloqueia até `timeout` segundos esperando a IA responder.
        Retorna None se estourar o timeout — NUNCA lança exceção."""
        self._event.wait(timeout=timeout)
        return self._result


def get_ai_confirmation_async(symbol: str, mode: str, indicators: dict) -> _Future:
    """
    Dispara a chamada à IA em background e devolve um _Future na hora —
    não bloqueia. Chame `.get(timeout=AI_CONFIRM_TIMEOUT_S)` só depois de já
    ter deixado o Comandante decidir normalmente, pra aproveitar o tempo que
    o resto da lógica de entrada gasta de qualquer forma (I/O de saldo,
    cálculo de step size, etc).
    """
    future = _Future()

    if not AI_CONFIRM_ENABLED or not AI_PROVIDERS:
        future._set(None)
        return future

    def _worker():
        prompt = _build_prompt(symbol, mode, indicators)
        result = _call_ai(prompt)
        future._set(result)

    threading.Thread(target=_worker, daemon=True).start()
    return future
