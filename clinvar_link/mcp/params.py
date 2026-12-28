"""Annotated parameter types for the ClinVar Link tools (TOOL-SCHEMA-DOCUMENTATION-STANDARD v1).

The `description` on an input property is what the model actually reads to choose an argument;
`outputSchema` is what it does not. Declaring them here — once, next to the vocabulary they come
from — keeps every tool's schema documented (S1), exemplified (S2/S3), enum-bounded (S4) and
numerically bounded, without a per-tool copy that can drift.

Two shapes of closed vocabulary appear below, and the difference is deliberate:

* ``Literal[...]`` — pydantic itself rejects an out-of-enum value before the tool body runs
  (``id_type``, ``response_mode``, ``sort``, ``match_mode``, ``count_mode``). The vocabulary is
  server-facing; the enum in the schema is the whole documentation.
* ``str`` + an ``enum`` in ``json_schema_extra`` (``classification``, ``assembly``) — the schema
  advertises the canonical tokens, and the RUNTIME additionally accepts ClinVar's own published
  wording ("Likely pathogenic", "hg19") and normalises it. The runtime is a superset of the
  advertised enum, never a subset: an unrecognised value is still rejected with ``invalid_input``
  (``services/clinvar_service.py``), never silently matched to nothing.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from clinvar_link.models.enums import (
    ASSEMBLY_VALUES,
    CLASSIFICATION_VALUES,
)
from clinvar_link.services.somatic import ONCOGENICITY, TIERS

# NB: the accepted tokens are NOT re-listed here — the `enum` in the schema carries them, and
# duplicating them cost ~25 tokens on every request for information the model already has
# (TOOL-SURFACE-BUDGET-STANDARD B1). What the enum CANNOT say is said here: the upstream's own
# wording is accepted, and anything else is an error rather than an empty result.
_CLASSIFICATION_DESC = (
    "Filter by normalized ClinVar classification (accepted tokens are the enum). ClinVar's own "
    "wording is accepted and normalized ('Likely pathogenic' -> likely_pathogenic). Any other "
    "value is REJECTED with invalid_input — an unrecognized classification never silently "
    "returns zero rows. Omit for all."
)

_ASSEMBLY_DESC = (
    "Filter to variants that have coordinates on this reference assembly. "
    "GRCh38 or GRCh37 ('hg38'/'hg19' are accepted and normalized). Omit for either."
)

Identifier = Annotated[
    str,
    Field(
        description=(
            "A single ClinVar variant identifier. Accepts a VCV accession (VCV000007105), a "
            "dbSNP rsID (rs80357906), an HGVS expression (NM_000059.3:c.1234A>G — the (GENE) "
            "qualifier is optional), a ClinVar AlleleID, a VariationID, or a GRCh38 VCF-style "
            "CHROM-POS-REF-ALT as VEP prints it (13-28018505-C-A; chr prefix and ':' accepted). "
            "Use id_type to force "
            "one interpretation; the default 'auto' detects the shape."
        ),
        examples=["VCV000007105", "rs80357906", "NM_007294.4:c.5266dup", "13-28018505-C-A"],
        min_length=1,
        max_length=512,
    ),
]

Identifiers = Annotated[
    list[str],
    Field(
        description=(
            "A LIST of ClinVar variant identifiers resolved in one call (the batch form of "
            "get_variant). Shapes may be mixed (VCV / rsID / HGVS / AlleleID / VariationID / "
            "GRCh38 CHROM-POS-REF-ALT). Each "
            "WELL-FORMED input yields one result row echoing its identifier and a `found` flag, "
            "so an absent record is an explicit miss, never silently dropped; a MALFORMED element "
            "fails the whole call with invalid_input naming its position. Capped at 100 per call."
        ),
        examples=[["VCV000007105", "rs80357906"]],
        min_length=1,
        max_length=100,
    ),
]

IdTypeParam = Annotated[
    Literal["auto", "vcv", "variation_id", "rsid", "hgvs", "allele_id", "coordinate"],
    Field(
        description=(
            "How to interpret `identifier`. 'auto' (default) detects the shape from the value; "
            "the explicit types force one lookup and reject a value of the wrong shape."
        ),
        examples=["auto"],
    ),
]

ResponseModeParam = Annotated[
    Literal["minimal", "compact", "standard", "full"],
    Field(
        description=(
            "Payload verbosity, cheapest first: minimal = ids + classification + stars; compact "
            "(default) adds name, review status, last_evaluated, traits; standard adds "
            "coordinates, RCVs, consequence; full adds all fields. Citations and submissions "
            "appear from compact up; minimal drops submission text. Start compact, widen if needed."
        ),
        examples=["compact"],
    ),
]

SomaticIdentifier = Annotated[
    str | None,
    Field(
        description=(
            "Narrow to one variant (VCV, VariationID, rsID or HGVS, as get_variant takes): its "
            "somatic detail without the germline payload. No somatic call is an empty page."
        ),
        examples=["VCV000013961"],
        min_length=1,
        max_length=256,
    ),
]

SomaticResponseModeParam = Annotated[
    Literal["minimal", "compact", "standard", "full"],
    Field(
        description=(
            "Payload verbosity: minimal = ids + the two somatic aggregates; compact (default) adds "
            "the variant name and germline_classification; standard/full add per-submission "
            "assertions (submitter, assertion type, tumour types, drugs)."
        ),
        examples=["compact"],
    ),
]

GeneSymbol = Annotated[
    str,
    Field(
        description=(
            "An HGNC gene symbol (case-insensitive, e.g. BRCA1) or HGNC id (HGNC:1100). An "
            "Ensembl or NCBI Gene id is rejected with the call that converts it. A gene with no "
            "ClinVar variants in the local index returns not_found, never an empty success."
        ),
        examples=["BRCA1"],
        min_length=1,
        max_length=64,
    ),
]

GeneSymbolFilter = Annotated[
    str | None,
    Field(
        description=(
            "Restrict the search to this HGNC gene symbol or HGNC id (an Ensembl or NCBI Gene id "
            "is rejected with the call that converts it). An explicit value always wins; when "
            "omitted, a symbol in the query text is applied automatically (reported as "
            "_meta.search.gene_symbol_inferred). An unknown symbol is not_found, never an empty "
            "page."
        ),
        examples=["BRCA1"],
        max_length=64,
    ),
]

Query = Annotated[
    str,
    Field(
        description=(
            "Free text matched against variant names, gene symbols and trait names — typically a "
            "gene symbol plus a change ('BRCA1 c.5266dup'). Terms are ANDed, degrading to OR (and "
            "then to gene-only) when nothing matches all of them; any degradation is declared in "
            "_meta.search, never presented as a confident ranking."
        ),
        examples=["BRCA1 c.5266dup"],
        min_length=1,
        max_length=512,
    ),
]

PubMedId = Annotated[
    str,
    Field(
        description=(
            "A PubMed id: digits, optionally prefixed 'PMID:' (29058690 or PMID:29058690). "
            "Matches the variants whose ClinVar submissions cite that paper; a PMID no "
            "submission cites is not_found."
        ),
        examples=["29058690"],
        pattern=r"^(?:[Pp][Mm][Ii][Dd]:\s*)?[1-9][0-9]{0,9}$",
    ),
]

ClassificationFilter = Annotated[
    str | None,
    Field(
        description=_CLASSIFICATION_DESC,
        examples=["likely_pathogenic"],
        json_schema_extra={"enum": [*CLASSIFICATION_VALUES, None]},
    ),
]

AssemblyFilter = Annotated[
    str | None,
    Field(
        description=_ASSEMBLY_DESC,
        examples=["GRCh38"],
        json_schema_extra={"enum": [*ASSEMBLY_VALUES, None]},
    ),
]

MinStars = Annotated[
    int | None,
    Field(
        description=(
            "Keep only variants with at least this many ClinVar review-status gold stars (0-4): "
            "2 = multiple submitters, no conflicts; 3 = expert panel; 4 = practice guideline."
        ),
        examples=[2],
        ge=0,
        le=4,
    ),
]

EvaluatedSince = Annotated[
    str | None,
    Field(
        description=(
            "Keep only variants evaluated on or after this ISO 8601 date (YYYY-MM-DD, inclusive, "
            "compared against last_evaluated). Variants without an evaluation date are excluded. "
            "Rejected with submitter."
        ),
        examples=["2024-01-01"],
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    ),
]

SubmitterFilter = Annotated[
    Literal["OMIM"] | None,
    Field(
        description=(
            "Return this submitter's submissions on the gene instead of per-variant rows: one row "
            "per SCV with its description (OMIM's per-family text, fenced untrusted_text), "
            "conditions and cited PMIDs. The gene matches through HGNC previous symbols "
            "(TRAF3IP1 finds IFT54 records and vice versa); gene_resolution says what matched. "
            "classification / min_stars / evaluated_since / sort are rejected with it."
        ),
        examples=["OMIM"],
    ),
]

SortParam = Annotated[
    Literal[
        "stars_desc",
        "stars_asc",
        "last_evaluated_desc",
        "last_evaluated_asc",
        "name",
        "variation_id",
    ],
    Field(
        description=(
            "Row order. stars_desc (default) puts highest review confidence first; stars_asc "
            "reverses it; last_evaluated_desc / last_evaluated_asc sort by evaluation date "
            "(newest / oldest first, missing dates last); name sorts by variant name; "
            "variation_id by ClinVar ID."
        ),
        examples=["stars_desc"],
    ),
]

MatchModeParam = Annotated[
    Literal["auto", "and", "or"],
    Field(
        description=(
            "Token matching for the query text. auto (default) requires ALL terms and falls back "
            "to ANY only when that matches nothing (the fallback is declared in _meta.search). "
            "and/or force one mode."
        ),
        examples=["auto"],
    ),
]

CountModeParam = Annotated[
    Literal["exact", "none"],
    Field(
        description=(
            "exact (default) returns total_count (bounded by an internal scan cap, which sets "
            "total_count_capped when hit). none skips the count query for lowest latency."
        ),
        examples=["exact"],
    ),
]

Limit = Annotated[
    int,
    Field(
        description="Maximum rows to return in this page (1-100).",
        examples=[20],
        ge=1,
        le=100,
    ),
]

Offset = Annotated[
    int,
    Field(
        description=(
            "Rows to skip before this page; use the response's next_offset to paginate. "
            "Rows beyond total_count return an empty page, never an error."
        ),
        examples=[0],
        ge=0,
    ),
]

RequestId = Annotated[
    str | None,
    Field(
        description=(
            "Opaque id echoed back in _meta.request_id to correlate a response with server "
            "logs. Omit and the server mints one."
        ),
        examples=["req-42"],
        max_length=128,
    ),
]

SomaticGeneFilter = Annotated[
    str | None,
    Field(
        description=(
            "Restrict to this HGNC gene symbol (case-insensitive) or HGNC id; an Ensembl or NCBI "
            "Gene id is rejected with the call that converts it. A symbol with no ClinVar "
            "variants is rejected with invalid_input; a known gene with no somatic call returns "
            "an empty page."
        ),
        examples=["BRAF"],
        max_length=64,
    ),
]

TierFilter = Annotated[
    str | None,
    Field(
        description=(
            "Filter by the aggregate AMP/ASCO/CAP somatic clinical-impact tier: tier_i strong, "
            "tier_ii potential, tier_iii unknown, tier_iv benign/likely benign. ClinVar's wording "
            "('Tier I - Strong', 'Tier 1') is accepted; anything else is invalid_input."
        ),
        examples=["tier_i"],
        json_schema_extra={"enum": [*TIERS, None]},
    ),
]

OncogenicityFilter = Annotated[
    str | None,
    Field(
        description=(
            "Filter by the aggregate ClinGen/CGC/VICC oncogenicity classification (a somatic "
            "scale, not germline pathogenicity). ClinVar's wording ('Likely oncogenic') is "
            "accepted; anything else is invalid_input."
        ),
        examples=["oncogenic"],
        json_schema_extra={"enum": [*ONCOGENICITY, None]},
    ),
]

TumourTypeFilter = Annotated[
    str | None,
    Field(
        description=(
            "Keep variants with at least one somatic submission naming this tumour type: a "
            "case-insensitive substring of ClinVar's MedGen name ('melanoma') or an exact MedGen "
            "id ('C0025202'); standard/full then show only that tumour's assertions "
            "(other_assertions counts the rest). tier / oncogenicity still filter the variant's "
            "aggregate, so that tumour's own submission may carry a lower tier. A value no "
            "submission names is rejected with invalid_input, never an empty page."
        ),
        examples=["melanoma"],
        min_length=2,
        max_length=128,
    ),
]
