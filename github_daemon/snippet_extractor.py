"""
Extrae un fragmento corto de código como "aportación destacada" de un repo.

Doble candado antes de guardar nada:
1. license_utils.is_snippet_allowed() — solo licencias OSI permisivas.
2. secrets_filter.redact() — como red de seguridad final, SIEMPRE se pasa
   el texto por redact() antes de escribirlo a disco, incluso si el repo
   "debería" estar limpio.

El snippet se guarda como excerpt corto (no el archivo completo) con
cabecera de atribución (fuente, licencia, fecha de recuperación).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from . import secrets_filter
from .github_client import GitHubClient
from .license_utils import is_snippet_allowed

MAX_SNIPPET_LINES = 60
CANDIDATE_ENTRYPOINTS = [
    "main.py", "app.py", "index.js", "index.ts", "src/main.rs", "src/main.py",
    "cmd/main.go", "main.go", "src/index.js", "src/index.ts",
]


def extract_candidate_snippet(
    client: GitHubClient,
    full_name: str,
    license_spdx: Optional[str],
    top_level_files: list[str],
    out_dir: str,
) -> Optional[str]:
    if not is_snippet_allowed(license_spdx):
        return None

    target_path = next((p for p in CANDIDATE_ENTRYPOINTS if p.split("/")[-1] in top_level_files), None)
    if not target_path:
        return None

    raw = client.get_file_text(full_name, target_path)
    if not raw:
        return None

    if secrets_filter.contains_secrets(raw):
        # Bloqueante: no guardamos snippet de un archivo con secretos detectados,
        # aunque la licencia lo permitiese.
        return None

    excerpt_lines = raw.splitlines()[:MAX_SNIPPET_LINES]
    excerpt = secrets_filter.redact("\n".join(excerpt_lines))

    header = (
        f"# Fuente: https://github.com/{full_name}/blob/main/{target_path}\n"
        f"# Licencia: {license_spdx}\n"
        f"# Recuperado: {datetime.now(timezone.utc).isoformat()}\n"
        f"# (excerpt de {len(excerpt_lines)} líneas; ver el repo original para el archivo completo)\n\n"
    )

    safe_name = full_name.replace("/", "__")
    out_path = os.path.join(out_dir, f"{safe_name}.snippet.txt")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header + excerpt)
    return out_path
