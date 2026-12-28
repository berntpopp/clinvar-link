"""Gene-scoped tools: get_gene_clinvar_summary, get_variants_by_gene.

`get_variants_by_gene.classification` is the parameter that hid 559 pathogenic BRCA1 variants
behind a capitalization difference. Its vocabulary is now DECLARED as an enum in the schema
(:mod:`clinvar_link.mcp.params`) and enforced at runtime (:mod:`clinvar_link.services`), so a
model can neither guess wrong nor be told, confidently, that there are none.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastmcp import FastMCP
from fastmcp.tools import ToolResult

from clinvar_link.mcp.annotations import READ_ONLY_OPEN_WORLD
from clinvar_link.mcp.errors import McpErrorContext, run_mcp_tool
from clinvar_link.mcp.params import (
    ClassificationFilter,
    EvaluatedSince,
    GeneSymbol,
    Limit,
    MinStars,
    Offset,
    RequestId,
    ResponseModeParam,
    SortParam,
    SubmitterFilter,
)
from clinvar_link.services import ClinVarService

# A SUCCESS returns the envelope dict; a FAILURE returns a ToolResult carrying the same
# envelope plus protocol isError:true (Response-Envelope Standard v1).
type ToolReturn = dict[str, Any] | ToolResult


def register_gene_tools(mcp: FastMCP, *, service_factory: Callable[[], ClinVarService]) -> None:
    """Register the gene-level ClinVar summary and per-variant listing tools."""

    @mcp.tool(
        name="get_gene_clinvar_summary",
        title="Get Gene ClinVar Summary",
        annotations=READ_ONLY_OPEN_WORLD,
        tags={"gene"},
        output_schema=None,
    )
    async def get_gene_clinvar_summary(
        gene_symbol: GeneSymbol,
        response_mode: ResponseModeParam = "compact",
        request_id: RequestId = None,
    ) -> ToolReturn:
        """Summarize a gene's ClinVar variant landscape: counts by clinical significance (pathogenic, likely pathogenic, VUS, benign, conflicting) and by review-status star rating, plus top associated traits. Use this for a gene-level overview before drilling into individual variants with get_variants_by_gene. Returns a recommended_citation."""

        async def _call() -> dict[str, Any]:
            service = service_factory()
            gene, resolved_from = await service.resolve_gene_argument(gene_symbol)
            result = await service.get_gene_clinvar_summary(
                gene or gene_symbol, response_mode=response_mode
            )
            if resolved_from:
                result["resolved_from"] = resolved_from
            symbol = result.get("gene_symbol", gene_symbol)
            result.setdefault("_meta", {})["next_commands"] = [
                {
                    "tool": "get_variants_by_gene",
                    "arguments": {"gene_symbol": symbol},
                },
                {"tool": "get_server_capabilities", "arguments": {}},
            ]
            return result

        return await run_mcp_tool(
            "get_gene_clinvar_summary",
            _call,
            context=McpErrorContext(
                tool_name="get_gene_clinvar_summary",
                gene_symbol=gene_symbol,
                request_id=request_id,
            ),
        )

    @mcp.tool(
        name="get_variants_by_gene",
        title="Get ClinVar Variants by Gene",
        annotations=READ_ONLY_OPEN_WORLD,
        tags={"gene"},
        output_schema=None,
    )
    async def get_variants_by_gene(
        gene_symbol: GeneSymbol,
        classification: ClassificationFilter = None,
        min_stars: MinStars = None,
        evaluated_since: EvaluatedSince = None,
        sort: SortParam = "stars_desc",
        submitter: SubmitterFilter = None,
        limit: Limit = 50,
        offset: Offset = 0,
        response_mode: ResponseModeParam = "compact",
        request_id: RequestId = None,
    ) -> ToolReturn:
        """List the ClinVar variants for a gene as per-variant rows (classification, star rating, last_evaluated), or with submitter=OMIM every OMIM submission on the gene (description text + PMIDs per family report). Use this after get_gene_clinvar_summary to enumerate individual records; narrow with classification / min_stars / evaluated_since (ISO YYYY-MM-DD, inclusive) and paginate with limit / offset (total_count / has_more / next_offset). classification accepts its enum or ClinVar's wording ('Likely pathogenic'), rejecting unrecognized values. Default sort is stars_desc; last_evaluated_desc / last_evaluated_asc sort by evaluation date. In minimal/compact mode the citation is hoisted to _meta.citation_template."""

        async def _call() -> dict[str, Any]:
            service = service_factory()
            gene, resolved_from = await service.resolve_gene_argument(gene_symbol)
            result = await service.get_variants_by_gene(
                gene or gene_symbol,
                classification=classification,
                min_stars=min_stars,
                evaluated_since=evaluated_since,
                sort=sort,
                limit=limit,
                offset=offset,
                response_mode=response_mode,
                submitter=submitter,
            )
            if resolved_from:
                result["resolved_from"] = resolved_from
            symbol = result.get("gene_symbol", gene_symbol)
            results = result.get("results") or []
            next_commands: list[dict[str, Any]] = []
            if results:
                vcv = results[0].get("vcv_accession")
                if vcv:
                    next_commands.append({"tool": "get_variant", "arguments": {"identifier": vcv}})
            next_commands.append(
                {
                    "tool": "get_gene_clinvar_summary",
                    "arguments": {"gene_symbol": symbol},
                }
            )
            next_commands.append({"tool": "get_server_capabilities", "arguments": {}})
            result.setdefault("_meta", {})["next_commands"] = next_commands
            return result

        return await run_mcp_tool(
            "get_variants_by_gene",
            _call,
            context=McpErrorContext(
                tool_name="get_variants_by_gene",
                gene_symbol=gene_symbol,
                request_id=request_id,
            ),
        )
