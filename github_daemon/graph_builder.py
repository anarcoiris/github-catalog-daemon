"""
Construye un grafo del catálogo con networkx:
- nodos "repo" (atributos: score, estrellas, lenguaje)
- nodos "lenguaje" y "tag"
- aristas repo->lenguaje y repo->tag

Se exporta a GraphML (para Gephi/Cytoscape) y a JSON nodes/links (para
una visualización web simple tipo D3/vis.js).
"""

from __future__ import annotations

import json
import os

import networkx as nx

from .catalog_store import CatalogStore


def build_graph(store: CatalogStore) -> nx.Graph:
    g = nx.Graph()
    for r in store.iter_all():
        repo_id = f"repo::{r['full_name']}"
        g.add_node(
            repo_id,
            kind="repo",
            label=r["full_name"],
            stars=r["stars"],
            quality_score=r["quality_score"] or 0,
            novelty_score=r["novelty_score"] or 0,
        )
        if r["language"]:
            lang_id = f"lang::{r['language']}"
            g.add_node(lang_id, kind="language", label=r["language"])
            g.add_edge(repo_id, lang_id, relation="written_in")
        for tag in json.loads(r["tags"] or "[]"):
            tag_id = f"tag::{tag}"
            g.add_node(tag_id, kind="tag", label=tag)
            g.add_edge(repo_id, tag_id, relation="tagged")
    return g


def export_graphml(g: nx.Graph, path: str) -> str:
    nx.write_graphml(g, path)
    return path


def export_json(g: nx.Graph, path: str) -> str:
    data = nx.node_link_data(g, edges="links")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path
