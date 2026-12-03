"""Tests for the read-only :class:`ClinVarRepository`.

A single fixture database is built once per module from the sample
``variant_summary.txt`` (20 variants across BRCA1/TTN/MLH1/AP5Z1), then queried
through every public repository method.

Concrete identifiers used below come from the fixture:

* BRCA1 ``c.5266dupC`` -> VariationID ``100001``, rsid ``80357906``,
  VCV accession ``VCV000100001`` (and both GRCh38 + GRCh37 coordinates).
"""

from pathlib import Path

import pytest

from clinvar_link.config import Settings
from clinvar_link.data.repository import ClinVarRepository
from clinvar_link.exceptions import ClinVarDataError
from clinvar_link.ingest.builder import build_database

FIXTURE = Path(__file__).parent / "fixtures" / "variant_summary_sample.txt"
FIXTURE_HGVS = Path(__file__).parent / "fixtures" / "hgvs4variation_sample.txt"


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    d = tmp_path_factory.mktemp("repo")
    cfg = Settings(DATA_DIR=d, DB_FILENAME="t.sqlite")
    build_database(cfg, source_path=FIXTURE, last_modified="Mon, 01 Jan 2026 00:00:00 GMT")
    r = ClinVarRepository(cfg.db_path)
    yield r
    r.close()


@pytest.fixture(scope="module")
def repo_with_hgvs(tmp_path_factory):
    """A repository whose index also ingested the hgvs4variation source."""
    d = tmp_path_factory.mktemp("repo_hgvs")
    cfg = Settings(DATA_DIR=d, DB_FILENAME="t.sqlite")
    build_database(
        cfg,
        source_path=FIXTURE,
        hgvs_source_path=FIXTURE_HGVS,
        last_modified="Mon, 01 Jan 2026 00:00:00 GMT",
    )
    r = ClinVarRepository(cfg.db_path)
    yield r
    r.close()


def test_missing_database_raises():
    with pytest.raises(ClinVarDataError):
        ClinVarRepository("/nonexistent.sqlite")


def test_get_by_variation_id(repo):
    v = repo.get_by_variation_id(100001)
    assert v is not None
    assert v["variation_id"] == 100001
    assert v["gene_symbol"] == "BRCA1"
    assert v["classification"] == "pathogenic"
    # JSON columns decode to Python lists.
    assert isinstance(v["traits"], list)
    assert isinstance(v["molecular_consequence"], list)
    assert isinstance(v["rcv_accessions"], list)
    assert v["rcv_accessions"] == ["RCV000100001"]


def test_get_by_variation_id_missing(repo):
    assert repo.get_by_variation_id(999999) is None


def test_get_by_rsid_and_coords(repo):
    v = repo.get_by_rsid(80357906)
    assert v is not None
    assert v["vcv_accession"].startswith("VCV")
    assert v["star_rating"] in range(5)
    assert len(v["coordinates"]) == 2  # both assemblies
    # GRCh38 is ordered first.
    assert v["coordinates"][0]["assembly"] == "GRCh38"
    assert v["coordinates"][1]["assembly"] == "GRCh37"


def test_get_by_rsid_missing(repo):
    assert repo.get_by_rsid(1) is None


def test_get_by_vcv_roundtrip(repo):
    # pick any variant, then re-fetch by its VCV accession
    any_v = repo.search("BRCA1", limit=1)[0]
    again = repo.get_by_vcv(any_v["vcv_accession"])
    assert again["variation_id"] == any_v["variation_id"]


def test_get_by_vcv_accepts_bare_number(repo):
    by_num = repo.get_by_vcv("100001")
    assert by_num is not None
    assert by_num["variation_id"] == 100001
    # Padded accession form resolves to the same record.
    assert repo.get_by_vcv("VCV000100001")["variation_id"] == 100001


def test_get_by_vcv_parse_failure_returns_none(repo):
    assert repo.get_by_vcv("not-an-id") is None


def test_get_by_allele_id(repo):
    # AlleleID 200001 maps to VariationID 100001 in the fixture.
    v = repo.get_by_allele_id(200001)
    assert v is not None
    assert v["variation_id"] == 100001


def test_get_by_hgvs(repo):
    name = repo.get_by_variation_id(100001)["name"]
    v = repo.get_by_hgvs(name)
    assert v is not None and v["variation_id"] == 100001
    # Normalization is case-insensitive.
    assert repo.get_by_hgvs(name.upper())["variation_id"] == 100001
    assert repo.get_by_hgvs("   ") is None


def test_get_by_hgvs_resolves_canonical_nucleotide_after_lean_build(repo):
    # LEAN build (no hgvs4variation source): the canonical nucleotide
    # expression derived from the variant_summary Name still resolves, even
    # though the stored full Name carries the trailing "(p....)" protein suffix.
    assert repo.get_by_hgvs("NM_007294.4(BRCA1):c.5266dupC")["variation_id"] == 100001
    # The ambiguous short protein form is not indexed in the lean build.
    assert repo.get_by_hgvs("p.Gln1756fs") is None


def test_get_by_hgvs_resolves_gene_unqualified_nucleotide(repo):
    # A clean transcript-qualified HGVS that OMITS the (GENE) qualifier resolves
    # on the first call: the stored canonical key is
    # "NM_007294.4(BRCA1):c.5266dupC" but a caller naturally writes
    # "NM_007294.4:c.5266dupC". Gene-insensitive matching bridges the gap so an
    # agent does not need a search_variants -> get_variant detour.
    v = repo.get_by_hgvs("NM_007294.4:c.5266dupC")
    assert v is not None and v["variation_id"] == 100001
    # Case-insensitive too.
    assert repo.get_by_hgvs("nm_007294.4:C.5266DUPC")["variation_id"] == 100001


def test_get_by_hgvs_gene_unqualified_no_false_positive(repo):
    # A well-formed but absent change on a real transcript must still miss; the
    # gene-insensitive fallback widens the gene, never the change.
    assert repo.get_by_hgvs("NM_007294.4:c.9999A>T") is None


def test_count_search_matches_result_total(repo):
    # count_search returns (count, capped) — unpack and verify total independent of limit/offset,
    # so the service can expose total_count / has_more pagination metadata.
    total, capped = repo.count_search("AP5Z1")
    assert total == 5 and capped is False
    page = repo.search("AP5Z1", limit=2, offset=0)
    assert len(page) == 2 and total > len(page)
    # Filters narrow the count consistently with the listing.
    path_total, _ = repo.count_search("AP5Z1", classification="pathogenic")
    assert 0 < path_total <= total


def test_get_by_hgvs_resolves_hgvs4variation_forms(repo_with_hgvs):
    # After ingesting hgvs4variation, get_by_hgvs resolves the full Nucleotide
    # expression and the full protein expression to the VariationID.
    repo = repo_with_hgvs
    assert repo.get_by_hgvs("NM_007294.4(BRCA1):c.5266dupC")["variation_id"] == 100001
    # #148: protein expressions are not indexed. One NP_ change can belong to several records
    # (different c. changes, same p. change) and the lookup takes LIMIT 1 -> a wrong record.
    assert repo.get_by_hgvs("NP_009225.1:p.Gln1756fs") is None
    # The bare short forms are ambiguous and no longer indexed -> no resolution.
    assert repo.get_by_hgvs("c.5266dupC") is None
    assert repo.get_by_hgvs("p.Gln1756fs") is None
    # Genomic g. expressions are intentionally not indexed.
    assert repo.get_by_hgvs("NC_000017.11:g.43094464dupG") is None


def test_search_and_gene(repo):
    hits = repo.search("BRCA1", limit=10)
    assert hits and all("variation_id" in h for h in hits)
    g = repo.variants_by_gene("brca1", min_stars=0)
    assert g and g == sorted(g, key=lambda x: -x["star_rating"])


def test_search_filters(repo):
    pathogenic = repo.search("BRCA1", classification="pathogenic")
    assert pathogenic and all(h["classification"] == "pathogenic" for h in pathogenic)

    starred = repo.search("BRCA1", min_stars=3)
    assert starred and all(h["star_rating"] >= 3 for h in starred)

    by_gene = repo.search("c.", gene_symbol="MLH1", limit=50)
    assert by_gene and all(h["gene_symbol"] == "MLH1" for h in by_gene)

    grch37 = repo.search("BRCA1", assembly="GRCh37")
    assert grch37
    for h in grch37:
        assert any(c["assembly"] == "GRCh37" for c in h["coordinates"])


def test_search_empty_query_like_fallback(repo):
    # Empty query exercises the LIKE fallback path; with a gene filter it should
    # still return that gene's variants.
    hits = repo.search("", gene_symbol="TTN", limit=50)
    assert hits and all(h["gene_symbol"] == "TTN" for h in hits)


def test_search_pagination(repo):
    page1 = repo.search("AP5Z1", limit=2, offset=0)
    page2 = repo.search("AP5Z1", limit=2, offset=2)
    assert len(page1) == 2
    ids1 = {h["variation_id"] for h in page1}
    ids2 = {h["variation_id"] for h in page2}
    assert ids1.isdisjoint(ids2)


def test_variants_by_gene_count_and_filters(repo):
    total = repo.count_variants_by_gene("AP5Z1")
    assert total == 5  # five AP5Z1 variants in the fixture
    listed = repo.variants_by_gene("AP5Z1", limit=100)
    assert len(listed) == total

    path_only = repo.count_variants_by_gene("AP5Z1", classification="pathogenic")
    assert 0 < path_only <= total


def test_variants_by_gene_sort_default(repo):
    listed = repo.variants_by_gene("MLH1")
    assert listed == sorted(listed, key=lambda x: -x["star_rating"])


def test_variants_by_gene_sort_stars_asc(repo):
    asc = repo.variants_by_gene("AP5Z1", sort="stars_asc", limit=100)
    assert asc == sorted(asc, key=lambda x: x["star_rating"])


def test_variants_by_gene_sort_name(repo):
    by_name = repo.variants_by_gene("AP5Z1", sort="name", limit=100)
    names = [r.get("name") or "" for r in by_name]
    assert names == sorted(names, key=str.lower)


def test_gene_summary_and_meta(repo):
    gs = repo.gene_summary("BRCA1")
    assert gs and gs["total_count"] >= 1
    # Case-insensitive lookup.
    assert repo.gene_summary("brca1")["total_count"] == gs["total_count"]
    assert repo.gene_summary("NOSUCHGENE") is None

    m = repo.meta()
    assert m["clinvar_release_date"]
    assert m["variant_count"] == 20


def test_search_and_is_more_selective_than_or(repo):
    # "BRCA1" + "Cys61Gly" co-occur only in VariationID 100002.
    and_rows = repo.search("BRCA1 Cys61Gly", match_mode="and", limit=50)
    or_rows = repo.search("BRCA1 Cys61Gly", match_mode="or", limit=50)
    and_ids = {r["variation_id"] for r in and_rows}
    or_ids = {r["variation_id"] for r in or_rows}
    assert and_ids == {100002}
    assert and_ids < or_ids  # OR is a strict superset (all BRCA1 rows, etc.)


def test_count_search_caps_at_exact_max(repo):
    full, capped_full = repo.count_search("BRCA1")
    assert full == 5 and capped_full is False
    n, capped = repo.count_search("BRCA1", count_exact_max=2)
    assert n == 2 and capped is True


def test_gene_stripped_hgvs_key_is_indexed(repo):
    # The gene-less canonical form must exist as an EQUALITY key (not just resolvable
    # via the LIKE fallback). Keys are stored lower-cased.
    for key in ("nm_007294.4:c.5266dupc", "nm_007294.4:c.5333-1g>a"):
        hit = repo._conn.execute("SELECT 1 FROM hgvs_lookup WHERE hgvs_norm = ?", (key,)).fetchone()
        assert hit is not None, f"missing gene-stripped key: {key}"
    # And it resolves to the right variant.
    assert repo.get_by_hgvs("NM_007294.4:c.5266dupC")["variation_id"] == 100001


def test_parallel_lookups_never_cross_rows(repo):
    """#141: concurrent ``asyncio.to_thread`` lookups each get their OWN row back.

    One shared sqlite3 connection across worker threads leaked rows between queries
    (InterfaceError / IndexError / another variant's data).
    """
    import asyncio

    ids = list(range(100001, 100021))
    expected = {vid: repo.get_by_variation_id(vid) for vid in ids}

    async def run() -> list[tuple[int, object]]:
        keys = [ids[i % len(ids)] for i in range(50)] * 20
        results = await asyncio.gather(
            *(asyncio.to_thread(repo.get_by_variation_id, vid) for vid in keys)
        )
        return list(zip(keys, results, strict=True))

    for key, got in asyncio.run(run()):
        assert got == expected[key]


@pytest.mark.parametrize("query", ["BRCA1", ""])
def test_search_deadline_raises_actionable_input_error(repo, monkeypatch, query):
    """#141: a search past its deadline fails fast and names ``query``, never a LIKE fallback."""
    from clinvar_link.data import repository
    from clinvar_link.exceptions import ToolInputError

    monkeypatch.setattr(repository, "SEARCH_DEADLINE_S", -1.0)
    monkeypatch.setattr(repository, "_PROGRESS_OPS", 1)
    with pytest.raises(ToolInputError) as err:
        repo.search(query, gene_symbol="BRCA1")
    assert err.value.field == "query"
    with pytest.raises(ToolInputError):
        repo.count_search(query)
    monkeypatch.undo()
    assert repo.search("BRCA1")  # the handler is cleared afterwards


def test_legacy_dup_del_bases_must_count_the_span():
    """#147: bases that miscount the dup/del span are not silently dropped."""
    from clinvar_link.data.repository import _drop_legacy_bases

    assert _drop_legacy_bases("nm_007294.4:c.5266dupc") == "nm_007294.4:c.5266dup"
    assert _drop_legacy_bases("nm_1.1:c.68_69delag") == "nm_1.1:c.68_69del"
    assert _drop_legacy_bases("nm_1.1:c.68_69delagt") is None
    assert _drop_legacy_bases("nm_1.1:c.100+1_100+3delagt") == "nm_1.1:c.100+1_100+3del"
    assert _drop_legacy_bases("nm_1.1:c.80_83delinstgct") is None
    assert _drop_legacy_bases("nm_1.1:c.5266dup") is None


def test_get_by_hgvs_resolves_non_mane_transcript(repo, repo_with_hgvs):
    """#148: an HGVS on another NM_ transcript of a held record resolves to the same record."""
    mane = repo_with_hgvs.get_by_hgvs("NM_007294.4:c.5266dupC")["variation_id"]
    assert repo_with_hgvs.get_by_hgvs("NM_007300.4:c.5329dup")["variation_id"] == mane
    assert repo.get_by_hgvs("NM_007300.4:c.5329dup") is None  # the lean (shipped) bundle
    # Only NM_ nucleotide expressions are indexed: not LRG_ / NP_ / LRG_p.
    assert repo_with_hgvs.get_by_hgvs("LRG_292t1:c.5266dup") is None
    assert repo_with_hgvs.get_by_hgvs("NP_009231.2:p.Gln1777fs") is None


def test_table_presence_flags_cached_at_init(built_db):
    from clinvar_link.data.repository import ClinVarRepository

    r = ClinVarRepository(built_db)
    expected = (r.has_citations(), r.has_submissions(), r.has_somatic())
    r.close()
    # Must read cached booleans without touching SQLite again.
    assert (r.has_citations(), r.has_submissions(), r.has_somatic()) == expected


def test_somatic_where_uses_indexed_gene_subquery():
    from clinvar_link.data.repository import ClinVarRepository

    where, params = ClinVarRepository._somatic_where("brca1", None, None, None)
    assert "gene_index" in where
    assert "UPPER(v.gene_symbol)" not in where
    assert params == ["BRCA1"]


def test_multi_row_queries_batch_coordinate_lookups(built_db):
    from clinvar_link.data.repository import ClinVarRepository

    r = ClinVarRepository(built_db)
    try:
        statements: list[str] = []
        with r._connection() as conn:
            conn.set_trace_callback(statements.append)
            try:
                rows = r.variants_by_gene("BRCA1", limit=50)
            finally:
                conn.set_trace_callback(None)
        assert len(rows) > 1
        assert all(isinstance(row["coordinates"], list) for row in rows)
        coord_queries = [s for s in statements if "variant_coordinate" in s]
        assert len(coord_queries) == 1

        statements.clear()
        with r._connection() as conn:
            conn.set_trace_callback(statements.append)
            try:
                search_rows = r.search("BRCA1", limit=50)
            finally:
                conn.set_trace_callback(None)
        assert len(search_rows) > 1
        coord_queries = [s for s in statements if "variant_coordinate" in s]
        assert len(coord_queries) == 1
    finally:
        r.close()


def test_bounded_pool_caps_connections_and_closes_safely(built_db):
    import concurrent.futures
    import threading

    from clinvar_link.data.repository import ClinVarRepository
    from clinvar_link.exceptions import ClinVarDataError

    r = ClinVarRepository(built_db)
    try:
        with r._connection() as conn:
            assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
            assert conn.execute("PRAGMA temp_store").fetchone()[0] == 2
            assert conn.execute("PRAGMA cache_size").fetchone()[0] == -4000

        barrier = threading.Barrier(8)

        def worker(vid: int) -> int | None:
            barrier.wait()
            rec = r.get_by_variation_id(vid)
            return rec["variation_id"] if rec else None

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(worker, [100001 + (i % 5) for i in range(40)]))

        assert len(results) == 40
        assert r._created <= 4

        # Closing while a connection is checked out must close it cleanly on return.
        in_checkout = threading.Event()
        release = threading.Event()

        def hold() -> None:
            with r._connection() as conn:
                in_checkout.set()
                release.wait(timeout=5)
                assert conn.execute("SELECT 1").fetchone()[0] == 1

        t = threading.Thread(target=hold)
        t.start()
        assert in_checkout.wait(timeout=5)
        r.close()
        release.set()
        t.join(timeout=5)

        with pytest.raises(ClinVarDataError, match="closed"):
            r.get_by_variation_id(100001)
    finally:
        r.close()


def test_corrupt_or_truncated_db_raises_clinvar_data_error(tmp_path):
    from clinvar_link.data.repository import ClinVarRepository
    from clinvar_link.exceptions import ClinVarDataError

    bad_db = tmp_path / "corrupt.sqlite"
    bad_db.write_bytes(b"not a valid sqlite database header" * 4)
    with pytest.raises(ClinVarDataError):
        ClinVarRepository(bad_db)


def test_pool_close_wakes_blocked_waiters_without_hanging(built_db):
    import threading

    from clinvar_link.data.repository import ClinVarRepository
    from clinvar_link.exceptions import ClinVarDataError

    repo = ClinVarRepository(built_db)
    held = threading.Barrier(4 + 1)
    release_holders = threading.Event()
    waiter_started = threading.Barrier(2 + 1)
    waiter_errors: list[BaseException] = []

    def holder() -> None:
        with repo._connection():
            held.wait(timeout=5)
            release_holders.wait(timeout=5)

    def waiter() -> None:
        waiter_started.wait(timeout=5)
        try:
            with repo._connection():
                pass
        except ClinVarDataError as exc:
            waiter_errors.append(exc)

    holders = [threading.Thread(target=holder) for _ in range(4)]
    waiters = [threading.Thread(target=waiter) for _ in range(2)]
    for t in holders:
        t.start()
    held.wait(timeout=5)
    for t in waiters:
        t.start()
    waiter_started.wait(timeout=5)

    threading.Event().wait(0.05)
    repo.close()

    for t in waiters:
        t.join(timeout=3.0)
        assert not t.is_alive(), "blocked waiter hung after repo.close()"

    release_holders.set()
    for t in holders:
        t.join(timeout=3.0)
        assert not t.is_alive()

    assert len(waiter_errors) == 2


def test_somatic_gene_filter_uses_gene_index_matching_search_semantics(tmp_path):
    """_somatic_where filters via gene_index (case-insensitive, supports multi-gene rows)."""
    import shutil
    import sqlite3

    from clinvar_link.config import Settings
    from clinvar_link.data.repository import ClinVarRepository
    from clinvar_link.ingest.builder import build_database

    fixtures = Path(__file__).parent / "fixtures"
    cfg = Settings(DATA_DIR=tmp_path / "som", DB_FILENAME="som.sqlite")
    build_database(cfg, source_path=fixtures / "variant_summary_somatic.txt")
    # Add a secondary gene_index entry on BRAF V600E (13961) to prove gene_index is used
    # rather than exact v.gene_symbol equality, matching search()'s gene_symbol filter.
    db_copy = tmp_path / "som_multi.sqlite"
    shutil.copy2(cfg.db_path, db_copy)
    with sqlite3.connect(db_copy) as conn:
        conn.execute(
            "INSERT INTO gene_index (gene_symbol_upper, variation_id) VALUES (?, ?)",
            ("COGENE", 13961),
        )
    repo = ClinVarRepository(db_copy)
    try:
        somatic_rows, total = repo.search_somatic(
            gene="cogene", impact=None, oncogenicity=None, tumour=None, limit=10, offset=0
        )
        search_rows = repo.search("", gene_symbol="cogene", limit=10)
        assert total == 1
        assert [r["variation_id"] for r in somatic_rows] == [13961]
        assert [r["variation_id"] for r in search_rows] == [13961]
    finally:
        repo.close()
