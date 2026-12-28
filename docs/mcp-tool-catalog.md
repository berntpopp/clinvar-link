# MCP tool catalog

The registered tool surface, its parameters, and the response contract every
tool shares. Leaf names are **unprefixed** per Tool-Naming Standard v1 — behind
`genefoundry-router` they surface as `clinvar_<tool>`.

## Signatures

```text
get_variant(identifier, id_type="auto", response_mode="compact", request_id?)
get_variants(identifiers, id_type="auto", response_mode="compact", request_id?)
search_variants(query, gene_symbol?, classification?, min_stars?, assembly?,
                limit=20, offset=0, response_mode="compact", request_id?)
get_gene_clinvar_summary(gene_symbol, response_mode="compact", request_id?)
get_variants_by_gene(gene_symbol, classification?, min_stars?, evaluated_since?,
                     sort="stars_desc", submitter?, limit=50, offset=0,
                     response_mode="compact", request_id?)
get_variants_by_pmid(pmid, limit=50, offset=0, response_mode="compact", request_id?)
search_somatic_classifications(gene_symbol?, tier?, oncogenicity?, tumour_type?,
                               limit=20, offset=0, response_mode="compact", request_id?)
get_server_capabilities(request_id?)
```

Every tool is annotated **`READ_ONLY_OPEN_WORLD`**.

## Identifiers and domain vocabulary

`identifier` is **auto-detected** (`id_type="auto"`) across:

- **VCV accession** — `VCV000012345`
- **VariationID** — `12345`
- **dbSNP rsID** — `rs80357906`
- **HGVS** — e.g. `NM_007294.4(BRCA1):c.5266dupC`. A clean transcript-qualified
  HGVS resolves **even without** the `(GENE)` qualifier.
- **ClinVar AlleleID**
- **GRCh38 coordinate** (`id_type="coordinate"`) — VCF-style `CHROM-POS-REF-ALT` as VEP
  prints it (`13-28018505-C-A`; `chr` prefix and `:` separators accepted), matched against
  `variant_summary`'s `PositionVCF` / `ReferenceAlleleVCF` / `AlternateAlleleVCF`. GRCh37 is not
  matched. A coordinate held by several records is `ambiguous_query` with the candidate VCVs.

`classification` is normalized to one of `pathogenic`, `likely_pathogenic`,
`vus`, `likely_benign`, `benign`, `conflicting`, `not_provided`, `other`.
`min_stars` filters on the official ClinVar review-status → **0–4 star rating**.
`assembly` selects `GRCh38` (the canonical row) or `GRCh37` (`hg38`/`hg19` are accepted and
normalized); both assemblies' coordinates are retained where present.

Every filter with a closed vocabulary declares it as an **`enum` in the input schema**
(`classification`, `assembly`, `sort`, `id_type`, `match_mode`, `count_mode`, `response_mode`),
and `classification` additionally accepts ClinVar's own published wording
("Likely pathogenic" → `likely_pathogenic`). No tool publishes an `outputSchema`
(Tool-Surface-Budget Standard v1) — `structuredContent` is unaffected.

### Somatic classifications

ClinVar keeps three separate aggregates per variant (Landrum et al., NAR 2025, PMID 39578691).
`classification` / `clinical_significance` is the **germline** one. `get_variant` adds the two
somatic ones as their own blocks, `somatic_clinical_impact` (AMP/ASCO/CAP 2017 tier, e.g.
`Tier I - Strong`) and `oncogenicity` (ClinGen/CGC/VICC 2022, e.g. `Oncogenic`), each
`{classification, review_status, last_evaluated}` or `null` when ClinVar has none; they are never
merged into the germline call. `response_mode=standard|full` adds per-SCV `assertions`
(submitter, assertion type, significance, fenced `drugs` and `tumour_types` with MedGen id) from
the monthly VCV XML. `search_somatic_classifications` lists them, Tier I first: `tier`
(`tier_i`…`tier_iv`) and `oncogenicity` filter the aggregate, `tumour_type` keeps variants with at
least one somatic submission naming it (a MedGen-name substring or an exact MedGen id such as
`C0025202`); with it, `standard` / `full` send only that tumour's assertions and count the rest in
`other_assertions`. `identifier` (as `get_variant` takes it) narrows to one variant: its somatic
detail without `get_variant`'s germline payload, and the call `get_variant` suggests first for a
variant with a somatic call. When `has_more`, `_meta.next_commands[0]` is the next page. Dates
(`last_evaluated`, germline and somatic) are ISO 8601. An index built before v0.9.0 omits the
blocks and the search tool reports `internal` (re-pull the bundle).

`get_variant`'s OMIM `submissions` send each distinct `description` once (a repeat carries
`description_same_as: <SCV>`; a repeated PMID list likewise `pmids_same_as`) and cap it at 500 characters in `compact`, 2,000 in `standard`
(`description_truncated: true`). A normalized `classification` of `other` (drug response, risk
factor, ...) carries ClinVar's own `clinical_significance` in every mode. `search_variants`
reads one-letter protein shorthand (`BRAF V600E` as `p.Val600Glu`).

## Response contract

**`response_mode` ∈ `minimal | compact | standard | full`** (default `compact`)
controls payload size; `full` returns the unprojected payload. Start `compact`
and widen only when you need more detail.

Errors are returned as a **typed envelope** carrying protocol **`isError: true`** — the flat
`{success:false, error_code, message, retryable, recovery_action, …}` body travels in
`structuredContent`, so a client can branch on either. The taxonomy is the fleet's closed enum:
`not_found`, `invalid_input`, `internal` (advertised under `error_codes` in capabilities).
Malformed input is `invalid_input`, never a false `not_found`, and the `message` names the
offending parameter and its accepted values.

A filter value the server does not understand is **rejected** (`invalid_input`), never answered
with an empty success — that is the silent-empty filter, and it is what made 559 pathogenic BRCA1
variants invisible to `classification="Likely pathogenic"`. A **recognized** filter that
legitimately matches nothing still returns an empty success.

Every response — success **and** error — carries `_meta`:

| `_meta` field | Meaning |
|---|---|
| `next_commands` | A ready-to-call `{tool, arguments}` list: the chaining contract. |
| `source` / `data_version` / `retrieved_at` | Provenance (Response-Envelope v1.2): `clinvar`, the ClinVar release the index was built from, and when that release was downloaded (RFC 3339 UTC). |
| `clinvar_release_date` | The same release as `data_version`, under this server's older name. |
| `data_freshness` | `{age_days, past_ttl}` against `REFRESH_TTL_DAYS`. |
| `request_id` | Accepted from the client for correlation, else minted server-side. |
| `elapsed_ms` / `latency_ms` | Timing hint (`latency_ms` is the older name). |
| `server_version` | Stamped on every response. |
| `citation_template` | **List responses only** (`minimal`/`compact`): the citation hoisted once — fill `{variation_id}` / `{vcv_accession}` per row. |

The payload is under **`results`** (lists) or **`result`** (`get_variant`,
`get_gene_clinvar_summary`). Single variant/gene results carry a paste-verbatim
**`recommended_citation`** beside `result` instead (see [data → licence & citation](data.md#licence--citation)).

## Search and pagination

- `search_variants` defaults to **AND-mode** (`match_mode=auto` = AND, then OR, then gene-only
  when neither matches). A gene symbol written in the query is applied as a **filter**, so loose
  text narrows *within* the gene instead of returning unrelated genes. Whatever was inferred, and
  any degradation, is declared in `_meta.search`
  (`gene_symbol_inferred` / `fallback` / `notice`) — never passed off as a confident ranking.
- `count_mode` ∈ `{exact, none}` controls whether `total_count` /
  `total_count_capped` is computed (bounded by an internal cap) or skipped for
  lowest latency.
- List responses expose `total_count`, `has_more` and `next_offset`.
  `limit` is clamped to `[1, MAX_PAGE_SIZE]` (default cap 100); `offset >= 0`.
- `get_variants` (batch) echoes each row's `identifier` + `found` flag, plus
  `requested` / `found_count` / `truncated`.
- `get_gene_clinvar_summary` reports `variant_count` (the gene's total — **not** `total_count`,
  which is reserved for a paginated result set) and counts by classification (including an
  `other_count` bucket), the star distribution, consequence categories, top traits, and
  `has_pathogenic`.
- `get_variants_by_gene(gene_symbol, submitter="OMIM")` returns one row per OMIM SCV
  (`scv`, `variation_id`, `vcv_accession`, `variant_name`, `submitted_gene_symbols`,
  `conditions`, `description`, `pmids`, `omim_allelic_variant` — the id OMIM's stub
  "see 610937.0011" SCVs cite; free text fenced as `untrusted_text`) instead of per-variant
  rows, plus `gene_resolution` (HGNC id, approved symbol, `resolved_via`,
  `matched_symbols`). `classification` / `min_stars` / `evaluated_since` / `sort` are rejected with it.
  A gene in the index with no such submissions is an empty success (`total_count: 0`); a
  symbol unknown under every matched name is `not_found`.
  `get_variant` carries the same rows (without the variant ids) as `submissions`.
- `get_variants_by_gene` exposes ISO 8601 `last_evaluated` from `compact` mode up (matching
  `get_variant`), filters on or after an ISO date with `evaluated_since` (`YYYY-MM-DD`), and
  sorts by `stars_desc` by default (`last_evaluated_desc` / `last_evaluated_asc` sort by
  evaluation date with missing dates last); `sort` is allow-listed and advertised as
  `sort_options` in capabilities.

## Worked example

`get_variant`:

```json
{ "identifier": "VCV000012345", "response_mode": "compact" }
```

Result (compact projection, abridged):

```json
{
  "success": true,
  "result": {
    "variation_id": 12345,
    "vcv_accession": "VCV000012345",
    "classification": "pathogenic",
    "star_rating": 2,
    "review_status": "criteria provided, multiple submitters, no conflicts",
    "gene_symbol": "BRCA1",
    "canonical_assembly": "GRCh38",
    "traits": ["Hereditary breast and ovarian cancer syndrome"]
  },
  "recommended_citation": "ClinVar (NCBI). VariationID 12345 (VCV000012345). ClinVar weekly release 2026-06-15. https://www.ncbi.nlm.nih.gov/clinvar/variation/12345/",
  "_meta": { "next_commands": [ { "tool": "get_gene_clinvar_summary", "arguments": { "gene_symbol": "BRCA1" } } ] }
}
```

## Discovery

`get_server_capabilities` is the live discovery surface: the tool list, response
modes, workflows, search controls, sort options, the current ClinVar release
date, error codes and limitations. It is driven by the **live tool registry**, so
it cannot drift from what is registered.

Adding a tool means keeping `mcp/tools/` (registered), `mcp/facade.py` and
`mcp/resources._TOOLS` in lockstep — see [`AGENTS.md`](../AGENTS.md).
