
import asyncio

from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.api.routes.incidents import router as incidents_router
from app.api.routes.reviews import router as reviews_router
from app.observability.live_lab import lab_enabled
from app.incidents.jobs import DurableWorker
from app.security.access import require_access, configured
from app.web_api import router as web_api_router


# ---------------------------------------------------------
# FastAPI Application
# ---------------------------------------------------------

app = FastAPI(
    title=settings.app_name,
    description=(
        "Agentic AI platform for automated "
        "production incident investigation."
    ),
    version="1.3.0",
    dependencies=[Depends(require_access)],
)


# ---------------------------------------------------------
# CORS
# ---------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://opspilot-frontend-qmhv.onrender.com",
        "http://localhost:5173",
        "https://opspilotagentic.netlify.app",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------
# API Routers
# ---------------------------------------------------------

# Incident management:
# POST /incidents/investigate
# POST /incidents
# GET  /incidents/{incident_id}
# GET  /incidents/{incident_id}/status

app.include_router(incidents_router)
app.include_router(reviews_router)

# Additional API features:
# POST /api/investigate
# GET  /api/metrics/{service}
# POST /api/runbook
# POST /api/mcp/call
# POST /api/chat

app.include_router(web_api_router)


# ---------------------------------------------------------
# Background Incident Worker
# ---------------------------------------------------------

worker = DurableWorker()
worker_task: asyncio.Task | None = None


@app.on_event("startup")
async def start_worker():
    global worker_task

    if worker_task is None or worker_task.done():
        worker_task = asyncio.create_task(worker.start())


@app.on_event("shutdown")
async def stop_worker():
    global worker_task

    if worker_task is not None:
        worker_task.cancel()

        try:
            await worker_task
        except asyncio.CancelledError:
            pass
        finally:
            worker_task = None


# ---------------------------------------------------------
# Health Check
# ---------------------------------------------------------

@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "service": settings.app_name,
        "environment": settings.environment,
        "version": app.version,
        "lab_enabled": lab_enabled(),
        "auth_enabled": configured(),
    }


@app.get("/ready", tags=["Health"])
async def readiness():
    """Check SQL connectivity and the current expected schema; not just liveness."""
    from fastapi.responses import JSONResponse
    from sqlalchemy import select
    from app.db.models import IncidentDB, DiagnosticReviewDB, InvestigationJobDB, JobAuditDB
    from app.db.session import AsyncSessionLocal
    try:
        async with asyncio.timeout(3):
            async with AsyncSessionLocal() as session:
                await session.execute(select(IncidentDB.incident_id).limit(1))
                await session.execute(select(DiagnosticReviewDB.incident_id).limit(1))
                await session.execute(select(InvestigationJobDB.incident_id).limit(1))
                await session.execute(select(JobAuditDB.event_id).limit(1))
        return {"status":"ready","database":"reachable","schema":"ready"}
    except Exception:
        return JSONResponse(status_code=503,content={"status":"not_ready","database_or_schema":"unavailable"})


@app.get("/api/access/session")
async def access_session(request: Request):
    principal=request.state.principal
    return {"name":principal.name,"role":principal.role,"secured":configured()}
