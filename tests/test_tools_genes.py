"""MCP tool tests for the gene tools (get_gene_clinvar_summary, get_variants_by_gene)."""

from __future__ import annotations

import pytest

from clinvar_link.mcp.facade import create_clinvar_mcp
from tests._fixture_db import build_service, call_tool


@pytest.fixture
def mcp(tmp_path):
    """A ClinVar Link MCP facade wired to a fixture-backed service."""
    service = build_service(tmp_path)
    yield create_clinvar_mcp(service_factory=lambda: service)
    service.repo.close()


async def test_gene_summary(mcp):
    out = await call_tool(mcp, "get_gene_clinvar_summary", {"gene_symbol": "BRCA1"})
    assert out["success"] is True
    # `variant_count`, NOT `total_count`: the fleet's list tools use `total_count` for a PAGE's
    # result-set size, and this payload also carries a truncated top_traits list — one key
    # meaning two things is how a model concludes it is reading page 1 of 15,947 traits.
    assert out["result"]["variant_count"] >= 1
    assert "total_count" not in out["result"]
    assert out["recommended_citation"]
    assert out["_meta"]["next_commands"]


async def test_gene_summary_not_found_returns_envelope(mcp):
    out = await call_tool(mcp, "get_gene_clinvar_summary", {"gene_symbol": "NOTAGENE"})
    assert out["success"] is False
    assert out["error_code"] == "not_found"


async def test_variants_by_gene_true_zero_is_still_a_success(mcp):
    """A VALID filter that legitimately excludes everything is an empty success, not an error.

    The distinction the silent-empty fix rests on: an UNRECOGNIZED value is invalid_input, but a
    recognized one that matches no row is a truthful zero (BRCA1 has no `not_provided` variant in
    the fixture) and must stay a success.
    """
    out = await call_tool(
        mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "classification": "not_provided"}
    )
    assert out["success"] is True
    assert out["results"] == [] and out["total_count"] == 0


async def test_variants_by_gene_out_of_range_min_stars_is_rejected(mcp):
    """min_stars=5 cannot exist (stars are 0-4) — it used to return an empty success."""
    out = await call_tool(mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "min_stars": 5})
    assert out["success"] is False
    assert out["error_code"] == "invalid_input"
    assert "min_stars" in out["message"]


async def test_variants_by_gene_sorted_by_stars_desc(mcp):
    out = await call_tool(mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "min_stars": 0})
    assert out["success"] is True
    assert out["total_count"] >= 1
    assert "has_more" in out
    assert out["results"]
    stars = [r["star_rating"] for r in out["results"]]
    assert stars == sorted(stars, reverse=True)
    assert out["_meta"]["next_commands"]


@pytest.mark.parametrize("arguments", [{"limit": 0}, {"offset": -1}])
async def test_variants_by_gene_rejects_invalid_pagination(mcp, arguments):
    out = await call_tool(
        mcp,
        "get_variants_by_gene",
        {"gene_symbol": "BRCA1", **arguments},
    )
    assert out["success"] is False
    assert out["error_code"] == "invalid_input"


async def test_gene_not_found_recovery_is_gene_specific(mcp):
    out = await call_tool(mcp, "get_gene_clinvar_summary", {"gene_symbol": "NOSUCHGENE"})
    assert out["success"] is False and out["error_code"] == "not_found"
    assert "VCV" not in out["recovery"] and "rsID" not in out["recovery"]
    assert "gene symbol" in out["recovery"].lower()


async def test_variants_by_gene_compact_exposes_iso_last_evaluated(mcp):
    """#163: gene listing rows carry ISO 8601 last_evaluated in compact (default) mode."""
    out = await call_tool(mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1"})
    assert out["success"] is True
    by_vcv = {row["vcv_accession"]: row["last_evaluated"] for row in out["results"]}
    assert by_vcv == {
        "VCV000100001": "2024-10-01",
        "VCV000100002": "2023-09-15",
        "VCV000100003": "2022-06-01",
        "VCV000100004": "2024-01-12",
        "VCV000100005": "2024-02-02",
    }


async def test_variants_by_gene_evaluated_since_filters_expert_panel_in_one_call(mcp):
    """#163 acceptance: one call returns expert-panel records evaluated on or after a date."""
    recent = await call_tool(
        mcp,
        "get_variants_by_gene",
        {"gene_symbol": "BRCA1", "min_stars": 3, "evaluated_since": "2024-01-01"},
    )
    assert recent["success"] is True
    assert recent["total_count"] == 1
    assert [(r["vcv_accession"], r["last_evaluated"]) for r in recent["results"]] == [
        ("VCV000100001", "2024-10-01")
    ]

    # Inclusive boundary: evaluated ON the given date is included.
    inclusive = await call_tool(
        mcp,
        "get_variants_by_gene",
        {"gene_symbol": "BRCA1", "min_stars": 3, "evaluated_since": "2023-09-15"},
    )
    assert inclusive["success"] is True
    assert inclusive["total_count"] == 2
    assert [r["vcv_accession"] for r in inclusive["results"]] == ["VCV000100001", "VCV000100002"]


async def test_variants_by_gene_sort_by_last_evaluated(mcp):
    desc = await call_tool(
        mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "sort": "last_evaluated_desc"}
    )
    asc = await call_tool(
        mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "sort": "last_evaluated_asc"}
    )
    assert desc["success"] is asc["success"] is True
    expected_desc = ["2024-10-01", "2024-02-02", "2024-01-12", "2023-09-15", "2022-06-01"]
    assert [r["last_evaluated"] for r in desc["results"]] == expected_desc
    assert [r["last_evaluated"] for r in asc["results"]] == list(reversed(expected_desc))


async def test_variants_by_gene_evaluated_since_true_zero_and_unknown_gene(mcp):
    future = await call_tool(
        mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "evaluated_since": "2099-01-01"}
    )
    assert future["success"] is True
    assert future["results"] == [] and future["total_count"] == 0

    unknown = await call_tool(
        mcp, "get_variants_by_gene", {"gene_symbol": "NOTAGENE", "evaluated_since": "2024-01-01"}
    )
    assert unknown["success"] is False and unknown["error_code"] == "not_found"


@pytest.mark.parametrize(
    "bad_date",
    [
        "not-a-date",
        "2024-02-30",
        "2024-13-01",
        "__gf_conformance_no_such_value__",
        "2024-01-01\u202e\x00",
    ],
)
async def test_variants_by_gene_rejects_invalid_evaluated_since(mcp, bad_date):
    out = await call_tool(
        mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "evaluated_since": bad_date}
    )
    assert out["success"] is False
    assert out["error_code"] == "invalid_input"
    assert "evaluated_since" in out["message"]
    assert [fe["field"] for fe in out["field_errors"]] == ["evaluated_since"]
    assert bad_date not in repr(out)


async def test_variants_by_gene_handles_missing_dash_single_digit_and_iso_dates(tmp_path):
    """Missing/dash dates sort last under both date orders and are excluded by evaluated_since."""
    import sqlite3

    from clinvar_link.config import Settings
    from clinvar_link.data.repository import ClinVarRepository
    from clinvar_link.ingest.builder import build_database
    from clinvar_link.services import ClinVarService
    from tests._fixture_db import FIXTURE

    cfg = Settings(DATA_DIR=tmp_path, DB_FILENAME="dates.sqlite")
    build_database(cfg, source_path=FIXTURE, last_modified="Mon, 01 Jan 2026 00:00:00 GMT")
    with sqlite3.connect(cfg.db_path) as conn:
        # Mix ClinVar '-' placeholder, SQL NULL, 1-digit day, and pre-normalized ISO date on BRCA1.
        conn.execute("UPDATE variant SET last_evaluated = '-' WHERE variation_id = 100003")
        conn.execute("UPDATE variant SET last_evaluated = NULL WHERE variation_id = 100004")
        conn.execute(
            "UPDATE variant SET last_evaluated = 'Oct 5, 2024' WHERE variation_id = 100005"
        )
        conn.execute("UPDATE variant SET last_evaluated = '2024-06-15' WHERE variation_id = 100002")

    service = ClinVarService(ClinVarRepository(cfg.db_path))
    try:
        mcp = create_clinvar_mcp(service_factory=lambda: service)

        desc = await call_tool(
            mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "sort": "last_evaluated_desc"}
        )
        assert [(r["variation_id"], r["last_evaluated"]) for r in desc["results"]] == [
            (100005, "2024-10-05"),
            (100001, "2024-10-01"),
            (100002, "2024-06-15"),
            (100003, None),
            (100004, None),
        ]

        asc = await call_tool(
            mcp, "get_variants_by_gene", {"gene_symbol": "BRCA1", "sort": "last_evaluated_asc"}
        )
        assert [(r["variation_id"], r["last_evaluated"]) for r in asc["results"]] == [
            (100002, "2024-06-15"),
            (100001, "2024-10-01"),
            (100005, "2024-10-05"),
            (100003, None),
            (100004, None),
        ]

        filtered = await call_tool(
            mcp,
            "get_variants_by_gene",
            {
                "gene_symbol": "BRCA1",
                "evaluated_since": "2024-06-15",
                "sort": "last_evaluated_desc",
            },
        )
        assert filtered["total_count"] == 3
        assert [r["variation_id"] for r in filtered["results"]] == [100005, 100001, 100002]

        dash_variant = await call_tool(mcp, "get_variant", {"identifier": "VCV000100003"})
        assert dash_variant["result"]["last_evaluated"] is None
    finally:
        service.repo.close()
