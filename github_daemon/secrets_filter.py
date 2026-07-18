"""
Detección y redacción de secretos.

Regla dura del proyecto: ningún texto pasa al LLM ni se persiste en el
catálogo sin pasar antes por scan_text()/redact(). Si se detecta un secreto
de alta confianza, el llamador debe tratarlo como bloqueante (ver daemon.py:
un repo con secretos detectados NO se usa para snippets, y el hallazgo se
redacta incluso en la descripción/README antes de tocar el LLM).

Esto es una red de seguridad razonable, no un sustituto de un scanner
dedicado (gitleaks, trufflehog, etc.). Si vas a usar este daemon en serio,
te recomiendo encadenar gitleaks como paso adicional.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

# Patrones de alta confianza para credenciales conocidas.
SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("aws_secret_key", re.compile(r"(?i)aws(.{0,20})?(secret|access)[_-]?key['\"]?\s*[:=]\s*['\"][0-9a-zA-Z/+]{40}['\"]")),
    ("github_token", re.compile(r"gh[pousr]_[0-9A-Za-z]{36,255}")),
    ("slack_token", re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,72}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("stripe_key", re.compile(r"sk_live_[0-9a-zA-Z]{24,}")),
    ("generic_bearer_jwt", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("generic_password_assign", re.compile(r"(?i)(password|passwd|pwd|secret)\s*[:=]\s*['\"][^'\"\s]{6,}['\"]")),
]


@dataclass
class SecretFinding:
    kind: str
    start: int
    end: int


def scan_text(text: str) -> list[SecretFinding]:
    """Devuelve hallazgos SIN exponer el valor del secreto (solo tipo y posición)."""
    findings: list[SecretFinding] = []
    if not text:
        return findings
    for kind, pattern in SECRET_PATTERNS:
        for m in pattern.finditer(text):
            findings.append(SecretFinding(kind=kind, start=m.start(), end=m.end()))
    findings.extend(_high_entropy_findings(text))
    return findings


def _shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    probs = [s.count(c) / len(s) for c in set(s)]
    return -sum(p * math.log2(p) for p in probs)


def _high_entropy_findings(text: str, min_len: int = 24, entropy_threshold: float = 4.3) -> list[SecretFinding]:
    """Heurística adicional: strings largas, sin espacios, de alta entropía
    (típico de tokens/API keys genéricas que no matchean un patrón conocido)."""
    findings = []
    for m in re.finditer(r"[A-Za-z0-9+/_\-]{%d,}" % min_len, text):
        token = m.group(0)
        if _shannon_entropy(token) >= entropy_threshold:
            findings.append(SecretFinding(kind="high_entropy_string", start=m.start(), end=m.end()))
    return findings


def contains_secrets(text: str) -> bool:
    return len(scan_text(text)) > 0


def redact(text: str) -> str:
    """Reemplaza cada hallazgo por un marcador [REDACTED:<tipo>]. Nunca conserva el valor original."""
    findings = sorted(scan_text(text), key=lambda f: f.start)
    if not findings:
        return text
    out = []
    cursor = 0
    for f in findings:
        if f.start < cursor:
            continue  # solapado con un hallazgo previo ya redactado
        out.append(text[cursor:f.start])
        out.append(f"[REDACTED:{f.kind}]")
        cursor = f.end
    out.append(text[cursor:])
    return "".join(out)
