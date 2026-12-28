"""Read-only SQLite repository for the built ClinVar index.

All indexes (resolution lookups, gene membership, FTS5, per-gene summaries) are
pre-computed by :mod:`clinvar_link.ingest.builder`, so this layer only reads
rows, decodes the JSON list/object columns, and stitches the per-assembly
coordinates back onto each canonical ``variant`` row.

FTS5 queries are sanitized so raw user text never reaches ``MATCH`` (which can
raise on bare operator characters), with a ``LIKE`` fallback for empty or
pathological input.
"""

from __future__ import annotations

import functools
import json
import queue
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Concatenate

from clinvar_link.exceptions import AmbiguousIdentifierError, ClinVarDataError, ToolInputError

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
# A key held by several records (multi-allelic rsID, one Name under several VCVs) is reported
# as ambiguous with at most this many candidate VCVs, never resolved to one of them.
MAX_CANDIDATES = 5
# Legacy HGVS repeats a dup/del's bases (c.5266dupC); ClinVar names drop them (c.5266dup).
# delins/ins bases ARE the change: "delins..." fails [acgtn]+$ at the "i", so it is never touched.
_LEGACY_DELDUP_RE = re.compile(r"(?<=\d)(del|dup)([acgtn]+)$")
# Plain "<start>[_<end>]" positions; offsets (c.100+1) skip the length check.
_SPAN_RE = re.compile(r"[cgmn]\.(\d+)(?:_(\d+))?(?:del|dup)[acgtn]+$")


def _drop_legacy_bases(norm: str) -> str | None:
    """``c.5266dupc`` -> ``c.5266dup``; None when there are no bases or they miscount the span."""
    match = _LEGACY_DELDUP_RE.search(norm)
    if match is None:
        return None
    if (span := _SPAN_RE.search(norm)) is not None:
        start, end = int(span[1]), int(span[2] or span[1])
        if end - start + 1 != len(match[2]):
            return None
    return norm[: match.start(2)]


def _like_escape(value: str) -> str:
    """Escape LIKE wildcards so caller text is matched literally (ESCAPE '\\')."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# JSON-encoded columns on the ``variant`` table that decode to Python lists.
_JSON_LIST_FIELDS = ("molecular_consequence", "traits", "rcv_accessions")
# GRCh38 sorts first, GRCh37 next, then anything else.
_ASSEMBLY_ORDER = {"GRCh38": 0, "GRCh37": 1}
# One somatic SCV names the tumour type: substring of any decoded tumour name (not of the JSON).
# A tumour type matches as a substring of the MedGen name or exactly as the MedGen id (C0025202).
_TUMOUR_MATCH = (
    "EXISTS (SELECT 1 FROM json_each(tumour_types) "
    "WHERE json_extract(value, '$.name') LIKE ? ESCAPE '\\' "
    "OR json_extract(value, '$.medgen_id') = ?)"
)
# Wall-clock cap per search/count call, so a pathological scan fails fast instead of
# running into the router's 120 s cap (#141). A search tool call makes at most four.
SEARCH_DEADLINE_S = 20.0
_PROGRESS_OPS = 10_000  # SQLite VM steps between deadline checks


def _bounded[**P, R](
    fn: Callable[Concatenate[ClinVarRepository, P], R],
) -> Callable[Concatenate[ClinVarRepository, P], R]:
    """Abort the wrapped query after ``SEARCH_DEADLINE_S`` with an actionable input error."""

    @functools.wraps(fn)
    def wrapper(self: ClinVarRepository, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._connection() as conn:
            end = time.monotonic() + SEARCH_DEADLINE_S
            conn.set_progress_handler(lambda: time.monotonic() > end, _PROGRESS_OPS)
            try:
                return fn(self, *args, **kwargs)
            except sqlite3.OperationalError as exc:
                if str(exc) != "interrupted":
                    raise
                raise ToolInputError(
                    "search exceeded its time limit",
                    field="query",
                    public_reason=(
                        "matches too broadly to search in time; add more specific terms "
                        "or a gene_symbol / classification filter"
                    ),
                ) from exc
            finally:
                conn.set_progress_handler(None, 0)

    return wrapper


# Convert ClinVar's stored LastEvaluated ("Oct 01, 2024" or already ISO "2024-10-01") into a
# sortable/comparable ISO 8601 string in SQLite, yielding NULL for missing/placeholder ("-") rows.
# Works against existing shipped bundles without a schema change or rebuild (#163).
_LAST_EVALUATED_ISO = (
    "CASE "
    "WHEN v.last_evaluated GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' "
    "THEN v.last_evaluated "
    "WHEN length(v.last_evaluated) IN (11, 12) "
    "AND substr(v.last_evaluated, 4, 1) = ' ' "
    "AND substr(v.last_evaluated, -6, 2) = ', ' "
    "AND substr(v.last_evaluated, -4) GLOB '[0-9][0-9][0-9][0-9]' "
    "AND CASE WHEN length(v.last_evaluated) = 12 "
    "THEN substr(v.last_evaluated, 5, 2) GLOB '[0-9][0-9]' "
    "ELSE substr(v.last_evaluated, 5, 1) GLOB '[0-9]' END "
    "THEN substr(v.last_evaluated, -4) || '-' || "
    "(CASE substr(v.last_evaluated, 1, 3) "
    "WHEN 'Jan' THEN '01' WHEN 'Feb' THEN '02' WHEN 'Mar' THEN '03' "
    "WHEN 'Apr' THEN '04' WHEN 'May' THEN '05' WHEN 'Jun' THEN '06' "
    "WHEN 'Jul' THEN '07' WHEN 'Aug' THEN '08' WHEN 'Sep' THEN '09' "
    "WHEN 'Oct' THEN '10' WHEN 'Nov' THEN '11' WHEN 'Dec' THEN '12' END) || '-' || "
    "(CASE WHEN length(v.last_evaluated) = 12 "
    "THEN substr(v.last_evaluated, 5, 2) "
    "ELSE '0' || substr(v.last_evaluated, 5, 1) END) "
    "ELSE NULL END"
)


class ClinVarRepository:
    """Read-only access to the built ClinVar SQLite index."""

    # Allow-listed ORDER BY fragments; user input selects a key, never raw SQL.
    SORT_ORDERS = {
        "stars_desc": "v.star_rating DESC, v.variation_id",
        "stars_asc": "v.star_rating ASC, v.variation_id",
        "last_evaluated_desc": f"{_LAST_EVALUATED_ISO} DESC NULLS LAST, v.variation_id",
        "last_evaluated_asc": f"{_LAST_EVALUATED_ISO} ASC NULLS LAST, v.variation_id",
        "name": "v.name COLLATE NOCASE, v.variation_id",
        "variation_id": "v.variation_id",
    }

    _POOL_SIZE = 4
    _CLOSE_WAIT_S = 0.05

    def __init__(self, db_path: Path | str) -> None:
        """Open a bounded read-only connection pool to the ClinVar database."""
        self._path = Path(db_path)
        if not self._path.exists():
            raise ClinVarDataError(
                f"ClinVar database not found at {self._path}. "
                "Build it with the clinvar-link ingest CLI."
            )
        self._pool_size = self._POOL_SIZE
        self._pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(maxsize=self._pool_size)
        self._pool_lock = threading.Lock()
        self._created = 0
        self._closed = False
        self._local = threading.local()
        self._compat_conn: sqlite3.Connection | None = None

        conn = self._open_conn()  # fail at startup, not on the first query
        self._created = 1
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name IN ('variant_citation', 'submission', 'somatic_assertion')"
                ).fetchall()
            }
            self._has_citations = "variant_citation" in tables
            self._has_submissions = "submission" in tables
            self._has_somatic = "somatic_assertion" in tables
        except sqlite3.Error as exc:
            conn.close()
            self._created = 0
            raise ClinVarDataError(
                f"Cannot inspect ClinVar database at {self._path}: {exc}."
            ) from exc
        except Exception:
            conn.close()
            self._created = 0
            raise
        self._pool.put(conn)

    def _open_conn(self) -> sqlite3.Connection:
        try:
            uri = f"{self._path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        except sqlite3.Error as exc:  # pragma: no cover - rare OS-level failure
            raise ClinVarDataError(f"Cannot open ClinVar database at {self._path}: {exc}.") from exc
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA cache_size=-4000")
            conn.execute("PRAGMA mmap_size=134217728")
        except sqlite3.Error as exc:
            conn.close()
            raise ClinVarDataError(
                f"Cannot configure ClinVar database at {self._path}: {exc}."
            ) from exc
        return conn

    def _is_closed(self) -> bool:
        return self._closed

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Borrow a pooled read-only connection (re-entrant within the same thread)."""
        active: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if active is not None:
            yield active
            return

        conn: sqlite3.Connection | None = None
        need_create = False
        with self._pool_lock:
            if self._is_closed():
                raise ClinVarDataError("ClinVar repository is closed.")
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                if self._created < self._pool_size:
                    self._created += 1
                    need_create = True

        if conn is None:
            if need_create:
                try:
                    conn = self._open_conn()
                except Exception:
                    with self._pool_lock:
                        self._created -= 1
                    raise
                with self._pool_lock:
                    if self._is_closed():
                        conn.close()
                        raise ClinVarDataError("ClinVar repository is closed.")
            else:
                while True:
                    try:
                        conn = self._pool.get(timeout=self._CLOSE_WAIT_S)
                        break
                    except queue.Empty:
                        with self._pool_lock:
                            if self._is_closed():
                                raise ClinVarDataError("ClinVar repository is closed.") from None
                with self._pool_lock:
                    if self._is_closed():
                        conn.close()
                        raise ClinVarDataError("ClinVar repository is closed.")

        self._local.conn = conn
        try:
            yield conn
        finally:
            self._local.conn = None
            with self._pool_lock:
                if self._is_closed():
                    conn.close()
                else:
                    self._pool.put(conn)

    @property
    def _conn(self) -> sqlite3.Connection:
        """Compatibility accessor: active checked-out conn, or a lazy read-only conn for tests."""
        active: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if active is not None:
            return active
        with self._pool_lock:
            if self._closed:
                raise ClinVarDataError("ClinVar repository is closed.")
            if self._compat_conn is None:
                self._compat_conn = self._open_conn()
            return self._compat_conn

    # -- row decoding ----------------------------------------------------------

    def _coordinates(
        self, vid: int, conn: sqlite3.Connection | None = None
    ) -> list[dict[str, Any]]:
        """Return per-assembly coordinate dicts for a variant (GRCh38 first)."""
        if conn is not None:
            rows = conn.execute(
                "SELECT * FROM variant_coordinate WHERE variation_id = ?",
                (vid,),
            ).fetchall()
        else:
            with self._connection() as pooled:
                rows = pooled.execute(
                    "SELECT * FROM variant_coordinate WHERE variation_id = ?",
                    (vid,),
                ).fetchall()
        coords = [dict(r) for r in rows]
        coords.sort(key=lambda c: _ASSEMBLY_ORDER.get(c.get("assembly", ""), 99))
        return coords

    def _coordinates_by_vids(
        self, vids: list[int], conn: sqlite3.Connection | None = None
    ) -> dict[int, list[dict[str, Any]]]:
        """Batch-fetch per-assembly coordinate dicts for many variants (GRCh38 first)."""
        if not vids:
            return {}
        unique_vids = list(dict.fromkeys(vids))
        grouped: dict[int, list[dict[str, Any]]] = {}

        def _fetch(db: sqlite3.Connection) -> None:
            for start in range(0, len(unique_vids), 900):
                chunk = unique_vids[start : start + 900]
                marks = ", ".join("?" for _ in chunk)
                rows = db.execute(
                    f"SELECT * FROM variant_coordinate WHERE variation_id IN ({marks})",  # noqa: S608
                    chunk,
                ).fetchall()
                for row in rows:
                    grouped.setdefault(int(row["variation_id"]), []).append(dict(row))

        if conn is not None:
            _fetch(conn)
        else:
            with self._connection() as pooled:
                _fetch(pooled)

        for coords in grouped.values():
            coords.sort(key=lambda c: _ASSEMBLY_ORDER.get(c.get("assembly", ""), 99))
        return grouped

    @staticmethod
    def _decode_variant_row(row: sqlite3.Row, coords: list[dict[str, Any]]) -> dict[str, Any]:
        """Convert a ``variant`` Row to a dict, decoding JSON and attaching coords."""
        record: dict[str, Any] = {}
        for key in row.keys():  # noqa: SIM118 - sqlite3.Row.keys() needed for names
            value = row[key]
            if key in _JSON_LIST_FIELDS:
                record[key] = json.loads(value) if value else []
            else:
                record[key] = value
        record["coordinates"] = coords
        return record

    def _row_to_variant(
        self, row: sqlite3.Row, conn: sqlite3.Connection | None = None
    ) -> dict[str, Any]:
        """Convert a ``variant`` Row to a dict, decoding JSON and attaching coords."""
        return self._decode_variant_row(row, self._coordinates(int(row["variation_id"]), conn=conn))

    def _rows_to_variants(
        self, rows: list[sqlite3.Row], conn: sqlite3.Connection | None = None
    ) -> list[dict[str, Any]]:
        """Convert multiple ``variant`` rows with a single batched coordinate query."""
        if not rows:
            return []
        vids = [int(r["variation_id"]) for r in rows]
        coords_map = self._coordinates_by_vids(vids, conn=conn)
        return [
            self._decode_variant_row(r, coords_map.get(int(r["variation_id"]), [])) for r in rows
        ]

    # -- direct lookups --------------------------------------------------------

    def get_by_variation_id(self, vid: int) -> dict[str, Any] | None:
        """Return the canonical variant for a VariationID, or ``None``."""
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM variant WHERE variation_id = ?", (vid,)).fetchone()
            return self._row_to_variant(row, conn=conn) if row is not None else None

    def get_by_vcv(self, vcv: str) -> dict[str, Any] | None:
        """Return a variant by VCV accession; handles ``VCV000012345`` or ``12345``."""
        text = (vcv or "").strip()
        if text.upper().startswith("VCV"):
            text = text[3:]
        text = text.strip()
        try:
            vid = int(text)
        except ValueError, TypeError:
            return None
        return self.get_by_variation_id(vid)

    def _only_record(self, lookup_sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        """Return the one variant a lookup key names, ``None`` for none, or raise if several.

        ``lookup_sql`` selects ``variation_id`` from a lookup table aliased ``k``; picking one of
        several records (MLH1 rs267607823 is a VUS and a pathogenic allele) would be a guess.
        """
        with self._connection() as conn:
            vids = [
                row[0]
                for row in conn.execute(
                    # lookup_sql is one of this class's constant clauses; values bind as params.
                    f"SELECT DISTINCT k.variation_id {lookup_sql} "  # noqa: S608
                    "AND EXISTS (SELECT 1 FROM variant v WHERE v.variation_id = k.variation_id) "
                    f"ORDER BY k.variation_id LIMIT {MAX_CANDIDATES + 1}",
                    params,
                )
            ]
            if len(vids) > 1:
                raise AmbiguousIdentifierError(
                    f"lookup key held by {len(vids)}+ records",
                    [f"VCV{vid:09d}" for vid in vids[:MAX_CANDIDATES]],
                    more=len(vids) > MAX_CANDIDATES,
                )
            return self.get_by_variation_id(vids[0]) if vids else None

    def get_by_rsid(self, rsid: int) -> dict[str, Any] | None:
        """Return the variant linked to a dbSNP rsid, ``None``, or raise if several are."""
        return self._only_record("FROM rsid_lookup k WHERE k.rsid = ?", (rsid,))

    def get_by_allele_id(self, allele_id: int) -> dict[str, Any] | None:
        """Return the variant linked to a ClinVar AlleleID, ``None``, or raise if several are."""
        return self._only_record("FROM allele_id_lookup k WHERE k.allele_id = ?", (allele_id,))

    def get_by_grch38_vcf(self, chrom: str, pos: int, ref: str, alt: str) -> dict[str, Any] | None:
        """Return the variant at a GRCh38 VCF-style CHROM-POS-REF-ALT, ``None``, or raise if several.

        The literal ``assembly = 'GRCh38'`` lets the partial idx_coord_vcf38 serve it; a bundle built
        before that index falls back to idx_coord_assembly (a per-chromosome scan, still correct).
        """
        return self._only_record(
            "FROM variant_coordinate k WHERE k.assembly = 'GRCh38' AND k.chromosome = ? "
            "AND k.position_vcf = ? AND k.reference_allele_vcf = ? AND k.alternate_allele_vcf = ?",
            (chrom, pos, ref, alt),
        )

    def get_by_hgvs(self, hgvs: str) -> dict[str, Any] | None:
        """Return the variant matching a normalized HGVS string, ``None``, or raise if several.

        Tries the exact normalized key first, then a gene-qualifier-insensitive
        match so a clean transcript-qualified expression that omits the ``(GENE)``
        qualifier (``NM_007294.4:c.5266dupC``) still resolves against the stored
        canonical key (``NM_007294.4(BRCA1):c.5266dupC``) on the first call. A miss that
        repeats a dup/del's bases (``c.5266dupC``) retries in ClinVar's current form
        (``c.5266dup``) (#147).
        """
        norm = (hgvs or "").strip().lower()
        if not norm:
            return None
        hit = self._get_by_hgvs_norm(norm)
        if hit is None and (short := _drop_legacy_bases(norm)) is not None:
            hit = self._get_by_hgvs_norm(short)
        return hit

    def _get_by_hgvs_norm(self, norm: str) -> dict[str, Any] | None:
        """Exact normalized key, then the gene-qualifier-insensitive match."""
        hit = self._only_record("FROM hgvs_lookup k WHERE k.hgvs_norm = ?", (norm,))
        return hit if hit is not None else self._get_by_hgvs_gene_insensitive(norm)

    def _get_by_hgvs_gene_insensitive(self, norm: str) -> dict[str, Any] | None:
        """Match a stored gene-qualified key when the query omits ``(GENE)``.

        Only fires for an ``accession:change`` shape that has no parenthesised
        gene before the colon; inserts a single LIKE wildcard for the gene and
        anchors on the accession prefix + change suffix (both escaped so caller
        text is matched literally). Widens the gene, never the change.
        """
        head, sep, tail = norm.partition(":")
        if not sep or "(" in head:
            return None
        pattern = f"{_like_escape(head)}(%):{_like_escape(tail)}"
        # The range bound lets idx_hgvs_norm serve the ``head(`` prefix (keys are lowercased
        # at build time), so a miss no longer scans the whole table (#141). ')' sorts after '('.
        return self._only_record(
            "FROM hgvs_lookup k WHERE k.hgvs_norm >= ? AND k.hgvs_norm < ? "
            "AND k.hgvs_norm LIKE ? ESCAPE '\\'",
            (f"{head}(", f"{head})", pattern),
        )

    # -- search ----------------------------------------------------------------

    @staticmethod
    def _fts_query(text: str, operator: str = "AND") -> str:
        """Build a safe FTS5 MATCH string (tokens joined by AND/OR, last prefix-matched)."""
        tokens = _FTS_TOKEN_RE.findall(text or "")
        if not tokens:
            return '""'
        quoted = [f'"{tok}"' for tok in tokens[:-1]]
        quoted.append(f'"{tokens[-1]}"*')
        joiner = " OR " if operator.upper() == "OR" else " AND "
        return joiner.join(quoted)

    @_bounded
    def search(
        self,
        query: str,
        *,
        gene_symbol: str | None = None,
        classification: str | None = None,
        min_stars: int | None = None,
        assembly: str | None = None,
        match_mode: str = "and",
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Search variants by free text (FTS5) with optional filters.

        Joins ``variant_fts.rowid`` to ``variant.variation_id``. When the query is
        empty or FTS5 raises on the sanitized input, falls back to a ``LIKE`` scan
        over ``variant.name`` / ``variant.gene_symbol``.
        """
        filter_sql, filter_params = self._search_filters(
            gene_symbol=gene_symbol,
            classification=classification,
            min_stars=min_stars,
            assembly=assembly,
        )

        tokens = _FTS_TOKEN_RE.findall(query or "")
        if tokens:
            match = self._fts_query(query, operator="OR" if match_mode == "or" else "AND")
            # filter_sql is built only from hardcoded clause strings; all
            # user-supplied values are bound via ``?`` parameters.
            sql = (
                "SELECT v.* FROM variant_fts f "  # noqa: S608
                "JOIN variant v ON v.variation_id = f.rowid "
                "WHERE variant_fts MATCH ?"
                f"{filter_sql} "
                "ORDER BY rank, v.variation_id LIMIT ? OFFSET ?"
            )
            try:
                with self._connection() as conn:
                    rows = conn.execute(sql, (match, *filter_params, limit, offset)).fetchall()
                    return self._rows_to_variants(rows, conn=conn)
            except sqlite3.Error as exc:
                if str(exc) == "interrupted":  # deadline hit: never fall back to a slower scan
                    raise
                # otherwise fall through to LIKE

        return self._search_like(
            query,
            filter_sql=filter_sql,
            filter_params=filter_params,
            limit=limit,
            offset=offset,
        )

    def _search_like(
        self,
        query: str,
        *,
        filter_sql: str,
        filter_params: list[Any],
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        """LIKE fallback over ``variant.name`` / ``variant.gene_symbol``."""
        cleaned = (query or "").replace("%", "").replace("_", "").strip().upper()
        pattern = f"%{cleaned}%"
        # filter_sql is hardcoded; user values are bound via ``?`` parameters.
        sql = (
            "SELECT v.* FROM variant v "  # noqa: S608
            "WHERE (UPPER(v.name) LIKE ? OR UPPER(v.gene_symbol) LIKE ?)"
            f"{filter_sql} "
            "ORDER BY v.star_rating DESC, v.variation_id LIMIT ? OFFSET ?"
        )
        with self._connection() as conn:
            rows = conn.execute(sql, (pattern, pattern, *filter_params, limit, offset)).fetchall()
            return self._rows_to_variants(rows, conn=conn)

    @_bounded
    def count_search(
        self,
        query: str,
        *,
        gene_symbol: str | None = None,
        classification: str | None = None,
        min_stars: int | None = None,
        assembly: str | None = None,
        match_mode: str = "and",
        count_exact_max: int | None = None,
    ) -> tuple[int, bool]:
        """Return (match_count, capped). When ``count_exact_max`` is set, the scan
        stops after that many rows and ``capped`` is True if more exist."""
        filter_sql, filter_params = self._search_filters(
            gene_symbol=gene_symbol,
            classification=classification,
            min_stars=min_stars,
            assembly=assembly,
        )

        def _capped(n: int) -> tuple[int, bool]:
            if count_exact_max is not None and n > count_exact_max:
                return count_exact_max, True
            return n, False

        tokens = _FTS_TOKEN_RE.findall(query or "")
        if tokens:
            match = self._fts_query(query, operator="OR" if match_mode == "or" else "AND")
            base = (
                "SELECT 1 FROM variant_fts f "  # noqa: S608
                "JOIN variant v ON v.variation_id = f.rowid "
                "WHERE variant_fts MATCH ?"
                f"{filter_sql}"
            )
            params: list[Any] = [match, *filter_params]
            sql, params = self._wrap_count(base, params, count_exact_max)
            try:
                with self._connection() as conn:
                    row = conn.execute(sql, tuple(params)).fetchone()
                return _capped(int(row["n"]) if row is not None else 0)
            except sqlite3.Error as exc:
                if str(exc) == "interrupted":  # deadline hit: never fall back to a slower scan
                    raise
        cleaned = (query or "").replace("%", "").replace("_", "").strip().upper()
        pattern = f"%{cleaned}%"
        base = (
            "SELECT 1 FROM variant v "  # noqa: S608
            "WHERE (UPPER(v.name) LIKE ? OR UPPER(v.gene_symbol) LIKE ?)"
            f"{filter_sql}"
        )
        params = [pattern, pattern, *filter_params]
        sql, params = self._wrap_count(base, params, count_exact_max)
        with self._connection() as conn:
            row = conn.execute(sql, tuple(params)).fetchone()
        return _capped(int(row["n"]) if row is not None else 0)

    @staticmethod
    def _wrap_count(
        base: str, params: list[Any], count_exact_max: int | None
    ) -> tuple[str, list[Any]]:
        """Wrap a row-yielding query in COUNT(*), bounding the scan when capping."""
        if count_exact_max is not None:
            return f"SELECT COUNT(*) AS n FROM ({base} LIMIT ?)", [*params, count_exact_max + 1]  # noqa: S608
        return f"SELECT COUNT(*) AS n FROM ({base})", params  # noqa: S608

    @staticmethod
    def _search_filters(
        *,
        gene_symbol: str | None,
        classification: str | None,
        min_stars: int | None,
        assembly: str | None,
    ) -> tuple[str, list[Any]]:
        """Build the shared optional-filter SQL fragment and its bound params."""
        clauses: list[str] = []
        params: list[Any] = []
        if gene_symbol:
            # gene_index (indexed) holds exactly (UPPER(gene_symbol), variation_id) per variant;
            # UPPER(v.gene_symbol) alone forced a full-table scan (#141).
            clauses.append(
                "v.variation_id IN (SELECT variation_id FROM gene_index WHERE gene_symbol_upper = ?)"
            )
            params.append(gene_symbol.upper())
        if classification:
            clauses.append("v.classification = ?")
            params.append(classification)
        if min_stars is not None:
            clauses.append("v.star_rating >= ?")
            params.append(min_stars)
        if assembly:
            clauses.append(
                "EXISTS (SELECT 1 FROM variant_coordinate c "
                "WHERE c.variation_id = v.variation_id AND c.assembly = ?)"
            )
            params.append(assembly)
        fragment = "".join(f" AND {clause}" for clause in clauses)
        return fragment, params

    # -- gene-scoped listing ---------------------------------------------------

    def variants_by_gene(
        self,
        gene_symbol: str,
        *,
        classification: str | None = None,
        min_stars: int | None = None,
        evaluated_since: str | None = None,
        sort: str = "stars_desc",
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return variants for a gene (via ``gene_index``), with optional filters."""
        where, params = self._gene_filters(
            gene_symbol,
            classification=classification,
            min_stars=min_stars,
            evaluated_since=evaluated_since,
        )
        order = self.SORT_ORDERS.get(sort, self.SORT_ORDERS["stars_desc"])
        # ``where``/``order`` are built from hardcoded fragments; user values
        # are bound via ``?`` parameters.
        sql = (
            "SELECT v.* FROM gene_index g JOIN variant v "  # noqa: S608
            "ON v.variation_id = g.variation_id "
            f"WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?"
        )
        with self._connection() as conn:
            rows = conn.execute(sql, (*params, limit, offset)).fetchall()
            return self._rows_to_variants(rows, conn=conn)

    def count_variants_by_gene(
        self,
        gene_symbol: str,
        *,
        classification: str | None = None,
        min_stars: int | None = None,
        evaluated_since: str | None = None,
    ) -> int:
        """Return the total variant count for a gene (for pagination totals)."""
        where, params = self._gene_filters(
            gene_symbol,
            classification=classification,
            min_stars=min_stars,
            evaluated_since=evaluated_since,
        )
        # ``where`` is hardcoded; user values are bound via ``?`` parameters.
        sql = (
            "SELECT COUNT(*) AS n FROM gene_index g JOIN variant v "  # noqa: S608
            "ON v.variation_id = g.variation_id "
            f"WHERE {where}"
        )
        with self._connection() as conn:
            row = conn.execute(sql, tuple(params)).fetchone()
        return int(row["n"]) if row is not None else 0

    @staticmethod
    def _gene_filters(
        gene_symbol: str,
        *,
        classification: str | None,
        min_stars: int | None,
        evaluated_since: str | None = None,
    ) -> tuple[str, list[Any]]:
        """Build the WHERE fragment shared by gene listing + count queries."""
        clauses = ["g.gene_symbol_upper = ?"]
        params: list[Any] = [gene_symbol.upper()]
        if classification:
            clauses.append("v.classification = ?")
            params.append(classification)
        if min_stars is not None:
            clauses.append("v.star_rating >= ?")
            params.append(min_stars)
        if evaluated_since is not None:
            clauses.append(f"{_LAST_EVALUATED_ISO} >= ?")
            params.append(evaluated_since)
        return " AND ".join(clauses), params

    # -- citations (var_citations.txt) ------------------------------------------

    def has_citations(self) -> bool:
        """True if this index carries ``variant_citation`` (bundles before v0.6.0 do not)."""
        return self._has_citations

    def citations(self, vid: int, *, limit: int) -> tuple[list[dict[str, str]], int]:
        """Return (up to ``limit`` citations, total count) for one variant."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT source, citation_id FROM variant_citation WHERE variation_id = ? "
                "ORDER BY source, citation_id LIMIT ?",
                (vid, limit),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM variant_citation WHERE variation_id = ?", (vid,)
            ).fetchone()
        return [{"source": r["source"], "id": r["citation_id"]} for r in rows], int(total["n"])

    def variants_by_pmid(self, pmid: str, *, limit: int, offset: int) -> list[dict[str, Any]]:
        """Return the variants whose submissions cite PubMed ``pmid`` (highest stars first)."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT v.* FROM variant v WHERE v.variation_id IN ("
                "SELECT variation_id FROM variant_citation WHERE citation_id = ? AND source = 'PubMed'"
                ") ORDER BY v.star_rating DESC, v.variation_id LIMIT ? OFFSET ?",
                (pmid, limit, offset),
            ).fetchall()
            return self._rows_to_variants(rows, conn=conn)

    def count_by_pmid(self, pmid: str) -> int:
        """Return how many variants cite PubMed ``pmid``."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM variant_citation WHERE citation_id = ? AND source = 'PubMed'",
                (pmid,),
            ).fetchone()
        return int(row["n"]) if row is not None else 0

    # -- submissions (VCV XML, #122) -------------------------------------------

    def has_submissions(self) -> bool:
        """True if this index carries ``submission`` (bundles before v0.7.0 do not)."""
        return self._has_submissions

    @staticmethod
    def _submission(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        for key in ("submitted_genes", "conditions", "pmids"):
            out[key] = json.loads(out[key] or "[]")
        return out

    def submissions_for_variant(self, vid: int) -> list[dict[str, Any]]:
        """Return every indexed (allow-listed) submission on one variant, by SCV."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM submission WHERE variation_id = ? ORDER BY scv", (vid,)
            ).fetchall()
        return [self._submission(r) for r in rows]

    def resolve_gene(self, gene_symbol: str) -> dict[str, Any]:
        """Resolve a symbol through HGNC: approved, else previous, else a UNIQUE alias.

        Returns ``matched_symbols`` (the input plus the gene's approved and previous symbols,
        uppercased), and ``hgnc_id`` / ``approved_symbol`` / ``resolved_via`` (None when the
        symbol is not in HGNC or an alias is ambiguous).
        """
        query = gene_symbol.strip().upper()
        out: dict[str, Any] = {
            "hgnc_id": None,
            "approved_symbol": None,
            "resolved_via": None,
            "matched_symbols": [query],
        }
        with self._connection() as conn:
            try:
                rows = conn.execute(
                    "SELECT DISTINCT hgnc_id, approved_symbol, kind FROM gene_alias "
                    "WHERE symbol_upper = ?",
                    (query,),
                ).fetchall()
            except sqlite3.OperationalError:  # an index without gene_alias: exact symbol only
                return out
            for kind in ("approved", "previous", "alias"):
                hits = {(r["hgnc_id"], r["approved_symbol"]) for r in rows if r["kind"] == kind}
                if len(hits) == 1:
                    ((hgnc_id, approved),) = hits
                    symbols = conn.execute(
                        "SELECT symbol_upper FROM gene_alias WHERE hgnc_id = ? "
                        "AND kind IN ('approved', 'previous') ORDER BY kind, symbol_upper",
                        (hgnc_id,),
                    ).fetchall()
                    out.update(
                        hgnc_id=hgnc_id,
                        approved_symbol=approved,
                        resolved_via=f"{kind}_symbol",
                        matched_symbols=list(dict.fromkeys([query, *(r[0] for r in symbols)])),
                    )
                    break
                if hits:  # ambiguous at this level: never guess between genes
                    break
        return out

    def symbol_for_hgnc_id(self, hgnc_id: str) -> str | None:
        """Return the approved symbol of an HGNC id, or None (also for an index without HGNC)."""
        with self._connection() as conn:
            try:
                row = conn.execute(
                    "SELECT approved_symbol FROM gene_alias WHERE hgnc_id = ? AND kind = 'approved'",
                    (hgnc_id,),
                ).fetchone()
            except sqlite3.OperationalError:
                return None
        return row[0] if row else None

    def _gene_submission_where(self, symbols: list[str], submitter: str) -> tuple[str, list[Any]]:
        marks = ", ".join("?" for _ in symbols)
        return (
            f"s.submitter = ? AND s.scv IN (SELECT scv FROM submission_gene "  # noqa: S608
            f"WHERE gene_symbol_upper IN ({marks}))",
            [submitter, *symbols],
        )

    def submissions_by_gene(
        self, symbols: list[str], submitter: str, *, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        """Return one submitter's submissions on any of ``symbols`` (VariationID, SCV order)."""
        where, params = self._gene_submission_where(symbols, submitter)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT s.* FROM submission s WHERE {where} "  # noqa: S608
                "ORDER BY s.variation_id, s.scv LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return [self._submission(r) for r in rows]

    def count_submissions_by_gene(self, symbols: list[str], submitter: str) -> int:
        """Return how many of one submitter's submissions are on any of ``symbols``."""
        where, params = self._gene_submission_where(symbols, submitter)
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM submission s WHERE {where}",  # noqa: S608
                params,
            ).fetchone()
        return int(row["n"])

    # -- somatic classifications (variant_summary cols 35-40 + VCV XML SCVs) ----

    def has_somatic(self) -> bool:
        """True if this index carries the somatic tables (bundles before v0.9.0 do not)."""
        return self._has_somatic

    def somatic_assertions(self, vids: list[int]) -> dict[int, list[dict[str, Any]]]:
        """Return the somatic SCVs of each variant (JSON columns decoded), keyed by VariationID."""
        marks = ", ".join("?" for _ in vids)
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM somatic_assertion WHERE variation_id IN ({marks}) "  # noqa: S608
                "ORDER BY classification, scv",
                vids,
            ).fetchall()
        out: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            rec = dict(row)
            rec["drugs"], rec["tumour_types"] = (
                json.loads(rec["drugs"] or "[]"),
                json.loads(rec["tumour_types"] or "[]"),
            )
            out.setdefault(rec["variation_id"], []).append(rec)
        return out

    def somatic_classification(self, vid: int) -> dict[str, Any] | None:
        """Return the flat somatic aggregates of one variant, or None when it has none."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM somatic_classification WHERE variation_id = ?", (vid,)
            ).fetchone()
        return dict(row) if row is not None else None

    def tumour_type_known(self, text: str) -> bool:
        """True if any somatic SCV names a tumour type containing ``text`` (case-insensitive)."""
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT 1 FROM somatic_assertion WHERE {_TUMOUR_MATCH} LIMIT 1",  # noqa: S608
                (f"%{_like_escape(text)}%", text.upper()),
            ).fetchone()
        return row is not None

    @staticmethod
    def _somatic_where(
        gene: str | None,
        impact: str | None,
        oncogenicity: str | None,
        tumour: str | None,
        vid: int | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = ["1 = 1"]
        params: list[Any] = []
        if vid is not None:
            clauses.append("s.variation_id = ?")
            params.append(vid)
        if gene:
            clauses.append(
                "v.variation_id IN (SELECT variation_id FROM gene_index WHERE gene_symbol_upper = ?)"
            )
            params.append(gene.upper())
        if impact:
            clauses.append("s.clinical_impact LIKE ?")
            params.append(f"{impact} %")
        if oncogenicity:
            clauses.append("s.oncogenicity = ?")
            params.append(oncogenicity)
        if tumour:
            clauses.append(
                "s.variation_id IN (SELECT variation_id FROM somatic_assertion "  # noqa: S608
                f"WHERE {_TUMOUR_MATCH})"
            )
            params += [f"%{_like_escape(tumour)}%", tumour.upper()]
        return " AND ".join(clauses), params

    def search_somatic(
        self,
        *,
        gene: str | None,
        impact: str | None,
        oncogenicity: str | None,
        tumour: str | None,
        limit: int,
        offset: int,
        vid: int | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (one page of somatic classification rows joined to their variant, total).

        ``impact`` is a tier prefix ("Tier I"): "Tier I - Strong" sorts before "Tier II - ...",
        so the plain text order is tier order; variants without a tier come last.
        """
        where, params = self._somatic_where(gene, impact, oncogenicity, tumour, vid)
        base = (
            "FROM somatic_classification s JOIN variant v ON v.variation_id = s.variation_id "
            f"WHERE {where}"
        )
        with self._connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT s.*, v.vcv_accession, v.gene_symbol, v.name, "
                f"v.clinical_significance {base} ORDER BY s.clinical_impact IS NULL, "
                "s.clinical_impact, v.gene_symbol, s.variation_id LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return [dict(r) for r in rows], int(total)

    # -- aggregates + provenance -----------------------------------------------

    def gene_exists(self, gene_symbol: str) -> bool:
        """True if the gene has any variant in the index (indexed lookup, no scan).

        Used to (a) reject an unknown ``gene_symbol`` filter with not_found instead of an empty
        success, and (b) decide whether a token in free-text search is really a gene symbol.
        """
        with self._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM gene_summary WHERE gene_symbol_upper = ? LIMIT 1",
                ((gene_symbol or "").upper(),),
            ).fetchone()
        return row is not None

    def gene_summary(self, gene_symbol: str) -> dict[str, Any] | None:
        """Return the precomputed per-gene summary dict, or ``None`` if absent."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT summary_json FROM gene_summary WHERE gene_symbol_upper = ?",
                (gene_symbol.upper(),),
            ).fetchone()
        if row is None or row["summary_json"] is None:
            return None
        result: dict[str, Any] = json.loads(row["summary_json"])
        return result

    def meta(self) -> dict[str, Any] | None:
        """Return build provenance from the ``meta`` table, or ``None``."""
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM meta WHERE id = 1").fetchone()
        return dict(row) if row is not None else None

    def close(self) -> None:
        """Close all pooled connections; any checked-out connection closes on return."""
        conns: list[sqlite3.Connection] = []
        with self._pool_lock:
            self._closed = True
            while True:
                try:
                    conns.append(self._pool.get_nowait())
                except queue.Empty:
                    break
            if self._compat_conn is not None:
                conns.append(self._compat_conn)
                self._compat_conn = None
        for conn in conns:
            conn.close()
