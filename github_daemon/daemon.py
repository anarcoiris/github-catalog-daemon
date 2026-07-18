"""
Punto de entrada del daemon.

Dos fases, ambas pasan cada repo por el mismo pipeline (_process_repo):

  FASE A — backfill(): recorre la Search API hacia atrás en el tiempo,
  particionando por ventanas de fecha para sortear el límite de 1000
  resultados por consulta. Es un proceso finito y reanudable (usa
  already_processed() para no repetir trabajo).

  FASE B — tail_forever(): poll continuo de /events (Events API) para
  ir empujando la cabecera con lo más nuevo. Esto es lo que se acerca
  a "tiempo real", con la salvedad de que /events es una ventana de
  los últimos ~300 eventos globales, no el firehose completo (ver README
  para la opción de ingerir GH Archive si necesitas cobertura total).

Pipeline por repo:
  metadata -> filtros de config -> README+licencia -> filtro de secretos
  -> LLM scorer -> snippet (si procede) -> upsert en catálogo
  -> regenerar HEAD.md / archivo diario / grafo
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Optional

import yaml

from . import doc_generator, graph_builder, secrets_filter, snippet_extractor
from .catalog_store import CatalogStore, RepoRecord
from .github_client import GitHubClient
from .license_utils import license_note
from .llm_scorer import LLMScorer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("github_daemon.daemon")

_shutdown = False


def _handle_signal(signum, frame):
    global _shutdown
    logger.info("Señal %s recibida, cerrando después del ciclo actual...", signum)
    _shutdown = True


class Daemon:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        out_dir = config["output_dir"]
        os.makedirs(out_dir, exist_ok=True)
        os.makedirs(os.path.join(out_dir, "archive"), exist_ok=True)
        os.makedirs(os.path.join(out_dir, "snippets"), exist_ok=True)

        self.client = GitHubClient(token=os.environ.get(config.get("github_token_env", "GITHUB_TOKEN")))
        self.store = CatalogStore(os.path.join(out_dir, "catalog.db"))
        self.scorer = LLMScorer(api_key=os.environ.get(config.get("anthropic_key_env", "ANTHROPIC_API_KEY")))

        self.filters = config.get("filters", {})
        self.max_llm_calls_per_cycle = config.get("max_llm_calls_per_cycle", 50)

    # ---------------- filtros de config ----------------

    def _passes_filters(self, repo_meta: dict[str, Any]) -> bool:
        f = self.filters
        if f.get("languages") and (repo_meta.get("language") or "").lower() not in [
            l.lower() for l in f["languages"]
        ]:
            return False
        if f.get("min_stars") and repo_meta.get("stargazers_count", 0) < f["min_stars"]:
            return False
        if f.get("topics"):
            repo_topics = set(t.lower() for t in repo_meta.get("topics", []))
            if not repo_topics.intersection(t.lower() for t in f["topics"]):
                return False
        return True

    # ---------------- pipeline por repo ----------------

    def _process_repo(self, full_name: str, llm_budget: list[int]) -> None:
        if self.store.already_processed(full_name):
            return
        try:
            repo_meta = self.client.get_repo(full_name)
        except Exception:
            logger.warning("No se pudo leer metadata de %s", full_name)
            return

        if repo_meta.get("private"):
            return
        if not self._passes_filters(repo_meta):
            return
        if llm_budget[0] <= 0:
            return  # control de coste: presupuesto de llamadas LLM agotado este ciclo

        license_spdx = (repo_meta.get("license") or {}).get("spdx_id")
        logger.info("Procesando %s (%s)", full_name, license_note(license_spdx))

        readme = self.client.get_readme_text(full_name) or ""
        readme_redacted = secrets_filter.redact(readme)

        try:
            contents = self.client.get_top_level_contents(full_name)
            top_level_files = [c["name"] for c in contents if c.get("type") == "file"]
        except Exception:
            top_level_files = []

        result = self.scorer.score_repo(repo_meta, readme_redacted, top_level_files)
        llm_budget[0] -= 1
        if result is None:
            return

        snippet_path = snippet_extractor.extract_candidate_snippet(
            self.client, full_name, license_spdx, top_level_files,
            os.path.join(self.config["output_dir"], "snippets"),
        )

        record = RepoRecord(
            full_name=full_name,
            created_at=repo_meta.get("created_at"),
            language=repo_meta.get("language"),
            stars=repo_meta.get("stargazers_count", 0),
            forks=repo_meta.get("forks_count", 0),
            license_spdx=license_spdx,
            github_description=repo_meta.get("description"),
            llm_summary=result.resumen,
            tags=result.tags,
            quality_score=result.quality_score,
            novelty_score=result.novelty_score,
            risk_flags=result.risk_flags,
            url=repo_meta.get("html_url", f"https://github.com/{full_name}"),
            snippet_path=snippet_path,
        )
        self.store.upsert(record)

    def _regenerate_outputs(self) -> None:
        out_dir = self.config["output_dir"]
        doc_generator.generate_head(self.store, out_dir, n=self.config.get("head_size", 100))
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        doc_generator.generate_daily_archive(self.store, today, os.path.join(out_dir, "archive"))
        g = graph_builder.build_graph(self.store)
        graph_builder.export_graphml(g, os.path.join(out_dir, "catalog_graph.graphml"))
        graph_builder.export_json(g, os.path.join(out_dir, "catalog_graph.json"))

    # ---------------- FASE A: backfill ----------------

    def _date_windows(self, start: datetime, end: datetime, step_days: int) -> Iterator[tuple[datetime, datetime]]:
        cursor = start
        while cursor > end:
            window_end = cursor
            window_start = max(cursor - timedelta(days=step_days), end)
            yield window_start, window_end
            cursor = window_start

    def backfill(self) -> None:
        cfg = self.config["backfill"]
        start = datetime.now(timezone.utc)
        end = datetime.fromisoformat(cfg["until_date"]).replace(tzinfo=timezone.utc)
        base_query = cfg.get("search_query", "stars:>0")

        for window_start, window_end in self._date_windows(start, end, cfg.get("window_days", 1)):
            if _shutdown:
                break
            q = f"{base_query} created:{window_start.date()}..{window_end.date()}"
            page = 1
            llm_budget = [self.max_llm_calls_per_cycle]
            while True:
                data = self.client.search_repositories(q, page=page)
                items = data.get("items", [])
                if not items:
                    break
                for item in items:
                    self._process_repo(item["full_name"], llm_budget)
                    if llm_budget[0] <= 0 or _shutdown:
                        break
                if len(items) < 100 or page >= 10 or llm_budget[0] <= 0 or _shutdown:
                    break
                page += 1
            self._regenerate_outputs()
            logger.info("Ventana %s..%s procesada.", window_start.date(), window_end.date())

    # ---------------- FASE B: cola en vivo ----------------

    def tail_forever(self) -> None:
        poll_interval = self.config.get("poll_interval_seconds", 60)
        while not _shutdown:
            events, changed = self.client.list_public_events()
            if changed:
                llm_budget = [self.max_llm_calls_per_cycle]
                for ev in events:
                    if ev.get("type") not in ("CreateEvent", "PublicEvent", "PushEvent"):
                        continue
                    repo = ev.get("repo", {})
                    full_name = repo.get("name")
                    if not full_name:
                        continue
                    self._process_repo(full_name, llm_budget)
                    if llm_budget[0] <= 0 or _shutdown:
                        break
                self._regenerate_outputs()
            for _ in range(poll_interval):
                if _shutdown:
                    break
                time.sleep(1)

    def close(self) -> None:
        self.store.close()


def load_config(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def main() -> None:
    parser = argparse.ArgumentParser(description="Daemon de catalogación de GitHub")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--mode", choices=["backfill", "tail", "both"], default="both")
    args = parser.parse_args()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    config = load_config(args.config)
    daemon = Daemon(config)
    try:
        if args.mode in ("backfill", "both"):
            daemon.backfill()
        if args.mode in ("tail", "both") and not _shutdown:
            daemon.tail_forever()
    finally:
        daemon.close()


if __name__ == "__main__":
    main()
