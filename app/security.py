"""
security.py — Camada de segurança centralizada
TRADER_BOT/app/security.py

Responsabilidades:
  1. Criptografia Fernet para credenciais da exchange
  2. Validação de input para todos os endpoints de config
  3. Função is_market_safe() — filtro de sanidade antes de qualquer trade
  4. Helpers de ambiente (.env)

Uso no dashboard_server.py:
    from app.security import encrypt_credential, decrypt_credential, validate_config

Uso no bot_v6.py:
    from app.security import is_market_safe
"""

import os
import math
import base64
import logging
from typing import Optional

log = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════════
# 1. CRIPTOGRAFIA FERNET — credenciais da exchange
# ══════════════════════════════════════════════════════════════

def _get_fernet():
    """
    Carrega ou cria a chave Fernet a partir do ambiente.

    Prioridade:
      1. Variável de ambiente FERNET_KEY (ideal para produção)
      2. Arquivo .fernet_key na raiz do projeto (fallback local)

    NUNCA commite o arquivo .fernet_key no git.
    Adicione ao .gitignore: .fernet_key
    """
    from cryptography.fernet import Fernet

    key_env = os.getenv("FERNET_KEY", "").strip()
    if key_env:
        try:
            return Fernet(key_env.encode())
        except Exception:
            log.error("FERNET_KEY inválida no ambiente. Verifique o .env")
            raise

    key_file = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        ".fernet_key"
    )
    if os.path.exists(key_file):
        key = open(key_file, "rb").read().strip()
    else:
        key = Fernet.generate_key()
        with open(key_file, "wb") as f:
            f.write(key)
        log.warning(
            "Chave Fernet gerada em '%s'. "
            "ADICIONE ao .gitignore e exporte como FERNET_KEY no ambiente de produção.",
            key_file
        )
    return Fernet(key)


def encrypt_credential(plain_text: str) -> str:
    if not plain_text:
        return ""
    f = _get_fernet()
    return f.encrypt(plain_text.encode()).decode()


def decrypt_credential(cipher_text: str) -> str:
    if not cipher_text:
        return ""
    try:
        f = _get_fernet()
        return f.decrypt(cipher_text.encode()).decode()
    except Exception as e:
        log.error("Falha ao descriptografar credencial: %s", e)
        return ""


def is_encrypted(value: str) -> bool:
    if not value:
        return False
    try:
        raw = base64.urlsafe_b64decode(value + "==")
        return raw[:4] == b"\x80"
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════
# 2. VALIDAÇÃO DE INPUT — endpoints /api/config e /api/credentials
# ══════════════════════════════════════════════════════════════

CONFIG_RULES: dict[str, tuple[float, float, str]] = {
    "stop_loss":           (0.005, 0.050, "Stop Loss entre 0.5% e 5%"),
    "min_profit_to_trail": (0.005, 0.100, "Lucro mínimo para trail entre 0.5% e 10%"),
    "trailing_stop":       (0.002, 0.050, "Trailing stop entre 0.2% e 5%"),
    "tp_partial_pct":      (0.010, 0.200, "TP parcial entre 1% e 20%"),
    "tp_partial_qty":      (0.100, 1.000, "Quantidade parcial entre 10% e 100%"),
    "risk_per_trade":      (0.010, 0.990, "Risco por trade entre 1% e 99%"),
}


def validate_config(raw_data: dict) -> tuple[dict, list[str]]:
    cleaned = {}
    errors  = []

    for key, (min_val, max_val, description) in CONFIG_RULES.items():
        raw = raw_data.get(key)
        if raw is None:
            continue

        try:
            value = float(raw)
        except (TypeError, ValueError):
            errors.append(f"'{key}' deve ser numérico.")
            continue

        if math.isnan(value) or math.isinf(value):
            errors.append(f"'{key}' com valor inválido (NaN/Inf).")
            continue

        if not (min_val <= value <= max_val):
            errors.append(f"{description}. Recebido: {value}")
            continue

        cleaned[key] = value

    sl  = cleaned.get("stop_loss",           raw_data.get("stop_loss",           0.015))
    mpt = cleaned.get("min_profit_to_trail", raw_data.get("min_profit_to_trail", 0.010))
    try:
        if float(mpt) < float(sl):
            errors.append(
                f"min_profit_to_trail ({float(mpt)*100:.1f}%) deve ser >= "
                f"stop_loss ({float(sl)*100:.1f}%). "
                "Você não pode ativar o trailing antes de cobrir o stop."
            )
    except Exception:
        pass

    return cleaned, errors


def validate_credentials(raw_data: dict) -> tuple[dict, list[str]]:
    errors = []
    api_key    = str(raw_data.get("api_key",    "")).strip()
    secret_key = str(raw_data.get("secret_key", "")).strip()

    if not api_key:
        errors.append("api_key é obrigatória.")
    elif len(api_key) < 20:
        errors.append("api_key parece muito curta (mínimo 20 caracteres).")

    if not secret_key:
        errors.append("secret_key é obrigatória.")
    elif len(secret_key) < 20:
        errors.append("secret_key parece muito curta (mínimo 20 caracteres).")

    return {"api_key": api_key, "secret_key": secret_key}, errors


# ══════════════════════════════════════════════════════════════
# 3. is_market_safe() — filtro de sanidade antes de qualquer trade
#
# REFATORAÇÕES v6.5:
#   • Filtro de tendência reforçado: EMA20 < EMA50 bloqueia reversões
#   • Filtro de exaustão: RSI deve ser < 45 para confirmar venda real
#   • Logging detalhado de auditoria quando trade é bloqueado
#   • Suporte a cooldown pós-STOP com score mínimo elevado (via parâmetro)
#   • ATR máximo tornável configurável via config
# ══════════════════════════════════════════════════════════════

def is_market_safe(
    price: float,
    indicators: dict,
    config: Optional[dict] = None,
    *,
    mode: str = "REVERSAL",
    after_stop_cooldown: bool = False,
) -> tuple[bool, str]:
    """
    Filtro de sanidade que roda ANTES de place_market_order no bot.

    Parâmetros:
        price               : preço atual do ativo
        indicators          : dict com ema200, atr_pct, rsi, ema20, ema50
        config              : dict com limites dinâmicos (opcional)
        mode                : "REVERSAL" ou "PUMP" — PUMP bypassa filtros de RSI/EMA20
        after_stop_cooldown : True se a última operação foi STOP no período de cooldown.
                              Quando True, exige RSI ainda mais baixo (< 38) e
                              avisa que o score_min foi elevado no bot.

    Retorna:
        (True,  "OK")                          → trade permitido
        (False, "motivo legível pelo logger")  → trade bloqueado

    NOTA: O log de auditoria detalhado (valores de EMA20/EMA50/RSI/ATR)
    é produzido aqui e deve ser capturado pelo logger do bot com level WARNING.

    Uso no bot_v6.py:
        safe, reason = is_market_safe(price, raw_indicators,
                                      mode=trade_mode,
                                      after_stop_cooldown=_in_stop_cooldown(symbol))
        if not safe:
            logger.warning("🚫 %s bloqueado: %s", symbol, reason)
            continue
    """
    cfg = config or {}

    # ── Snapshot dos indicadores para auditoria ────────────────────────────────
    ema200  = indicators.get("ema200")
    ema50   = indicators.get("ema50")
    ema20   = indicators.get("ema20")
    atr_pct = indicators.get("atr_pct")
    rsi     = indicators.get("rsi")

    def _audit() -> str:
        """Linha de auditoria padronizada para todos os bloqueios."""
        def _f(v, fmt): return format(v, fmt) if v is not None else "N/A"
        return (
            f"[AUDIT] EMA20={_f(ema20, '.2f')} "
            f"EMA50={_f(ema50, '.2f')} "
            f"RSI={_f(rsi, '.1f')} "
            f"ATR%={_f(atr_pct, '.2f')} "
            f"EMA200={_f(ema200, '.2f')} "
            f"mode={mode} cooldown_stop={after_stop_cooldown}"
        )

    # ── 1. Validação básica dos dados ──────────────────────────────────────────
    if not price or price <= 0:
        return False, f"Preço inválido ou zero. {_audit()}"

    # ── 2. Filtro de tendência: não compra abaixo da EMA200 ───────────────────


    if ema200 and price < ema200 * 0.995:
        if mode == "PUMP" and price > ema200 * 0.980:
            pass # PUMP permite uma leve correção
        else:
            return False, f"Preço (${price:.2f}) abaixo da EMA200 (${ema200:.2f}). {_audit()}"

    # ── 3. Filtro de tendência de curto prazo: EMA20 < EMA50 ─────────────────
    # NOVO v6.5: em reversões, não entramos se EMA20 ainda está abaixo da EMA50.
    # Isso bloqueia entradas no meio de tendências de queda onde o score pode
    # ser artificialmente alto por candles de alívio.
    # PUMP bypassa este filtro (pode ocorrer mesmo com EMAs comprimidas).
    if mode == "REVERSAL" and ema20 and ema50:
        if ema20 < ema50:
            return False, (
                f"EMA20 (${ema20:.2f}) < EMA50 (${ema50:.2f}): "
                f"tendência de curto prazo ainda negativa. Reversão bloqueada. {_audit()}"
            )

    # ── 4. Filtro de exaustão vendedora: RSI < 45 ────────────────────────────
    # NOVO v6.5: reversões legítimas requerem que houve venda real antes.
    # RSI >= 45 significa que o mercado não chegou a sobrevenda — risco de
    # "bull trap" em continuação de queda.
    # Em cooldown pós-STOP, exigimos RSI ainda mais baixo (< 38).
    # PUMP bypassa este filtro.
    if mode == "REVERSAL" and rsi is not None:
        rsi_limit = float(cfg.get("rsi_reversal_limit", 38.0 if after_stop_cooldown else 45.0))
        if rsi >= rsi_limit:
            label = "cooldown pós-STOP" if after_stop_cooldown else "padrão"
            return False, (
                f"RSI={rsi:.1f} >= {rsi_limit:.0f} (limite {label}): "
                f"mercado sem exaustão vendedora suficiente. {_audit()}"
            )

    # ── 5. Filtro de volatilidade excessiva ───────────────────────────────────
    # ATR > 3% = mercado em pânico/ruído incontrolável (REVERSAL/BREAKOUT)
    # PUMP permite até 5%: alta volatilidade é esperada e desejada no momentum
    atr_max = float(cfg.get("atr_max_pct", 5.0 if mode == "PUMP" else 3.0))
    if atr_pct and atr_pct > atr_max:
        return False, (
            f"Volatilidade excessiva: ATR={atr_pct:.2f}% > limite {atr_max:.1f}%. "
            f"Risco de manipulação/ruído. {_audit()}"
        )

    # ── 6. Filtro de RSI extremamente sobrecomprado ───────────────────────────
    # Relevante principalmente para PUMP: RSI > 80 = topo iminente
    rsi_max = float(cfg.get("rsi_overbought_block", 80.0))
    if rsi and rsi > rsi_max:
        return False, (
            f"RSI={rsi:.1f} > {rsi_max:.0f}: sobrecomprado — risco de topo. {_audit()}"
        )

    # ── 7. Filtro de compressão de EMAs (REMOVIDO da lógica geral) ───────────
    # Este filtro foi incorporado no item 3 (EMA20 < EMA50) com lógica mais
    # precisa. Mantemos apenas como reforço extra para PUMP mode:
    # Filtro 7: para PUMP, só bloqueia se EMA20 estiver >3% abaixo da EMA50
    # (alinhado com is_market_trending_up pump_mode=True no bot — que aceita
    # momentum forte mesmo sem cruzamento de EMAs)
    if mode == "PUMP" and ema20 and ema50 and ema20 < ema50 * 0.970:
        return False, (
            f"EMA20 (${ema20:.2f}) >3% abaixo da EMA50 (${ema50:.2f}) "
            f"— queda estrutural ativa, PUMP bloqueado. {_audit()}"
        )

    return True, "OK"


# ══════════════════════════════════════════════════════════════
# 4. HELPERS DE AMBIENTE
# ══════════════════════════════════════════════════════════════

def require_env(key: str) -> str:
    value = os.getenv(key, "").strip()
    if not value:
        raise RuntimeError(
            f"Variável de ambiente obrigatória não definida: '{key}'. "
            f"Adicione ao arquivo .env na raiz do projeto."
        )
    return value


def get_env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


# ══════════════════════════════════════════════════════════════
# TESTE LOCAL
# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s | %(message)s")

    print("\n── Criptografia ─────────────────────────────")
    api_key = "minha-chave-super-secreta-da-coinex-12345"
    enc = encrypt_credential(api_key)
    dec = decrypt_credential(enc)
    print(f"Original : {api_key}")
    print(f"Cifrado  : {enc[:40]}...")
    print(f"Decifrado: {dec}")
    print(f"Match    : {api_key == dec}")
    print(f"Dupla enc evitada: {is_encrypted(enc)}")

    print("\n── is_market_safe — testes v6.5 ─────────────")

    # Bloqueado: EMA200
    s, r = is_market_safe(2100.0, {"ema200": 2200.0, "ema50": 2090.0, "ema20": 2080.0, "atr_pct": 1.2, "rsi": 38})
    print(f"[EMA200]   safe={s} | {r[:70]}")

    # Bloqueado: EMA20 < EMA50 em REVERSAL
    s, r = is_market_safe(2100.0, {"ema200": 1900.0, "ema50": 2090.0, "ema20": 2060.0, "atr_pct": 1.2, "rsi": 38}, mode="REVERSAL")
    print(f"[EMA trend] safe={s} | {r[:70]}")

    # Bloqueado: RSI muito alto para reversão
    s, r = is_market_safe(2100.0, {"ema200": 1900.0, "ema50": 2060.0, "ema20": 2070.0, "atr_pct": 1.2, "rsi": 50}, mode="REVERSAL")
    print(f"[RSI 50]   safe={s} | {r[:70]}")

    # Bloqueado: RSI alto em cooldown pós-STOP (exige < 38)
    s, r = is_market_safe(2100.0, {"ema200": 1900.0, "ema50": 2060.0, "ema20": 2070.0, "atr_pct": 1.2, "rsi": 41},
                          mode="REVERSAL", after_stop_cooldown=True)
    print(f"[RSI cooldown] safe={s} | {r[:70]}")

    # Permitido: todas as condições OK
    s, r = is_market_safe(2100.0, {"ema200": 1900.0, "ema50": 2060.0, "ema20": 2070.0, "atr_pct": 1.2, "rsi": 36}, mode="REVERSAL")
    print(f"[OK]       safe={s} | {r}")

    # PUMP com EMAs comprimidas: permitido se ema20 não está 1.5% abaixo da ema50
    s, r = is_market_safe(2100.0, {"ema200": 1900.0, "ema50": 2060.0, "ema20": 2058.0, "atr_pct": 1.2, "rsi": 60}, mode="PUMP")
    print(f"[PUMP]     safe={s} | {r}")