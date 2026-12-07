# PTLC Pipeline — Architecture & Correlation Algorithm

## 1. System Architecture
PTLC Pipeline decouples the Streamlit frontend (`ui/`) from the FastAPI backend (`api/`) over HTTP/JSON, persisting run metadata and metrics in a relational database (`sqlite` locally, PostgreSQL via `DATABASE_URL` in production) and storing generated files via an `ArtifactStore` abstraction.

## 2. HAR 1.2 Correlation Algorithm

### Step 1: Parsing & Filtering
`api/correlator/har_parser.py` ingests HAR 1.2 JSON logs and filters noise before alignment:
- Excludes static extensions (`.png`, `.css`, `.js`, `.woff2`, `.map`, etc.) and analytics/tracking domains (`google-analytics.com`, `googletagmanager.com`, `doubleclick.net`, `segment.io`, `mixpanel.com`, `hotjar.com`, `sentry.io`, etc.).
- Supports optional `include_domains` allowlists and `exclude_domains`/`exclude_extensions` overrides.
- Retains `document`, `xhr`, `fetch`, and inferred API/HTML requests.

### Step 2: Request Alignment
`api/correlator/aligner.py` normalizes dynamic URL path segments (integers, UUIDs, long hex/token strings) into `{id}` and runs `SequenceMatcher` over `(method, normalized_path)` pairs so two sessions align even if minor stray requests occur.

### Step 3: Multi-Surface Diffing
`api/correlator/engine.py` compares each aligned pair across:
1. URL path segments
2. Query parameters
3. Non-volatile headers (`Authorization`, CSRF headers, custom tokens)
4. Cookies
5. Form-urlencoded bodies
6. Flattened JSON request bodies

User-defined `ignore_fields`, `ignore_values`, and `extra_rules` from YAML overrides are applied, and credential fields (`username`, `password`, etc.) are reserved for CSV Data Set parameterization in Phase 2.

### Step 4: Earliest-Response Lookup & Extractor Selection
For each dynamic difference `(val1, val2)`, the engine searches prior responses (`0 .. target_idx - 1`) in earliest-first order and verifies every candidate extractor against **both** HAR 1 and HAR 2:
- **JSON responses**: `JSONPostProcessor` (`$.path.to.field`)
- **`Set-Cookie` / Response Headers / Redirect `Location`**: `RegexExtractor` (`useHeaders=true` or `URL`)
- **HTML / Text responses**: `BoundaryExtractor` (concise left/right boundaries) or `RegexExtractor`

OAuth 2.0 token responses containing `access_token` automatically generate a reusable token extraction section (`access_token`, `refresh_token`, `expires_in`).

### Step 5: Uncorrelated Values & Verified AI Fallback
Values with no verified source in any earlier response are reported explicitly as `uncorrelated, needs review`. When `AI_CORRELATION_FALLBACK=true` and an `LLMProvider` is configured, candidate extractors suggested by the LLM are accepted **only** if programmatic verification succeeds against both HARs.
