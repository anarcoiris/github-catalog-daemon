# Daemon de catalogación de GitHub

Un daemon que recorre repositorios públicos de GitHub, los enriquece con un
LLM (Claude) y mantiene un catálogo con descripción, puntuación cualitativa,
documentos generados, un grafo de relaciones y snippets de código destacados
— siempre respetando licencia y sin guardar secretos.

## Qué NO hace (léelo antes de nada)

**No captura "todo lo que se crea en GitHub en cada momento".** Nadie fuera
de GitHub puede hacer eso con recursos normales: se generan decenas de
millones de eventos públicos al día. Este daemon usa dos fuentes realistas:

- **Search API** (`backfill`): para reconstruir historia hacia atrás,
  particionada por ventanas de fecha (la Search API tope a 1000 resultados
  por consulta).
- **Events API** (`tail`): polling con ETag del feed `/events`, que expone
  ~300 eventos públicos globales recientes. Es una ventana, no el firehose
  completo — eventos entre polls se pierden.

Si necesitas cobertura verdaderamente completa e histórica, la vía estándar
es ingerir [GH Archive](https://www.gharchive.org) (volcados horarios
completos) o el dataset público de BigQuery `githubarchive`. El código está
organizado (`github_client.py`, `daemon.py`) para que añadir un tercer modo
`gharchive` sea sencillo — no está incluido porque requiere infraestructura
adicional (descarga/streaming de gzips grandes o acceso a BigQuery) que no
todo el mundo necesita para empezar.

## Ética y legal — cómo está tratado

- **Secretos**: `secrets_filter.py` escanea (patrones de claves conocidas +
  heurística de entropía) y redacta CUALQUIER texto antes de que toque el
  LLM o el disco. Un repo con secretos detectados nunca genera snippet, aunque
  su licencia lo permitiera. No es un sustituto de gitleaks/trufflehog para
  uso serio — es una red de seguridad razonable, encádalos si te preocupa.
- **Licencias**: solo se guarda metadata (nombre, descripción, lenguaje,
  estrellas, link de vuelta) para TODOS los repos. Los *snippets de código*
  (fragmentos cortos, nunca el archivo completo) solo se generan si GitHub
  reporta una licencia OSI permisiva (`license_utils.py`: MIT, Apache-2.0,
  BSD, ISC, Unlicense, CC0). Copyleft o sin licencia → solo metadata.
- **Atribución**: todo snippet lleva cabecera con la URL exacta, la licencia
  y la fecha de recogida.
- **Rate limits / ToS**: `github_client.py` respeta las cabeceras de rate
  limit de GitHub y duerme automáticamente. Revisa también la
  [Acceptable Use Policy](https://docs.github.com/site-policy/acceptable-use-policies)
  de GitHub antes de operar esto a gran escala o de redistribuir el catálogo.
- **Coste de LLM**: `max_llm_calls_per_cycle` limita cuántas llamadas se
  hacen por ciclo — súbelo con cuidado, cada repo enriquecido cuesta una
  llamada a la API de Anthropic.

## Instalación

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
cp .env.example .env   # rellena tus claves, luego: export $(cat .env | xargs)
```

Necesitas:
- `GITHUB_TOKEN`: un [personal access token](https://github.com/settings/tokens)
  sin scopes especiales (solo lectura pública) — solo para subir el rate
  limit de 60 a 5000 req/hora.
- `ANTHROPIC_API_KEY`: tu clave de la API de Anthropic.

## Uso

```bash
# Solo backfill histórico hasta la fecha de config.yaml
python -m github_daemon.daemon --mode backfill

# Solo la cola en vivo (asume que el backfill ya corrió)
python -m github_daemon.daemon --mode tail

# Ambas fases seguidas (por defecto)
python -m github_daemon.daemon --mode both
```

Detén con `Ctrl+C` — el daemon cierra limpio (termina el repo en curso,
regenera documentos, cierra la base de datos).

## Qué genera, dentro de `data/`

- `catalog.db` — SQLite, la fuente de verdad (clave: `owner/repo`).
- `HEAD.md` — **se regenera entero en cada ciclo**, con los repos más
  recientes primero. Es la "cabecera siempre actualizada" que pediste.
- `archive/YYYY-MM-DD.md` — un documento por día, acumulativo, con el
  detalle completo de cada repo visto ese día (más reciente → más antiguo).
- `catalog_graph.graphml` / `catalog_graph.json` — grafo repo↔lenguaje↔tag,
  para abrir en Gephi/Cytoscape o cargar en una visualización D3.
- `snippets/*.snippet.txt` — fragmentos cortos de código, solo de repos con
  licencia permisiva, con cabecera de atribución.

## Extender la puntuación con señales de uso/rendimiento

Ahora mismo `quality_score`/`novelty_score` salen solo del LLM (rúbrica en
`llm_scorer.py`). Para incorporar "feedback real" como pides, los puntos de
extensión naturales son:

- **Uso**: estrellas/forks ya están en el catálogo; puedes añadir series
  temporales (guardando snapshots) para medir *velocidad* de crecimiento,
  no solo el total.
- **Rendimiento**: para paquetes publicados, consultar descargas en
  `pypi.org`/`registry.npmjs.org` (ambos dominios ya permitidos si corres
  esto en un entorno con la misma allowlist que este sandbox).
- **Feedback**: issues cerrados vs abiertos, tiempo medio de respuesta a PRs
  (vía `GET /repos/{full_name}/issues` y `/pulls`), como proxy de
  mantenimiento activo.

Cada una de estas es una función nueva en un módulo `signals.py` que
alimente `RepoRecord` antes del `upsert`; el esquema de `catalog_store.py`
ya tiene sitio para más columnas.

## Limitaciones conocidas

- Sin backoff exponencial sofisticado (solo respeta el `Reset` de rate limit).
- `tail_forever()` no deduplica eventos repetidos entre polls más allá de
  `already_processed()` a nivel de repo (no de evento).
- El grafo crece sin límite — para catálogos grandes, considera exportar
  solo un subconjunto (p.ej. `quality_score` alto) para visualizar.
