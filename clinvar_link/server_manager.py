"""Unified server manager for ClinVar Link.

A thin FastAPI host exposes ``/health`` and mounts the MCP HTTP app at the
configured ``mcp_path`` (default ``/mcp``). Unlike a remote-API server, the
service is backed by a local read-only SQLite index built by
``clinvar-link-data build``; the repository is opened once in the FastAPI
lifespan, stored on ``app.state`` for the MCP service factory, and closed on
shutdown.
"""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from typing import Any, cast

import structlog
import uvicorn
from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastmcp import FastMCP
from fastmcp.server.http import HostOriginGuardMiddleware

from clinvar_link import __version__
from clinvar_link.config import ServerConfig, settings
from clinvar_link.exceptions import ConfigurationError, MCPIntegrationError, StartupError
from clinvar_link.logging_config import configure_logging
from clinvar_link.mcp.facade import create_clinvar_mcp
from clinvar_link.runtime_data_identity import (
    RuntimeDataIdentityError,
    verify_runtime_identity,
)
from clinvar_link.services.clinvar_service import ClinVarService

_BUILD_HINT = "Build it with 'clinvar-link-data build' before starting the server."
# One public reason string for every data-identity failure: an unauthenticated probe
# must not learn which digest mismatched or which file went missing.
PUBLIC_DATA_UNAVAILABLE_REASON = "reference data unavailable"


class UnifiedServerManager:
    def __init__(self) -> None:
        self.app: FastAPI | None = None
        self.mcp: FastMCP | None = None
        self.shutdown_event = asyncio.Event()
        self.logger: Any = None
        self._current_transport = "unknown"

    # ---------------- service factory helpers ----------------

    def _create_service(self) -> ClinVarService:
        """Open the local SQLite index and wrap it in a service.

        If the database is missing, either build it on demand (when
        ``AUTO_BOOTSTRAP`` is on and a source file exists) or raise a
        :class:`StartupError` with the build hint.
        """
        from clinvar_link.data.repository import ClinVarRepository

        if not settings.db_path.exists():
            self._handle_missing_db()
        repo = ClinVarRepository(settings.db_path)
        return ClinVarService(repo)

    def _handle_missing_db(self) -> None:
        """React to a missing index: bootstrap if possible, else raise."""
        self.logger.error(
            "ClinVar database not found",
            db_path=str(settings.db_path),
            hint=_BUILD_HINT,
        )
        if not settings.AUTO_BOOTSTRAP:
            raise StartupError(f"ClinVar database not found at {settings.db_path}. {_BUILD_HINT}")
        source_path = settings.DATA_DIR / "variant_summary.txt.gz"
        if not source_path.exists():
            raise StartupError(
                f"AUTO_BOOTSTRAP is enabled but no source dump exists at "
                f"{source_path}. {_BUILD_HINT}"
            )
        self.logger.info("AUTO_BOOTSTRAP: building ClinVar index", source_path=str(source_path))
        from clinvar_link.ingest.builder import build_database

        build_database(settings, source_path=source_path)
        self.logger.info("AUTO_BOOTSTRAP: build complete", db_path=str(settings.db_path))

    # ---------------- runtime data identity ----------------

    def _bind_runtime_data_identity(self, app: FastAPI) -> None:
        """Prove the materialized data identity once, at store-open time.

        The GeneFoundry ``runtime-v1`` contract wants ``/health`` to publish what the
        deployment is configured for next to what the init sidecar actually materialized.
        The ClinVar index is several gigabytes, so it is rehashed here — once, while the
        store opens — and the proven pair is cached on ``app.state``; ``/health`` then
        costs nothing. A deployment that names no expected identity (development) simply
        publishes no ``release_identity``.
        """
        app.state.clinvar_data_identity = None
        app.state.clinvar_data_identity_error = None
        expected = settings.expected_data_identity
        if expected is None:
            self.logger.info("No runtime data identity configured; skipping verification")
            return
        try:
            actual = verify_runtime_identity(settings.materialized_root)
        except (OSError, RuntimeDataIdentityError) as exc:
            app.state.clinvar_data_identity_error = PUBLIC_DATA_UNAVAILABLE_REASON
            self.logger.error(
                "ClinVar runtime data identity verification failed",
                data_root=str(settings.DATA_DIR),
                error=str(exc),
            )
            return
        app.state.clinvar_data_identity = actual
        if actual != expected:
            app.state.clinvar_data_identity_error = PUBLIC_DATA_UNAVAILABLE_REASON
            self.logger.error(
                "Materialized ClinVar data identity does not match the configured release",
                expected=expected,
                actual=actual,
            )
            return
        self.logger.info("ClinVar runtime data identity verified", **actual)

    # ---------------- FastAPI host (health only) ----------------

    async def _create_fastapi_app(self, config: ServerConfig) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            self.logger.info("Starting ClinVar Link host application...")
            service = self._create_service()
            app.state.clinvar_service = service
            self._bind_runtime_data_identity(app)
            self.logger.info("Service ready", db_path=str(settings.db_path))
            try:
                yield
            finally:
                self.logger.info("Shutting down host application...")
                # Release the read-only SQLite connection cleanly.
                with suppress(Exception):  # best-effort teardown
                    service.repo.close()

        enable_docs = config.enable_docs and settings.ENABLE_SWAGGER
        app = FastAPI(
            title="ClinVar Link MCP Host",
            description="Thin FastAPI host that exposes /health and mounts the MCP HTTP app at /mcp.",
            version=__version__,
            lifespan=lifespan,
            docs_url="/docs" if enable_docs else None,
            redoc_url="/redoc" if enable_docs else None,
            openapi_url="/openapi.json" if enable_docs else None,
        )
        from genefoundry_core.http_security import add_data_version_header

        add_data_version_header(app, lambda: settings.BUNDLE_RELEASE_TAG)
        app.add_middleware(CorrelationIdMiddleware)
        cors_origins = settings.cors_origins_list
        # Never pair wildcard origins with credentials: browsers reject that
        # combination and it is a CORS anti-pattern (reflected-origin credential
        # exposure). Allow credentials only when an explicit allowlist is set.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=cors_origins != ["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
        app.add_middleware(
            HostOriginGuardMiddleware,
            allowed_hosts=config.allowed_hosts,
            allowed_origins=config.allowed_origins,
            mode="strict",
        )

        @app.get("/health")
        async def health() -> Any:
            release_date: str | None = None
            service = getattr(app.state, "clinvar_service", None)
            if service is not None:
                with suppress(Exception):  # best-effort; never fail health on meta
                    meta = await service.get_clinvar_meta()
                    release_date = meta.get("release_date")
            result: dict[str, Any] = {
                "status": "healthy",
                "version": __version__,
                "transport": "streamable-http-stateless",
                "clinvar_release_date": release_date,
                "data_available": service is not None,
            }
            expected = settings.expected_data_identity
            if expected is None:
                # Development: nothing was pinned, so there is no identity to prove and no
                # runtime-v1 fragment to publish. Deployments always pin both halves.
                return result
            actual = getattr(app.state, "clinvar_data_identity", None)
            if actual != expected:
                # Readiness, not liveness: never report healthy to a proxy or the fleet
                # controller while the served bytes are not the reviewed data release.
                result["status"] = "degraded"
                result["data_available"] = False
                result["reason"] = (
                    getattr(app.state, "clinvar_data_identity_error", None)
                    or PUBLIC_DATA_UNAVAILABLE_REASON
                )
                return JSONResponse(result, status_code=503)
            result["release_identity"] = {
                "schema_version": 1,
                "data_identity": {"expected": expected, "actual": actual},
            }
            return result

        return app

    # ---------------- MCP creation ----------------

    def _create_mcp_server(self, service_factory: Callable[[], ClinVarService]) -> FastMCP:
        try:
            mcp = create_clinvar_mcp(service_factory=service_factory)
            self.logger.info("MCP facade created")
            return mcp
        except Exception as e:
            raise MCPIntegrationError(f"Failed to create MCP server: {e}", "mcp") from e

    async def _create_unified_app(self, config: ServerConfig) -> FastAPI:
        """Create the FastAPI host and mount the strictly guarded MCP app."""
        self.app = await self._create_fastapi_app(config)

        def service_factory() -> ClinVarService:
            if self.app is None:
                raise RuntimeError("FastAPI host not initialized")
            return cast(ClinVarService, self.app.state.clinvar_service)

        self.mcp = self._create_mcp_server(service_factory)
        mcp_http_app = self.mcp.http_app(
            path=config.mcp_path,
            stateless_http=True,
            json_response=True,
            host_origin_protection=True,
            allowed_hosts=config.allowed_hosts,
            allowed_origins=config.allowed_origins,
        )
        self._compose_lifespan(self.app, mcp_http_app)
        self.app.mount("/", mcp_http_app)
        return self.app

    @staticmethod
    def _compose_lifespan(app: FastAPI, mcp_app: Any) -> None:
        fastapi_lifespan = app.router.lifespan_context
        mcp_lifespan = mcp_app.lifespan

        @asynccontextmanager
        async def combined(parent_app: FastAPI):
            async with fastapi_lifespan(parent_app):
                async with mcp_lifespan(mcp_app):
                    yield

        app.router.lifespan_context = combined

    # ---------------- signal handlers ----------------

    def _setup_signal_handlers(self) -> None:
        def handler(signum, _frame) -> None:
            self.logger.info(f"Received signal {signum}; shutting down...")
            self.shutdown_event.set()

        signal.signal(signal.SIGTERM, handler)
        signal.signal(signal.SIGINT, handler)

    # ---------------- entry points ----------------

    async def start_unified_server(self, config: ServerConfig, *, dev: bool = False) -> None:
        try:
            self._current_transport = "unified"
            log_format = "console" if dev else settings.LOG_FORMAT
            configure_logging(config.log_level, log_format)
            self.logger = structlog.get_logger("clinvar_link")

            self.app = await self._create_unified_app(config)

            self.logger.info(f"MCP HTTP at http://{config.host}:{config.port}{config.mcp_path}")
            self.logger.info(f"Health at http://{config.host}:{config.port}/health")

            self._setup_signal_handlers()

            uvicorn_config = uvicorn.Config(
                app=self.app,
                host=config.host,
                port=config.port,
                log_level=config.log_level.lower(),
                access_log=True,
            )
            await uvicorn.Server(uvicorn_config).serve()
        except StartupError:
            raise
        except Exception as e:
            raise StartupError(f"Failed to start unified server: {e}", "unified") from e

    async def start_server(self, config: ServerConfig, *, dev: bool = False) -> None:
        if config.transport in {"unified", "http"}:
            await self.start_unified_server(config, dev=dev)
        else:
            raise ConfigurationError(f"Unknown transport: {config.transport}")
