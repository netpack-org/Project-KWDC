"""
Kathmandu Warehousing & Distribution Center (KTM-WDC)
FastAPI Main Application Entry Point
"""
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Depends, Header, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from backend.config import settings
from backend.database import init_db_if_needed, get_db_info, get_db, check_db_connection
from backend.routers import auth, warehouses, admin, incharge, incharge_tools, inbound_assist, fleet, insurance, maps, uploads, equipment, security, payments, readiness, finance, app_home
from backend.services.overdue_monitor import run_overdue_sweep
from backend.services.sms_service import get_sms_provider_mode
from backend.services.cloud_storage import get_storage_status
from backend.services.rate_limit import rate_limit_middleware

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Safe startup initialization without circular imports
    init_db_if_needed()
    yield

app = FastAPI(
    title=settings.APP_NAME,
    description="Decentralized Commercial Warehousing, Fleet Telemetry & IRD FinTech Exchange for Nepal",
    version="1.0.0",
    lifespan=lifespan
)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.middleware("http")(rate_limit_middleware)

# Mount Routers
app.include_router(auth.router)
from backend.routers import stock_flow as stock_flow_router  # noqa: E402
app.include_router(stock_flow_router.router)
app.include_router(warehouses.router)
app.include_router(admin.router)
app.include_router(incharge.router)
app.include_router(incharge_tools.router)
from backend.routers import warehouse_layout as warehouse_layout_router
app.include_router(warehouse_layout_router.router)
from backend.routers import partner as partner_router  # noqa: E402
from backend.routers import handling as handling_router  # noqa: E402
app.include_router(handling_router.router)
app.include_router(partner_router.router)
app.include_router(inbound_assist.router)
app.include_router(app_home.router)
from backend.routers import guard as guard_router  # noqa: E402
app.include_router(guard_router.router)
from backend.routers import stock_labels as stock_labels_router  # noqa: E402
app.include_router(stock_labels_router.router)
from backend.routers import demo_data as demo_data_router  # noqa: E402
app.include_router(demo_data_router.router)
from backend.routers import ops_login as ops_login_router  # noqa: E402
app.include_router(ops_login_router.router)
from backend.routers import freight_rates as freight_rates_router  # noqa: E402
app.include_router(freight_rates_router.router)
import backend.services.push_service  # noqa: E402,F401  (phone push + freight trip progress)
app.include_router(fleet.router)
app.include_router(insurance.router)
app.include_router(maps.router)
app.include_router(uploads.router)
app.include_router(equipment.router)
app.include_router(security.router)
app.include_router(payments.router)
app.include_router(readiness.router)
app.include_router(finance.router)

# Ensure DB schema extensions & seed accounts run on serverless / TestClient imports too
init_db_if_needed()

# Template Engine & Static Files with Robust Vercel Paths
current_dir = os.path.dirname(os.path.abspath(__file__)) # .../backend
BASE_DIR = os.path.dirname(current_dir) # .../project-warehouse

template_candidates = [
    os.path.join(BASE_DIR, "frontend", "templates"),
    os.path.join(os.getcwd(), "frontend", "templates"),
    os.path.join(os.path.dirname(os.getcwd()), "frontend", "templates"),
]
template_dir = next((d for d in template_candidates if os.path.isdir(d)), template_candidates[0])
templates = Jinja2Templates(directory=template_dir)

# Static Directory (Safe for Serverless)
static_candidates = [
    os.path.join(BASE_DIR, "frontend", "static"),
    os.path.join(os.getcwd(), "frontend", "static"),
]
static_dir = next((d for d in static_candidates if os.path.isdir(d)), static_candidates[0])
try:
    os.makedirs(static_dir, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
except Exception as e:
    print("Static files mount warning (harmless on serverless):", e)

# ---------------------------------------------------------------------------
# WebSocket Telemetry Stream Manager
# ---------------------------------------------------------------------------
class TelemetryManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast_gps(self, data: dict):
        for connection in self.active_connections:
            try:
                await connection.send_json(data)
            except Exception:
                pass

telemetry_manager = TelemetryManager()

@app.websocket("/ws/telemetry")
async def websocket_telemetry_endpoint(websocket: WebSocket):
    await telemetry_manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_json()
            await telemetry_manager.broadcast_gps(data)
    except WebSocketDisconnect:
        telemetry_manager.disconnect(websocket)


# ---------------------------------------------------------------------------
# Frontend Page Renderers (Native v0 Design System & Executive Admin)
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
@app.get("/login", response_class=HTMLResponse)
@app.get("/signin", response_class=HTMLResponse)
@app.get("/register", response_class=HTMLResponse)
@app.get("/signup", response_class=HTMLResponse)
def index_page(request: Request):
    return templates.TemplateResponse(request=request, name="v0/home.html", context={"app_name": settings.APP_NAME})

@app.get("/marketplace", response_class=HTMLResponse)
@app.get("/client", response_class=HTMLResponse)
def client_dashboard_page(request: Request):
    return templates.TemplateResponse(request=request, name="client_dashboard.html", context={"app_name": settings.APP_NAME})

@app.get("/owner", response_class=HTMLResponse)
def owner_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="owner_dashboard.html", context={"app_name": settings.APP_NAME})

@app.get("/incharge", response_class=HTMLResponse)
def incharge_page(request: Request):
    return templates.TemplateResponse(request=request, name="incharge_dashboard.html", context={"app_name": settings.APP_NAME})

@app.get("/fleet", response_class=HTMLResponse)
def fleet_page(request: Request):
    return templates.TemplateResponse(request=request, name="fleet_dashboard.html", context={"app_name": settings.APP_NAME})

@app.get("/driver", response_class=HTMLResponse)
def driver_page(request: Request):
    return templates.TemplateResponse(request=request, name="driver_run.html", context={"app_name": settings.APP_NAME})

@app.get("/equipment", response_class=HTMLResponse)
def equipment_page(request: Request):
    return templates.TemplateResponse(request=request, name="equipment_dashboard.html", context={"app_name": settings.APP_NAME})

@app.get("/invoice", response_class=HTMLResponse)
def invoice_page(request: Request):
    return templates.TemplateResponse(request=request, name="v0/invoice.html", context={"app_name": settings.APP_NAME})

@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin_dashboard.html", context={"app_name": settings.APP_NAME})

@app.get("/security", response_class=HTMLResponse)
def security_page(request: Request):
    return templates.TemplateResponse(request=request, name="security_dashboard.html", context={"app_name": settings.APP_NAME})


@app.get("/scan/stock/{qr_hash}", response_class=HTMLResponse)
def stock_qr_scan_page(qr_hash: str, request: Request):
    return templates.TemplateResponse(
        request=request,
        name="stock_qr_scan.html",
        context={"app_name": settings.APP_NAME, "qr_hash": qr_hash},
    )

@app.get("/api/cron/overdue-sweep")
def cron_overdue_sweep(
    authorization: str = Header(default=""),
    x_cron_secret: str = Header(default=""),
    user_agent: str = Header(default=""),
    db: Session = Depends(get_db)
):
    """Scheduled automation endpoint (Vercel Cron / external scheduler) for daily lien & holdover stock checks."""
    if settings.CRON_SECRET:
        provided = x_cron_secret.strip() or authorization.replace("Bearer ", "").strip()
        if provided != settings.CRON_SECRET:
            raise HTTPException(status_code=401, detail="Invalid cron authorization secret.")
    elif os.environ.get("VERCEL") and not user_agent.lower().startswith("vercel-cron"):
        # Without CRON_SECRET only Vercel's own scheduler may trigger the sweep.
        raise HTTPException(status_code=401, detail="Cron sweep is restricted to the Vercel scheduler.")
    from backend.services.finance_service import run_daily_billing
    try:
        billing = run_daily_billing(db)  # creates due rent bills + marks overdue leases (feeds the lien engine)
    except Exception as exc:
        db.rollback()
        billing = {"error": str(exc)[:200]}
    actions = run_overdue_sweep(db)
    from backend.services import commission_limit
    try:
        commission_reminders = commission_limit.daily_reminders(db)
    except Exception as exc:
        db.rollback()
        commission_reminders = {"error": str(exc)[:200]}
    from backend.services.notification_emails import run_daily_email_reminders
    reminders = run_daily_email_reminders(db)
    return {
        "status": "completed",
        "actions_triggered": len(actions),
        "actions": actions,
        "email_reminders": reminders,
        "billing": billing,
        "commission_reminders": commission_reminders,
    }

@app.get("/health")
def health_check():
    db_info = get_db_info()
    db_ok, _db_error = check_db_connection()  # details only in the admin readiness panel
    return {
        "status": "healthy" if db_ok else "degraded",
        "database_connected": db_ok,
        "app": settings.APP_NAME,
        "database": db_info["label"],
        "database_engine": db_info["engine"],
        "is_sqlite_fallback": db_info["is_sqlite"],
        "allow_demo_shortcuts": settings.ALLOW_DEMO_SHORTCUTS,
        "sms_provider": get_sms_provider_mode(),
        "storage_provider": get_storage_status()["provider"],
        "holding_liability": "Rs. 0 (Enforced)",
        "nepal_vat_rate": "13% Statutory IRD Schedule 13"
    }
