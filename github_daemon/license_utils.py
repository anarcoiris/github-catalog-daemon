"""
Política de licencias del catálogo.

Regla del proyecto: SIEMPRE se puede guardar metadata (nombre, descripción,
lenguaje, estrellas, topics, link). Solo se guardan EXCERPTS de código
(snippets) cuando el repo tiene una licencia OSI permisiva identificada.
Si no hay licencia (all-rights-reserved por defecto) o es una licencia
restrictiva/no reconocida, el catálogo se queda solo con metadata + link
de vuelta al repo original.
"""

from __future__ import annotations

# Identificadores SPDX (tal como los devuelve GitHub en repo["license"]["spdx_id"])
PERMISSIVE_FOR_SNIPPETS = {
    "mit",
    "apache-2.0",
    "bsd-2-clause",
    "bsd-3-clause",
    "isc",
    "unlicense",
    "cc0-1.0",
    "0bsd",
}

# Licencias con copyleft: se catalogan (metadata) pero no se extraen snippets
# sin más análisis, porque redistribuir el fragmento puede arrastrar obligaciones.
COPYLEFT = {"gpl-2.0", "gpl-3.0", "agpl-3.0", "lgpl-2.1", "lgpl-3.0", "mpl-2.0"}


def is_snippet_allowed(spdx_id: str | None) -> bool:
    if not spdx_id:
        return False
    return spdx_id.lower() in PERMISSIVE_FOR_SNIPPETS


def license_note(spdx_id: str | None) -> str:
    if not spdx_id or spdx_id.lower() in {"noassertion", "none"}:
        return "Sin licencia detectada -> todos los derechos reservados por defecto. Solo metadata."
    key = spdx_id.lower()
    if key in PERMISSIVE_FOR_SNIPPETS:
        return f"Licencia permisiva ({spdx_id}) -> snippets cortos permitidos con atribución."
    if key in COPYLEFT:
        return f"Licencia copyleft ({spdx_id}) -> solo metadata, sin extracción de snippets."
    return f"Licencia no clasificada ({spdx_id}) -> por precaución, solo metadata."
