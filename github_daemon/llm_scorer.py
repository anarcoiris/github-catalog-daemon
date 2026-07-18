"""
Enriquecimiento de cada repo mediante la API de Anthropic.

Entrada: metadata del repo + un extracto de README (ya redactado por
secrets_filter, ver daemon.py). Salida: JSON con descripción corta,
tags, y una puntuación cualitativa según una rúbrica explícita.

El prompt pide EXPLÍCITAMENTE que el modelo no reproduzca código textual
del repo (evita duplicar contenido con licencia ajena dentro del catálogo).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

import anthropic

logger = logging.getLogger("github_daemon.llm_scorer")

MODEL = "claude-sonnet-4-6"

RUBRIC = """Evalúa el repositorio con esta rúbrica (cada eje 1-10):
- claridad_documentacion: ¿el README explica qué hace y cómo usarlo?
- organizacion: ¿la estructura de archivos de nivel superior sugiere un proyecto cuidado?
- originalidad: ¿aporta algo distinto a alternativas comunes, o es un boilerplate/fork trivial?
- utilidad_potencial: ¿para quién y para qué podría servir esto?
Además da: resumen (2-3 frases, sin copiar texto literal largo del README),
tags (3-6 palabras clave en minúsculas), y risk_flags (lista corta; usa
"sin_readme", "posible_placeholder", "posible_proyecto_educativo", etc. si aplica; [] si no hay nada relevante).
No hace falta que reproduzcas fragmentos de código."""

SYSTEM_PROMPT = f"""Eres un analista que cataloga repositorios públicos de GitHub.
Responde ÚNICAMENTE con un objeto JSON válido, sin texto adicional ni backticks,
con estas claves exactas: resumen, tags, claridad_documentacion, organizacion,
originalidad, utilidad_potencial, risk_flags.
{RUBRIC}"""


@dataclass
class ScoreResult:
    resumen: str
    tags: list[str]
    claridad_documentacion: int
    organizacion: int
    originalidad: int
    utilidad_potencial: int
    risk_flags: list[str] = field(default_factory=list)

    @property
    def quality_score(self) -> float:
        return round((self.claridad_documentacion + self.organizacion + self.utilidad_potencial) / 3, 2)

    @property
    def novelty_score(self) -> float:
        return float(self.originalidad)

    def to_dict(self) -> dict[str, Any]:
        return {
            "resumen": self.resumen,
            "tags": self.tags,
            "claridad_documentacion": self.claridad_documentacion,
            "organizacion": self.organizacion,
            "originalidad": self.originalidad,
            "utilidad_potencial": self.utilidad_potencial,
            "risk_flags": self.risk_flags,
            "quality_score": self.quality_score,
            "novelty_score": self.novelty_score,
        }


class LLMScorer:
    def __init__(self, api_key: Optional[str] = None):
        self.client = anthropic.Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"))

    def score_repo(
        self,
        repo_meta: dict[str, Any],
        readme_excerpt_redacted: str,
        top_level_files: list[str],
    ) -> Optional[ScoreResult]:
        user_content = (
            f"nombre: {repo_meta.get('full_name')}\n"
            f"descripcion_github: {repo_meta.get('description') or '(sin descripción)'}\n"
            f"lenguaje_principal: {repo_meta.get('language') or 'desconocido'}\n"
            f"estrellas: {repo_meta.get('stargazers_count', 0)}\n"
            f"forks: {repo_meta.get('forks_count', 0)}\n"
            f"archivos_nivel_superior: {', '.join(top_level_files[:30]) or '(vacío)'}\n"
            f"readme_extracto (redactado, max 4000 chars):\n{readme_excerpt_redacted[:4000] or '(sin README)'}"
        )
        try:
            resp = self.client.messages.create(
                model=MODEL,
                max_tokens=600,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_content}],
            )
            raw = "".join(block.text for block in resp.content if getattr(block, "type", None) == "text")
            raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            data = json.loads(raw)
            return ScoreResult(
                resumen=data.get("resumen", ""),
                tags=list(data.get("tags", [])),
                claridad_documentacion=int(data.get("claridad_documentacion", 0)),
                organizacion=int(data.get("organizacion", 0)),
                originalidad=int(data.get("originalidad", 0)),
                utilidad_potencial=int(data.get("utilidad_potencial", 0)),
                risk_flags=list(data.get("risk_flags", [])),
            )
        except Exception:
            logger.exception("Fallo al puntuar %s con el LLM", repo_meta.get("full_name"))
            return None
