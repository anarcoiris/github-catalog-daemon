"""
Cliente ligero para la API REST de GitHub.

Cubre dos fuentes de datos, tal como se describe en el README:
- search_repositories(): backfill histórico (Search API, ordenado por fecha de creación)
- list_public_events(): cola casi en tiempo real (Events API con ETag)

Respeta los rate limits de GitHub (5000 req/h autenticado, 60/h sin token)
durmiendo automáticamente cuando el remaining se agota.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Iterator, Optional

import requests

logger = logging.getLogger("github_daemon.github_client")

API_ROOT = "https://api.github.com"


@dataclass
class RateLimitInfo:
    limit: int
    remaining: int
    reset_epoch: int

    @property
    def seconds_until_reset(self) -> float:
        return max(0.0, self.reset_epoch - time.time())


class GitHubClient:
    def __init__(self, token: Optional[str] = None, user_agent: str = "github-catalog-daemon/0.1"):
        self.session = requests.Session()
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": user_agent,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.session.headers.update(headers)
        self._events_etag: Optional[str] = None

    # ---------- utilidades internas ----------

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        url = path if path.startswith("http") else f"{API_ROOT}{path}"
        resp = self.session.request(method, url, **kwargs)
        self._respect_rate_limit(resp)
        return resp

    def _respect_rate_limit(self, resp: requests.Response) -> None:
        try:
            remaining = int(resp.headers.get("X-RateLimit-Remaining", "1"))
            reset_epoch = int(resp.headers.get("X-RateLimit-Reset", "0"))
        except ValueError:
            return
        if resp.status_code == 403 and remaining == 0:
            sleep_for = max(1.0, reset_epoch - time.time()) + 1
            logger.warning("Rate limit agotado. Durmiendo %.0f s hasta el reset.", sleep_for)
            time.sleep(sleep_for)
        elif remaining < 5:
            # Colchón de seguridad: si quedan pocas llamadas, ve más despacio.
            sleep_for = max(0.0, min(5.0, reset_epoch - time.time()))
            if sleep_for:
                logger.info("Cerca del límite (remaining=%s). Pausa breve de %.1fs.", remaining, sleep_for)
                time.sleep(sleep_for)

    # ---------- Events API (tiempo real) ----------

    def list_public_events(self) -> tuple[list[dict[str, Any]], bool]:
        """
        Devuelve (eventos, hubo_cambios). Usa ETag para no gastar cuota si
        no hay eventos nuevos desde la última llamada.
        Nota: este endpoint solo expone ~300 eventos globales recientes;
        es una ventana, no el firehose completo. Para cobertura histórica
        completa usa GH Archive (ver README).
        """
        headers = {}
        if self._events_etag:
            headers["If-None-Match"] = self._events_etag
        resp = self._request("GET", "/events", headers=headers, params={"per_page": 100})
        if resp.status_code == 304:
            return [], False
        resp.raise_for_status()
        self._events_etag = resp.headers.get("ETag")
        return resp.json(), True

    # ---------- Search API (backfill) ----------

    def search_repositories(
        self,
        query: str,
        sort: str = "created",
        order: str = "desc",
        page: int = 1,
        per_page: int = 100,
    ) -> dict[str, Any]:
        """
        La Search API limita a 1000 resultados por consulta. Para bucear más
        atrás en el tiempo, el daemon particiona por rangos de fecha
        (ver daemon.py: _date_windows()).
        """
        resp = self._request(
            "GET",
            "/search/repositories",
            params={"q": query, "sort": sort, "order": order, "page": page, "per_page": per_page},
        )
        resp.raise_for_status()
        return resp.json()

    # ---------- Metadatos de un repo ----------

    def get_repo(self, full_name: str) -> dict[str, Any]:
        resp = self._request("GET", f"/repos/{full_name}")
        resp.raise_for_status()
        return resp.json()

    def get_readme_text(self, full_name: str) -> Optional[str]:
        resp = self._request(
            "GET", f"/repos/{full_name}/readme", headers={"Accept": "application/vnd.github.raw+json"}
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.text

    def get_top_level_contents(self, full_name: str) -> list[dict[str, Any]]:
        resp = self._request("GET", f"/repos/{full_name}/contents/")
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        return resp.json()

    def get_file_text(self, full_name: str, path: str, max_bytes: int = 20_000) -> Optional[str]:
        """Descarga un único archivo como texto plano (para snippets), acotado en tamaño."""
        resp = self._request(
            "GET", f"/repos/{full_name}/contents/{path}", headers={"Accept": "application/vnd.github.raw+json"}
        )
        if resp.status_code != 200:
            return None
        content = resp.content[:max_bytes]
        try:
            return content.decode("utf-8", errors="replace")
        except Exception:
            return None
