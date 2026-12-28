# Changelog

All notable changes to clinvar-link are documented here.


## [Unreleased]

## [0.12.5] - 2026-12-28

### Added

- Expose ISO 8601 `last_evaluated` in `compact` mode (default) and add `evaluated_since` (`YYYY-MM-DD`, inclusive) plus `last_evaluated_desc`/`last_evaluated_asc` sort orders to `get_variants_by_gene` (#181, Fixes #163).

### Data

- Pin the refreshed immutable ClinVar bundle `bundle-2026-12-21` (4,719,998 variants, 42,978 genes; `clinvar.sqlite.zst` SHA-256 `3d6085df...`, expanded tree SHA-256 `b777d988...`, runtime-v1 identity digest `sha256:0065a375...`).

### Fixed

- Paging `search_variants` past the last match returns an empty page instead of degrading to unrelated OR/gene-fallback rows with a false fallback notice.
- An `offset` or VCV accession beyond SQLite's integer range is an empty page / `invalid_input` instead of `internal`.
- Effect category: a gene symbol containing "ins", "del" or "dup" (e.g. INS) no longer turns non-coding SNVs into `inframe`. Takes effect with the next data build.
- `refresh` downloads a source again when its local copy is missing instead of failing on every 304.

### Changed

- Adopt Deploy Contract Standard v1 in `docker/docker-compose.npm.yml` (literal `name: clinvar-link`, `GF_IMAGE` with `CLINVAR_LINK_IMAGE` fallback, registry subnet `10.251.1.0/28` for `clinvar_link_internal_net`).
- Adopt `genefoundry-core` v0.2.1, refresh the dependency lock, and bump codeql-action to v4.39.6.

## [0.12.4] - 2026-12-03

### Changed

- Adopt `genefoundry-core` v0.2.0: enable 128 MiB runtime `PRAGMA mmap_size`, build-time `finalize_readonly_db()` (`ANALYZE` + `PRAGMA optimize`), and `DataVersionHeaderMiddleware` (`X-GF-Data-Version`).

## [0.12.3] - 2026-12-03

### Fixed

- Route logging `StreamHandler` output to `sys.stderr` instead of `sys.stdout` to prevent corrupting stdio JSON-RPC MCP streams.

## [0.12.2] - 2026-12-03

### Data

- Pin the refreshed immutable ClinVar bundle `bundle-2026-11-30` (4,712,639 variants, 42,955 genes; `clinvar.sqlite.zst` SHA-256 `19c6c9da...`, expanded tree SHA-256 `06eb063c...`, runtime-v1 identity digest `sha256:0f9d7d74...`).

### Changed

- SQLite performance and hardening: bounded 4-connection pool, batched coordinate lookups, cached schema capability flags, re-vendored fleet conformance gates, and CI & Docker hardening.

## [0.12.1] - 2026-11-26

### Fixed

- The list tools (`get_variants_by_gene`, `search_variants`, `get_variants_by_pmid`, `search_somatic_classifications`, `get_variants`) bound fenced `untrusted_text` to the default ceilings (128 objects, 2 MiB per object, 8 MiB in total) per response (GTS-CORE-TXT-03). A page that would exceed them is cut to whole rows and says so: `truncated: true` with `truncation` (`reason`, `returned_count`, `omitted_count`), and a paged tool sets `has_more` and `next_offset` to continue right after the last returned row. A single row over a ceiling on its own is still the typed `invalid_input` error.

## [0.12.0] - 2026-11-26

### Added

- Gene identifier forms: every `gene_symbol` parameter accepts an HGNC id (`HGNC:1100`),
  converted through the HGNC table of the index and echoed as
  `resolved_from: {input, form, resolved_to}`. An Ensembl gene id or an NCBI Gene id, which the
  index cannot convert, is rejected with `invalid_input` (`field`, `allowed_values`, and the
  hgnc-link call that converts it in `_meta.next_commands`) instead of `not_found`.
- List tools report `_meta.pagination` (`total_count`, `has_more`, `next_cursor`,
  `next_offset`). Paging is by offset, so `next_cursor` is always `null` and `next_offset`
  continues; the top-level paging fields are unchanged.

### Changed

- `search_variants`: shorter description, so the tool definition fits the 1,200-token budget.

## [0.11.0] - 2026-11-26

### Changed

- **Response shape:** `get_variant` and `get_gene_clinvar_summary` return their record under
  `result` (Response-Envelope Standard v1 §1); it was spread over the top level of the envelope.
  `success`, `_meta` and `recommended_citation` stay where they were. List tools already used
  `results` and are unchanged, as is `get_server_capabilities`.

### Added

- Response-Envelope Standard v1.2 provenance in `_meta` of every successful data result (#164):
  `source` (`clinvar`), `data_version` (the ClinVar release the index was built from, the same
  value as `clinvar_release_date`, which stays) and `retrieved_at` (when that release was
  downloaded; the index build time when no download was recorded).
- `_meta.elapsed_ms`, the standard's name for `latency_ms`. `latency_ms` is deprecated and
  stays for one minor release.
- Every data tool's result is validated against the published envelope schema v1.2.0 in the
  test suite; the vendored behaviour gate checks the provenance rule.

## [0.10.6] - 2026-11-22

### Fixed

- `pull` refuses an unpacked index over `BUNDLE_MAX_EXPANDED_BYTES` (not
  `SOURCE_MAX_EXPANDED_BYTES`, which guards the build's source downloads). Its 8 GiB default
  left 8% headroom over `bundle-2026-11-16-r2` (7.88 GB); it is now 16 GiB, still fail-closed
  (#157). The size descriptions carry the 2026-11-22 measurements, and the data-bundle workflow
  warns when the packed asset passes 85% of GitHub's 2 GiB release-asset limit.
- The server container's memory limit defaults to 4g (was 2g in the deployed overlay, 1g in the
  other Compose files). cgroup v2 counts the SQLite page cache toward it, and at 2g the 7.88 GB
  r2 bundle hit the limit ~8k times in 2 h with ~1.45 M page refaults (#159).

## [0.10.5] - 2026-11-22

### Changed

- Pinned `bundle-2026-11-16-r2` (see `container-release.json`): the same ClinVar release
  2026-11-16, rebuilt with `CLINVAR_LINK_ENABLE_HGVS4VARIATION=true` (#148). `hgvs_lookup` grows
  from 17.8 M to 41.5 M rows, so an HGVS on another RefSeq transcript of a held record resolves
  (`NM_004992.4:c.473C>T` -> VCV000011811). The index also carries `idx_coord_vcf38`, so GRCh38
  coordinate lookups (0.10.4) no longer fall back to the per-chromosome scan. The index grows to
  7.9 GB expanded / 1.5 GB compressed.

## [0.10.4] - 2026-11-21

### Added

- `get_variant` / `get_variants` accept a GRCh38 VCF-style `CHROM-POS-REF-ALT` identifier as VEP
  prints it (`13-28018505-C-A`; `chr` prefix and `:` or `-` separators accepted), auto-detected or
  forced with the new `id_type="coordinate"`. It matches `variant_summary`'s GRCh38
  `PositionVCF` / `ReferenceAlleleVCF` / `AlternateAlleleVCF`; a coordinate held by several
  records is `ambiguous_query` with the candidates (#154). The schema, examples and the
  unrecognised-shape hint name the new shape. GRCh37 is not matched.
- The data build adds the partial index `idx_coord_vcf38` (GRCh38 rows only, about 69 MB on the
  current 5.1 GB index). A bundle built before it still answers coordinate lookups correctly via
  a per-chromosome scan (up to ~0.4 s on chromosome 1); the next bundle makes them instant.

### Changed

- The data bundle is built with `CLINVAR_LINK_ENABLE_HGVS4VARIATION=true` (`data-bundle.yml`): an
  HGVS on another RefSeq transcript of a held record resolves (`NM_004992.4:c.473C>T` ->
  VCV000011811) from the next bundle on (#148). The application default stays off.

## [0.10.3] - 2026-11-21

### Fixed

- A lookup key held by several ClinVar records is now `ambiguous_query` with up to 5 candidate
  VCVs (`candidates`) and one ready `get_variant` call per candidate in `_meta.next_commands`.
  Before, the server returned one of the records arbitrarily. This covers rsIDs (about 222k are
  multi-allelic; rs267607823 is both an MLH1 VUS and a pathogenic allele), Names filed under
  several VCVs (about 1.4k, mostly duplicate CNV submissions), AlleleIDs and the
  gene-qualifier-insensitive HGVS match. `get_variants` marks such a row
  `found: false, error_code: ambiguous_query, candidates`. A key held by exactly one record
  behaves as before.
- Advertised rsID examples (`rs334`, `rs104886142`, `rs28897696`) are multi-allelic, so they
  now return `ambiguous_query`. They are replaced by `rs80357906` (BRCA1 c.5266dup, one record).

## [0.10.2] - 2026-11-21

### Changed

- The opt-in `hgvs4variation` loader (`ENABLE_HGVS4VARIATION`, still **off**) indexes only the
  `NM_` nucleotide expressions: an HGVS on another RefSeq transcript of a held record resolves
  (#148). `NP_` protein expressions are no longer indexed (one protein change can belong to
  several records and the lookup takes one), nor `LRG_` / other accessions. About +1.8 GB when on.
- `data-bundle.yml` fails the build when the flag is on but `hgvs4variation` did not load.
  The shipped bundle is unchanged: the flag stays off until the owner turns it on.

## [0.10.1] - 2026-11-21

### Fixed

- `get_variant` / `get_variants`: a legacy HGVS that repeats a dup/del's bases
  (`NM_007294.4:c.5266dupC`, `c.68_69delAG`) resolves to ClinVar's current form (`c.5266dup`);
  bases that miscount the span, and `delins` / `ins` bases, are never dropped (#147).
- A combined aggregate (`Pathogenic/Likely pathogenic`, `Benign/Likely benign`, `...; risk
  factor`) still folds `classification` to its weaker tier, but every projection now also returns
  ClinVar's verbatim `clinical_significance` (MECP2 VCV000011811 no longer reads as plain likely
  pathogenic) (#149).
- A `not_found` variant lookup says HGVS is keyed on the record's own (usually MANE Select)
  transcript, so a miss on another transcript is not proof ClinVar has no record, and how to
  recode it (#148).

## [0.10.0] - 2026-11-20

### Fixed

- `get_variant` sends a repeated OMIM description or PMID list once (`description_same_as`,
  `pmids_same_as`) and caps a description at 500 characters in `compact`, 2,000 in `standard`
  (`description_truncated`): BRAF V600E fell from 159 KB to 8.5 KB in `compact` and from 184 KB
  to 33 KB in `standard`.
- `last_evaluated` is ISO 8601 for the germline and somatic aggregates, like the per-SCV dates.
- An `other` classification carries ClinVar's own `clinical_significance` (EGFR L858R: "drug
  response") in every mode.
- `get_variants` (batch) carries the somatic blocks; it dropped them, so BRAF V600E read only as
  germline "conflicting" there.
- Capabilities: `search_somatic_classifications` is a core workflow tool, the tier and
  oncogenicity vocabularies are listed, submission text is no longer described as OMIM-only.

### Added

- `search_somatic_classifications`: `tier` / `oncogenicity` accept ClinVar's wording ("Tier I - Strong",
  "Tier 1", "Likely oncogenic"); a tumour phrase miss says whether one word of it matches.
- `search_somatic_classifications`: `tumour_type` accepts a MedGen id (`C0025202`); with it,
  `standard` / `full` show only that tumour's assertions (`other_assertions` counts the rest);
  `_meta.next_commands[0]` is the next page when `has_more`.
- `search_somatic_classifications(identifier=...)`: one variant's somatic detail without
  `get_variant`'s germline payload (BRAF V600E: 16 KB instead of 33 KB); `get_variant` suggests it
  first for a variant with a somatic call.
- `search_variants` reads one-letter protein shorthand (`BRAF V600E`, `KRAS G12C`), which used to
  degrade to a whole-gene fallback.
- Agent UX evaluation of the somatic surface: `docs/benchmarks/` (protocol, tasks, results) and
  `scripts/agent_ux_*`.

## [0.9.0] - 2026-11-20

### Added

- ClinVar somatic classifications (#143). `variant_summary` columns 35-40 (somatic clinical-impact tier and oncogenicity, each with review status and date) are ingested into `somatic_classification`; the VCV XML pass keeps every current somatic SCV (tumour type via ClinVar's MedGen mapping, drugs, assertion type, significance) in `somatic_assertion`.
- `get_variant` returns `somatic_clinical_impact` and `oncogenicity` as their own blocks beside the germline `classification`, never merged into it; `standard` / `full` add per-SCV assertions. BRAF V600E (VCV000013961): germline "Conflicting", Tier I - Strong, Oncogenic.
- New tool `search_somatic_classifications(gene_symbol, tier, oncogenicity, tumour_type)`.

### Changed

- Pinned `bundle-2026-11-16`, the first bundle carrying the somatic tables (see `container-release.json`). Older bundles still load: the somatic blocks are omitted and the new tool reports `internal`.

## [0.8.4] - 2026-11-19

### Fixed

- One SQLite connection per worker thread: the shared connection leaked rows between
  concurrent lookups (InterfaceError / IndexError / another variant's data) (#141).
- Gene-unqualified HGVS lookup is index-served (range on `idx_hgvs_norm`); a miss no longer
  scans `hgvs_lookup` (#141).
- `gene_symbol` search filter uses `gene_index` instead of a full `UPPER(gene_symbol)` scan;
  every search/count call has a 20 s deadline that returns `invalid_input` on `query` (#141).

## [0.8.3] - 2026-11-19

- Raise default API memory limit to 2g (SQLite page cache for the 5.3 GB bundle).

## [0.8.2] - 2026-11-19

- Tool descriptions lead with what each tool returns (D1, Tool-Schema Documentation v1.1).

## [0.8.1] - 2026-11-18

### Security

- An unknown JSON-RPC method name is no longer echoed in the METHOD_NOT_FOUND error `data`
  (MCP SDK 2 reflects it verbatim in both protocol eras); the not-found guard re-raises a
  fixed `-32601` without data, and the log scrub covers the SDK 2 runner/dispatcher lines
  (`mcp.server.runner`) that echo a caller-supplied method.

## [0.8.0] - 2026-11-18

### Changed

- Upgrade FastMCP 3.4 → 4.2.2 and MCP SDK 1.x → 2.x; supports the 2026-07-28 sessionless protocol era alongside the legacy handshake.
- Not-found reflection guard (Layer 3) ported to the SDK 2 request-handler registry (`get_request_handler` / `add_request_handler`); unknown resource/prompt errors keep their fixed, input-free messages and now raise `MCPError` with code -32602 (SDK 2 would otherwise serialize a plain exception as code 0).
- Tool annotations and protocol models use the SDK 2 snake_case fields.

### Added

- Test driving `server/discover` → `tools/list` → `tools/call` over the modern protocol era through the real HTTP mount and Host/Origin guard.

## [0.7.1] - 2026-11-13

### Changed

- CI: re-pin the reusable container CI/release workflows to genefoundry-router v0.10.17 (`2cd86e3`), picking up the release recovery-path (v0.10.14), validate-config evidence-predicate (v0.10.16), and recovery attestation / GHCR tag-race / partial-rerun fixes (v0.10.17).

## [0.7.0] - 2026-11-12

### Added

- OMIM submissions (#122, and the submission-description half of #119). The bundle build streams the monthly ClinVar VCV XML dump (6.1 GB gz) straight from NCBI. The stream never touches disk, NCBI's MD5 is verified, and a dropped connection resumes with `Range` + `If-Range`. The build keeps OMIM's SCVs: description, conditions, PMIDs and OMIM allelic-variant id. The parsed count is checked against `submission_summary.txt.gz`, and the build fails above 5% drift.
- `get_variants_by_gene(gene_symbol, submitter="OMIM")` lists OMIM's per-family submissions, one row per SCV. Free text is fenced as `untrusted_text`, and `gene_resolution` reports the match. Renamed genes resolve through HGNC previous and alias symbols (TRAF3IP1 ↔ IFT54).
- `get_variant` gains a `submissions` section.
- `bundle-metadata.json` `sources` pins the VCV XML (URL, Last-Modified, MD5), `submission_summary` and HGNC (SHA-256).
- The Data bundle workflow takes `revision=N` and publishes `bundle-<date>-rN` when the bundle format changes but the upstream doesn't.

### Changed

- Pinned `bundle-2026-11-09-r2`, the first bundle carrying the submission tables (see `container-release.json`).
- New runtime dependency: `lxml`.

## [0.6.0] - 2026-11-12

### Added

- Submission citations (#119): `var_citations.txt` is ingested into a new `variant_citation` table at build time. `get_variant` returns `citations` (PubMed / PMC / Bookshelf ids, first 50) and `citation_count` in every mode except minimal.
- New tool `get_variants_by_pmid(pmid)` — PMID → the ClinVar variants a paper's submissions report, paginated (an optional `PMID:` prefix is accepted).

### Changed

- Pinned the citation-bearing ClinVar data bundle (see `container-release.json`).

### Fixed

- The advertised HGVS example `NM_007294.4:c.5266dupC` no longer resolved against current ClinVar; the example is now `NM_007294.4:c.5266dup`.

## [0.5.16] - 2026-11-11

### Security

- Dependency sweep: Authlib 1.9.5 (critical/high/medium advisories incl. 1.9.1 fix), dnspython 2.9.2 (2.9.0 fix), joserfc 1.8.0 (1.7.6 fix), fastmcp/fastmcp-slim 3.4.11 (3.4.10 fix), opentelemetry-api 1.45.2, filelock 4.2.10, virtualenv 21.15.6 (21.14.9 fix).

### Changed

- Router reusable workflows re-pinned to v0.10.10 (fresh control ledger); beartype 0.23 data modules allowlisted in the image; full `uv lock --upgrade`; fastmcp floor raised to >=3.4.10; GitHub Actions pins refreshed (setup-python v7.1.0, setup-uv v10.3.2, codeql-action v4.39.1).

## [0.5.15] - 2026-10-20

### Security

- certifi 2026.10.19: drops emSign root CAs whose intermediate CA keys were compromised (critical).

### Changed

- Unify on Python 3.14 (requires-python, tooling, CI single-version matrix, router reusable workflows v0.10.5); cancel superseded PR runs; Dependabot no longer proposes Python minor jumps.

## [0.5.14] - 2026-10-20

### Changed

- Pin production and NPM deployments to the published ClinVar `bundle-2026-10-19` data identity (ClinVar `variant_summary` of 2026-10-19: 4,690,277 variants, 42,879 genes; runtime-v1 digest `sha256:f8f40ca837bf047628b99800e93ffecd681280e23b9617b9aff56895f7032635`).

## [0.5.13] - 2026-10-20

### Security

- Upgrade `mcp` to 1.30.0 to resolve the open Dependabot alert.

### Changed

- Consolidate Dependabot updates: bump the Python dependency group (ruff 0.17.1, mypy, pydantic, fastapi, typer and related packages), GitHub Actions (setup-uv v10.3.0, upload-artifact v7.0.2, CodeQL v4.38.3), and pin the reusable router container workflows to genefoundry-router v0.10.4.

## [0.5.12] - 2026-10-03

### Changed

- Pin production and NPM deployments to the published ClinVar `bundle-2026-09-29` data identity.
- Verify each published release asset's provenance instead of requiring an attestation on the Git tag.

## [0.5.11] - 2026-10-03

- Update PyJWT to 2.15.0 and virtualenv to 21.7.13; preserve the open grouped Python dependency targets.
- Refresh the pinned Python 3.14 base image, GitHub Actions, and router v0.9.3 reusable container workflows.
- Keep the production NPM overlay’s no-new-privileges setting unique across merged Compose files.
## [0.5.10] - 2026-09-18

### Changed

- Consolidate Dependabot updates and security fixes across runtime and dev dependencies.
- Pin reusable router container CI and release workflows to genefoundry-router v0.9.1 (`adfc1cffed6530d6453c9dbb40be5f4c5884b8a2`).
- Update setup-uv to v10.1.0 and CodeQL action to v4.38.0.
- Ensure package manager upgrades in Dockerfile base runtime stage.

## [0.5.9] - 2026-09-02

### Changed

- Declare `data.schema_compatibility: ["1"]` in `container-release.json` — the bare
  `data_schema_version` `python -m clinvar_link.data_probe` reports — now that
  genefoundry-router v0.8.6 accepts the field.
- Pin the reusable router container CI and release workflows to genefoundry-router v0.8.6
  (`3d3cc20477828ddbd8a0c980b5b4f709e2612c02`).

## [0.5.8] - 2026-09-02

### Added

- **Adopt the GeneFoundry `runtime-v1` data identity contract.** `clinvar-data-init` now seals a
  canonical `data-identity-manifest.json` (path, size and SHA-256 of every authoritative file)
  beside the index it materializes, and the server rehashes it once when it opens the store.
  `/health` publishes `data_available` and
  `release_identity.data_identity.{expected,actual}` — each `{release_tag, digest}` — and returns
  503 rather than reporting healthy when the materialized data is not the configured release.
- `python -m clinvar_link.data_probe`: a deterministic, read-only semantic probe the fleet
  controller execs in the app container. It prints one JSON object with exactly
  `{data_schema_version, record_count, query_result_sha256}`, opens the index
  `mode=ro&immutable=1`, needs no network, and runs as the image's non-root user.
- `docker/ci-prepare-smoke.sh`: pins the container smoke stack to the exact reviewed data release
  named in `container-release.json` instead of the base compose's development `BUNDLE_URL=latest`.

### Changed

- Deploy: the data volume's logical Compose key is `clinvar-data` again — the name the fleet
  controller's reviewed adapter table uses — and its physical name is selectable through
  `${CLINVAR_DATA_VOLUME:-clinvar-link-npm_clinvar-data}`, defaulting to the volume that already
  exists on the server. The previous `clinvar-reference` key would have created a new, empty
  volume on the next deploy.
- `container-release.json` declares `data_identity_contract: runtime-v1`; `.data.digest` is now the
  runtime identity digest that `/health` proves, and the compressed bundle digest moved to
  `smoke_environment`. `startup_timeout_seconds` raised to 900 to cover materializing and hashing
  the ~4.8 GB index.
- Pin the reusable router container CI and release workflows to genefoundry-router v0.8.5
  (`31ea81cee5475fc3655c047c63a89739948f99a9`).

## [0.5.7] - 2026-09-02

### Fixed

- Deploy: declare the image's numeric uid:gid in docker/docker-compose.npm.yml so the fleet
  controller can deploy the service; a guard test keeps `user` out of the release Compose files.

## [0.5.6] - 2026-08-31

### Fixed

- Preserve NCBI's actual validator state in immutable bundle provenance: an absent ETag is recorded
  explicitly as `null` while Last-Modified, source digest, URL, and retrieval time remain required.
- Pin reusable container CI and release workflows to the released v0.8.3 trusted-builder revision,
  and keep README badge identity stable in isolated Git worktrees.
- Upgrade the final image's OpenSSL packages from the current Debian security index and use the
  centrally approved application restart policy required by the v0.8.3 container gate.
- Pin production and Nginx Proxy Manager deployments to the verified immutable
  ClinVar `bundle-2026-08-31` release and its compressed/expanded SHA-256 identities.

## [0.5.5] - 2026-08-31

### Fixed

- **Fail closed on ClinVar bundle release identity.** Bundle tags now use one public strict
  ISO/RFC source-date parser; missing or malformed dates cannot publish `bundle-unknown`. Release
  metadata streams artifact hashes and records raw/normalized date, source URL, ETag, digest, and
  source retrieval time. Existing immutable releases are verified no-ops only when identities
  match; published or draft mismatches fail without release deletion.
- **Refresh release-build security inputs.** The Python 3.14 base image uses the reviewed fixed
  digest; CodeQL, setup-uv, router container workflows, and the resolved dependency union are
  updated together.

## [0.5.4] - 2026-08-10

Consolidated Dependabot maintenance release. No API, MCP or data-contract
behaviour change.

### Security

- Updated locked `cryptography` to 50.0.0, closing CVE-2026-69247 without
  weakening the image vulnerability gate.

### Changed

- Updated Uvicorn to 0.52.1, Typer to 0.27.1, FastMCP to 3.4.6 and Ruff to
  the current 0.16.x release.
- Updated both CodeQL phases together to v4.37.6, provenance attestation to
  v4.2.2, and both reusable container workflows to reviewed router v0.7.4.

## [0.5.3] - 2026-07-30

Follow-up to 0.5.2. That release moved the container to Python 3.14; this one
makes CI actually test it. No runtime behaviour change.

### Changed

- **The CI `quality` job now runs as a matrix over Python `3.12` and `3.14`.**
  0.5.2 moved `docker/Dockerfile` to `python:3.14-slim`, but the unit and
  integration suites still only ever ran on 3.12 — the image was exercised on
  3.14 by `container-ci`/`conformance` while the test suite was not, so a
  3.14-only stdlib or typing regression could have reached the published image
  uncaught. Both ends of the matrix earn their place: `3.12` is the declared
  `requires-python` floor and stays tested so the floor is not a false claim,
  and `3.14` is what ships. The coverage gate still runs once, on the 3.14 leg,
  so the matrix does not double CI time.

- `requires-python`, ruff `target-version` and mypy `python_version` are
  unchanged at `3.12`. Only the *tested* range widened; the supported floor did
  not move.

## [0.5.2] - 2026-07-30

Interpreter migration. 0.5.1 deliberately held the container on the Python 3.12 line and
recorded why; this release completes the move to 3.14 and closes Dependabot #33, which was red
because it changed the base image alone.

### Changed

- **Moved the container base to `python:3.14-slim`**
  (`sha256:cea0e604…`, the digest the rest of the fleet is already on) in **both** build stages,
  and repointed every interpreter-versioned path inside the image with it: the `ensurepip` /
  `pip` purge, the `pip3.12` → `pip3.14` console scripts, and the `__pycache__` sweep root.
- **Repointed `container-release.json`'s `data.image_allowlist` to
  `opt/venv/lib/python3.14/site-packages/…`.** This is what made the bare base bump red, and it
  is the whole reason this is a migration rather than a bump. The router's `_container-ci.yml`
  feeds that allowlist to the OCI content inspector; moving the interpreter relocates the five
  package-data files, the 3.12 allowlist then matches nothing, and every relocated file is
  reported as a denied path. Verified both ways against the actually-built image: the 3.14
  allowlist resolves all five entries and the inspector returns `pass`, while replaying the old
  3.12 allowlist against the same image reproduces #33's `policy_violation` exactly.

### Notes

- **The package support floor stays at 3.12 on purpose.** `requires-python = ">=3.12"`, the
  `3.12`/`3.13`/`3.14` classifiers, ruff `target-version = "py312"`, mypy
  `python_version = "3.12"` and CI's `python-version` are a *support policy*, not a description
  of the shipped image, and they are unchanged. ruff's and mypy's version knobs must name the
  **oldest** supported interpreter — set to `py314` while `requires-python` still admits 3.12
  they would emit and accept 3.14-only constructs and quietly break the 3.12 support the
  classifiers advertise. The whole rest of the fleet that has already moved (the router,
  gnomad, mgi, pubtator, vep and six more) ships 3.14 on the same >=3.12 floor, and the
  vendored fleet README linter pins the `Python 3.12+` badge for every repo.
- **The shipped interpreter is still gated.** `conformance.yml` builds this Dockerfile and runs
  the transport and behaviour probes against the running 3.14 container, and `container-ci.yml`
  builds and inspects the real image; the unit gate deliberately runs on the 3.12 floor. The
  full unit suite was additionally run against 3.14 locally for this change.

## [0.5.1] - 2026-07-30

Maintenance release. **This repo had no `.github/dependabot.yml` and never had one**, so its
"0 open Dependabot PRs" reflected the absence of a watcher rather than healthy dependencies.
This release establishes the watcher and sweeps the drift that hid behind it.

### Added

- **Dependabot coverage, for the first time.** Fleet-standard four-ecosystem config (`uv` at
  `/`, `github-actions` at `/`, `docker` and `docker-compose` at `/docker`), weekly on Mondays
  in Europe/Berlin, staggered 04:00/04:15/04:30/04:45 so the fleet does not open every PR in
  the same minute.

### Changed

- **Swept the accumulated dependency drift** (first `uv lock --upgrade` this repo has had):
  ruff 0.15.17 → 0.16.0, FastAPI 0.137.1 → 0.141.1, uvicorn 0.49.0 → 0.52.0, mypy 2.1.0 →
  2.3.0, mcp 1.28.1 → 1.29.0, fastmcp 3.4.4 → 3.4.5, typer 0.26.7 → 0.27.0, prometheus-client
  0.25.0 → 0.26.0, certifi 2026.5.20 → 2026.7.22, plus 27 more. pyproject floors are unchanged:
  this repo's convention is minimum-supported floor with a major-boundary cap, and every
  upgrade stays inside its existing cap.
- **Pinned the ruff rule set with `select` instead of `extend-select`.** ruff 0.16 grows the
  implicit default from 59 to 413 rules; `extend-select` would have silently inherited ~350
  rules this repo never opted into. The rule list is unchanged and already a superset of the
  pre-0.16 default, so lint policy is identical.
- **Refreshed the `python:3.12-slim` base digest** to `sha256:57cd7c3a…`. It had never been
  bumped, so every rebuild shipped a frozen Debian layer. Deliberately stays on the 3.12 line —
  `requires-python`, the CI matrix, ruff/mypy targets and five hard-coded
  `python3.12/site-packages` paths in `container-release.json` all pin 3.12, so a move to 3.14
  is a migration and not a bump.
- **Bumped pinned Actions**: checkout v7.0.0/v6.0.3 → v7.0.1, setup-python v6.3.0 → v7.0.0,
  setup-uv v8.2.0 → v9.0.0, attest-build-provenance v3 → v4.1.1.

### Fixed

- **Three SHA pins whose version comment lied.** `actions/upload-artifact@043fb46d` was
  labelled `v6` but is v7.0.1; `actions/download-artifact@3e5f45b2` was labelled `v7` but is
  v8.0.1. Worse, `github/codeql-action` was pinned to `ed410739`, which is not a commit at all
  but the *tag object* for the moving `v4` tag — Dependabot cannot track a tag object, so
  CodeQL would have stayed frozen even after this sweep. Repinned to the commit
  `f205ea1c…` (v4.37.4).
- **A guard test that hard-coded an action SHA prefix** (`attest-build-provenance@43d14`). The
  invariant it defends is "release assets carry a provenance attestation from a SHA-pinned
  action", but it was written as "pinned to exactly this SHA", which would have turned the very
  first Dependabot PR for that action red. Now asserts a 40-hex SHA plus a version comment,
  verified by breaking it three ways.

## [0.5.0] - 2026-07-14

Contract hardening (issue #26). **Breaking**: two wire fields change (`error_code` values, and
the gene summary's `total_count` → `variant_count`), and an unrecognized filter value now
ERRORS instead of returning an empty success. Behaviour Conformance v1 (hardened gate): **CONFORMANT**
(82 pass, 0 fail, 0 UNGATED).

### Changed

- Re-vendored the behaviour conformance gate from genefoundry-router `56db958`
  (`docs/conformance/behaviour.py` blob `c69801687`) and live-validated this
  backend against the current behaviour gate.

### Fixed (code review of PR #27, Codex gpt-5.6-sol)

- **The batch tool `get_variants` had reintroduced the silent-empty, one tool over.** It caught
  every `ToolInputError` in the resolve loop and turned it into `found: false`, so a MALFORMED
  identifier (e.g. a 20-digit rsID that overflows int64) came back as `success: true,
  found_count: 0` — indistinguishable from a valid-but-absent record. A malformed element now
  fails the batch with `invalid_input` naming its position (`field: "identifiers.1"`); a
  well-formed-but-ABSENT identifier is still a truthful miss.
- **Actionable validation only fired at some call sites.** Every `raise ToolInputError(...)` in
  the package now supplies `field` + `public_reason`, so a real call
  (`get_variant(identifier="rs334", id_type="vcv")`, a blank identifier, an auto-detect failure,
  a forbidden-codepoint input) names the parameter instead of the bare "The request was rejected
  as invalid." A source-level partition test walks the AST of every module and fails if any raise
  site omits them — a hand-kept list of examples would be the same bug one level up.
- **Two error sites discarded `structuredContent`.** The output-validation wrapper and the
  unknown-tool backstop built a `CallToolResult` with `isError: true` but no `structuredContent`,
  losing the machine-readable envelope exactly where the contract requires it. Both now populate
  it (shared `_error_result`); the test that had ratified the null was corrected.
- **Gene inference now scans the whole query and handles lowercase symbols.** It stopped at the
  first 8 tokens (a gene at the end of a sentence was missed) and ignored lowercase letter-only
  symbols (`egfr`, `ttn`). Both are promoted now, with a conservative stopword guard so a common
  English word that is also a gene symbol (`set`, `rest`) does not hijack lowercase prose.

### Changed (same review)

- `get_server_capabilities` advertises the FULL six-value closed `error_code` enum, not the
  subset this server emits today, so a client learns the whole taxonomy; the contract test now
  asserts EXACT equality (a subset assertion had let it drift).
- The S4 contract test derives closed vocabularies from the registry (any param that declares an
  `enum` on one tool must declare it on every tool it appears on) instead of a hardcoded list.
- `search_variants` trimmed to 1,148 tokens (was 1,192) for real headroom under the 1,200 B1 cap.

### Fixed

- **The silently-empty filter — 559 pathogenic BRCA1 variants hidden behind a capitalization
  difference.** `get_variants_by_gene(gene_symbol="BRCA1", classification="likely_pathogenic")`
  returns 559 variants; ClinVar's OWN published wording, `"Likely pathogenic"`, returned
  `total_count: 0, success: true` and no error — as did `"BANANA"`. The vocabulary was
  undeclared, case-sensitive and underscore-joined, and the schema typed it as a bare string, so
  a model asking for pathogenic BRCA1 variants in ClinVar's canonical spelling was told,
  confidently, that there are none. Now: the vocabulary is DECLARED as an `enum`, ClinVar's own
  wording is accepted and normalized (`Likely pathogenic` / `Uncertain significance` /
  `Pathogenic/Likely pathogenic`, case-insensitively), and anything else is rejected with
  `invalid_input` naming the parameter and listing the accepted values. Same treatment for
  `assembly` (`hg19`/`hg38` normalize; unknown values error) and for every other closed
  vocabulary. Response-Envelope v1.1: *"silent omission is not compliant."*
- **`search_variants` answered a BRCA1 question with OCRL variants.** Its own documented usage —
  `query="BRCA1 pathogenic frameshift exon 11"` — matched nothing under AND, silently fell back
  to OR, and returned confidently-ranked variants of four unrelated genes (OCRL, CANT1, F8,
  BRCA2) with zero BRCA1 hits. A gene symbol written in the query is now promoted to the gene
  filter, so loose text can only narrow WITHIN the gene; and every degradation (OR fallback, or
  the text being dropped entirely) is declared in `_meta.search`
  (`gene_symbol_inferred` / `gene_symbol_applied` / `fallback` / `notice`) instead of being
  passed off as a ranked answer. An unknown `gene_symbol` filter is `not_found`, not an empty page.
- **Error envelopes carried protocol `isError: false`**, so a client branching on `isError` saw
  every failure — `not_found`, `invalid_input`, `internal` — as a SUCCESSFUL call and could hand
  the error envelope to the model as data. Every error now returns
  `ToolResult(structured_content=envelope, is_error=True)`: the flat envelope is unchanged and
  `structuredContent` is preserved (raising would have discarded it).
- **Validation errors misdirected the caller.** `limit=-5` answered *"The request was rejected as
  invalid"* plus recovery prose pointing at `gene_symbol` — the one argument that was already
  correct. Messages are now built from the tool's OWN advertised schema and name the offending
  parameter and its accepted values (`limit must be between 1 and 100`, `sort must be one of:
  …`), with a matching `field_errors` entry. The caller's rejected VALUE is still never echoed.
- **`response_mode="verbose"` was silently accepted** and served as if valid; `min_stars=5` (stars
  are 0-4) and `limit=100000` were silently clamped to bounds the schema never declared. All are
  now declared and enforced.
- A numeric identifier beyond int64 (`rs99999999999999999999`) overflowed SQLite and escaped as
  `internal_error`; it is now `invalid_input` naming `identifier`.
- The `response_mode` ladder was **non-monotonic**: `standard` returned a LARGER payload than
  `full` (444kB vs 405kB for the same rows) because only `full` dropped always-null trait ids and
  literal `"na"` alleles. `standard` now drops them too.

### Changed

- **BREAKING — `error_code` is the fleet's closed enum** (`invalid_input`, `not_found`,
  `ambiguous_query`, `upstream_unavailable`, `rate_limited`, `internal`). `internal_error` →
  `internal`; `response_too_large` and `output_validation_failed` are mapped onto the canon
  (`invalid_input` — the caller can lower `limit` / use a leaner `response_mode` — and `internal`
  respectively), each keeping its specific, actionable message. `error_codes` in
  `get_server_capabilities` and `clinvar://capabilities` is updated to match.
- **BREAKING — `get_gene_clinvar_summary` reports `variant_count`, not `total_count`.** Every
  list tool in the fleet uses `total_count` for the size of a PAGINATED result set, and this
  payload also carries a truncated `top_traits` list — one key meaning two things is how a client
  concludes it is reading page 1 of 15,947. The stored index still writes the old key and is read
  through an alias, so no data rebuild is needed.
- **BREAKING — an unrecognized filter value is now an error.** Callers that relied on
  `classification="Likely pathogenic"` returning an empty success will now receive
  `invalid_input`... which is the point: it returned the wrong answer before.
- Tool schemas are fully documented (TOOL-SCHEMA-DOCUMENTATION-STANDARD v1): 31/31 input
  properties carry a `description`, every required and array property carries `examples`, every
  closed vocabulary declares an `enum` (13 across the surface), and every bounded numeric declares
  `minimum`/`maximum`. Survey: **doc% 0 → 100, enums 0 → 13, examples 0 → 31**.
- No tool publishes an `outputSchema` (`output_schema=None`) and the server is constructed with
  `dereference_schemas=False` (TOOL-SURFACE-BUDGET-STANDARD v1). `structuredContent` is
  unaffected. Surface: **3,228t (46% outputSchema) → 3,863t (0% outputSchema)** — the growth is
  entirely parameter documentation, which is what the model actually reads.
- `get_variant` / `get_gene_clinvar_summary` keep their (capped) trait list in
  `response_mode="minimal"`: for a single-record tool the traits ARE the payload, and a mode that
  returns an identifier and nothing else is a silent-empty by another name. The list tools' rows
  stay lean.

### Added

- Behaviour Conformance v1 vendored into `tests/conformance/` (`behaviour.py`,
  `test_behaviour_v1.py`, byte-identical to the router's) and run against the container in the
  `mcp-conformance` workflow. It derives every probe from this server's own advertised schema, so
  a tool is gated the day it ships — and a tool it cannot probe is reported UNGATED, which fails.
- `_meta.search` on `search_variants`: what the search inferred and how it degraded.
- `filter_vocabularies` in `get_server_capabilities`: the exact accepted values for
  `classification`, `assembly` and `id_type`.

## [0.4.5] - 2026-07-14

### Changed

- **The NPM deployment pulls the released image instead of building from source.**
  `docker/docker-compose.npm.yml` carried `build:`, so a deploy rebuilt the image on the
  server even though CI had already published an attested, digest-addressable image to
  GHCR — the published image was never consumed. The overlay now requires
  `CLINVAR_LINK_IMAGE` pinned to a digest and fails closed when it is unset. Nothing
  else changed: `container_name`, the Compose project name, the `clinvar-data` named
  volume, the healthcheck (including its long 300s `start_period` for the first-boot
  bundle download) and the single-service bootstrap topology are all preserved.
  Research use only.

## [0.4.4] - 2026-07-13

### Fixed

- Release evidence now states the data contract this repository actually
  declares. The reusable release workflow hardcoded `data-independent` and a
  fixed `data_requirements: {"mode":"none"}`, so every published manifest
  claimed clinvar-link binds to no data at all, while `container-release.json`
  declares `data-bound` with an immutable pinned ClinVar bundle
  (`bundle-2026-07-07`) and its digest. Because `_require_data_binding` returns
  early for a data-independent contract, the binding assertion in the evidence
  chain was silently skipped as well.
- Re-pin both container workflows to the corrected container standard
  (`86b11f7e`), which sources the contract and the exact data identity from
  `container-release.json` and seals them into the capture artifact. This is an
  evidence-only re-release: the v0.4.3 image and attestations were sound.

## [0.4.3] - 2026-07-13

### Added

- Split data materialization out of the server: a one-shot `clinvar-data-init`
  sidecar downloads and verifies the pinned ClinVar bundle into the
  `clinvar-reference` named volume and exits; `clinvar-link` waits for
  `service_completed_successfully` and then mounts the same volume **read-only**.
- Declare the sidecar in `container-release.json` under `service.auxiliary` with
  its `init` role, `approved-networks` egress (the bundle is fetched from GitHub
  Releases), and its exact `writable_targets` (`/data`, `/tmp`), so the central
  fleet compose gate authorizes it **by role, never by name**.

### Fixed

- Hash the expanded bundle as a stream. `_expanded_tree_sha256` read the whole
  installed index into memory (`Path.read_bytes()`), so verifying the ~4.8 GB
  ClinVar SQLite made the data-init container exceed its memory limit and get
  OOM-killed (exit 137) before it could install the bundle. It is now hashed in
  bounded chunks, matching `mavedb-link`'s streaming implementation. The digest is
  unchanged.

### Changed

- Adopt the GeneFoundry container-release caller workflow and code-only
  production image release configuration bound to the published ClinVar
  `bundle-2026-07-07` external data artifact.
- Production now runs `clinvar-link-data pull` in the init sidecar rather than
  `bootstrap`, so advancing the pinned bundle installs exactly that release
  instead of reusing whatever index the volume already holds.
- Move every container mount onto the two writable targets the fleet compose
  policy approves: the reference volume is mounted at `/data` (was
  `/app/reference`) and scratch is a size-capped tmpfs at `/tmp` (was
  `/tmp/clinvar-link`, which the image's `TMPDIR` now also points at).
- Harden both services to the Container & Deployment Hardening Standard:
  digest-pinned untagged image, `read_only` rootfs, `cap_drop: [ALL]`,
  `no-new-privileges`, `deploy.resources.limits` (cpus/memory/pids) instead of
  the service-level `pids_limit`, bounded `json-file` logging, no published
  ports, no `container_name`, and the standard `GF_HEALTHCHECK_HOST` healthcheck.
- Inline the compose service definitions: top-level `x-*` anchors are emitted
  verbatim by `docker compose config` and are rejected as unapproved fields.
