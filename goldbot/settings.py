"""Nastavenia v súbore .env (vedľa projektu). Dajú sa meniť aj z webového rozhrania (záložka Nastavenia).

Tajné hodnoty (tokeny, heslá) sa do prehliadača nikdy neposielajú celé – len informácia, či sú vyplnené.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"

FIELDS = [
    # (kľúč, popis, tajné, skupina)
    ("ANTHROPIC_API_KEY", "Claude API kľúč (console.anthropic.com)", True, "Claude AI"),
    ("CLAUDE_MODEL", "Model Claude", False, "Claude AI"),
    ("RSTOCKSTRADER_TOKEN", "API token (R StocksTrader → Settings → API integration)", True, "RoboForex – R StocksTrader"),
    ("RSTOCKSTRADER_ACCOUNT_ID", "ID demo účtu (prázdne = prvý demo účet)", False, "RoboForex – R StocksTrader"),
    ("RSTOCKSTRADER_TICKER", "Ticker zlata", False, "RoboForex – R StocksTrader"),
    ("MT5_LOGIN", "Číslo demo účtu MT5", False, "RoboForex – MetaTrader 5"),
    ("MT5_PASSWORD", "Heslo k demo účtu MT5", True, "RoboForex – MetaTrader 5"),
    ("MT5_SERVER", "Server (napr. RoboForex-Demo)", False, "RoboForex – MetaTrader 5"),
    ("MT5_SYMBOL", "Symbol zlata v MT5", False, "RoboForex – MetaTrader 5"),
    ("MT5_PATH", "Cesta k terminal64.exe (voliteľné)", False, "RoboForex – MetaTrader 5"),
]
DEFAULTS = {"CLAUDE_MODEL": "claude-opus-5-5", "RSTOCKSTRADER_TICKER": "XAUUSD", "MT5_SERVER": "RoboForex-Demo",
            "MT5_SYMBOL": "XAUUSD"}
KEYS = {f[0] for f in FIELDS}


def read_env(path: Path = ENV_PATH) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def load_env(path: Path = ENV_PATH) -> None:
    """Načíta .env do os.environ (premenné nastavené v systéme majú prednosť)."""
    for k, v in {**DEFAULTS, **read_env(path)}.items():
        if v != "" and not os.environ.get(k):
            os.environ[k] = v


def public_view() -> list[dict]:
    vals = {**DEFAULTS, **read_env()}
    res = []
    for key, label, secret, group in FIELDS:
        v = os.environ.get(key) or vals.get(key, "")
        res.append({"key": key, "label": label, "secret": secret, "group": group,
                    "set": bool(v), "value": "" if secret else v,
                    "hint": (f"•••• {v[-4:]}" if secret and len(v) > 8 else ("vyplnené" if v else ""))})
    return res


def save(updates: dict[str, str], path: Path = ENV_PATH) -> None:
    """Uloží zmeny do .env. Prázdna hodnota pri tajnom poli = ponechať pôvodnú; "-" = vymazať."""
    secret = {f[0] for f in FIELDS if f[2]}
    cur = read_env(path)
    for k, v in updates.items():
        if k not in KEYS:
            continue
        v = str(v).strip().replace("\n", "").replace("\r", "")
        if k in secret and v == "":
            continue
        if v == "-":
            v = ""
        cur[k] = v
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)
    lines = ["# GoldBot nastavenia – NEZDIEĽAJTE tento súbor (obsahuje tokeny).", ""]
    lines += [f"{k}={v}" for k, v in cur.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
