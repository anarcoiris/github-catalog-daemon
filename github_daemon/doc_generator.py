"""
Genera dos tipos de documento a partir del catálogo:

1. HEAD.md — se REGENERA por completo en cada ciclo, siempre con los N
   repos más recientes primero (la "cabecera" que pide el usuario).
2. data/archive/YYYY-MM-DD.md — se añade (no se sobreescribe) por día,
   de más reciente a más antiguo dentro del día. Es la memoria histórica.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from .catalog_store import CatalogStore

HEAD_TEMPLATE = """# Catálogo de GitHub — cabecera

_Regenerado: {generated_at} UTC · {count} entradas más recientes de {total} totales._

| Repo | Lenguaje | ★ | Score calidad | Score novedad | Resumen |
|---|---|---|---|---|---|
{rows}
"""

ROW_TEMPLATE = "| [{full_name}]({url}) | {language} | {stars} | {quality_score} | {novelty_score} | {summary} |"


def _row(r) -> str:
    summary = (r["llm_summary"] or "").replace("\n", " ").replace("|", "/")[:160]
    return ROW_TEMPLATE.format(
        full_name=r["full_name"],
        url=r["url"],
        language=r["language"] or "—",
        stars=r["stars"],
        quality_score=r["quality_score"],
        novelty_score=r["novelty_score"],
        summary=summary,
    )


def generate_head(store: CatalogStore, out_dir: str, n: int = 100) -> str:
    recent = store.get_recent(limit=n)
    total = len(list(store.iter_all()))
    rows = "\n".join(_row(r) for r in recent) or "| _(vacío todavía)_ | | | | | |"
    content = HEAD_TEMPLATE.format(
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        count=len(recent),
        total=total,
        rows=rows,
    )
    path = os.path.join(out_dir, "HEAD.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def generate_daily_archive(store: CatalogStore, date_str: str, archive_dir: str) -> str:
    entries = store.get_seen_on_date(date_str)
    lines = [f"# Archivo — {date_str}", "", f"{len(entries)} repos catalogados este día (más reciente primero).", ""]
    for r in entries:
        lines.append(f"## [{r['full_name']}]({r['url']})")
        lines.append(f"- lenguaje: {r['language'] or '—'} · estrellas: {r['stars']} · licencia: {r['license_spdx'] or 'sin licencia'}")
        lines.append(f"- score calidad: {r['quality_score']} · score novedad: {r['novelty_score']}")
        tags = json.loads(r["tags"] or "[]")
        if tags:
            lines.append(f"- tags: {', '.join(tags)}")
        risk = json.loads(r["risk_flags"] or "[]")
        if risk:
            lines.append(f"- avisos: {', '.join(risk)}")
        lines.append(f"- resumen: {r['llm_summary']}")
        lines.append("")
    path = os.path.join(archive_dir, f"{date_str}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path
