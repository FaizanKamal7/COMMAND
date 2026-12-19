import base64
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import config, db, flows

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="Engraving Ops", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def _password_ok(request: Request) -> bool:
    try:
        scheme, token = request.headers.get("authorization", "").split(" ", 1)
        user, password = base64.b64decode(token).decode().split(":", 1)
    except ValueError:
        return False
    return (scheme.lower() == "basic" and secrets.compare_digest(user.encode(), config.APP_USER.encode())
            and secrets.compare_digest(password.encode(), config.APP_PASSWORD.encode()))


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path == "/health":
        return await call_next(request)
    if config.APP_PASSWORD:
        if not _password_ok(request):
            return Response("Sign in", 401, {"WWW-Authenticate": 'Basic realm="Engraving Ops"'})
    elif request.url.hostname not in ("localhost", "127.0.0.1"):
        return Response("Set APP_PASSWORD in .env before you open this app from another address.", 403)
    # Other websites cannot add this header, so they cannot press your buttons.
    if request.method != "GET" and request.headers.get("x-app") != "1":
        return JSONResponse({"detail": "Missing X-App header."}, 403)
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


class StartRun(BaseModel):
    flow: str
    inputs: dict[str, str]


class Decision(BaseModel):
    approve: bool
    edits: dict[str, str] = {}


class Done(BaseModel):
    done: bool


class Product(BaseModel):
    sku: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    name: str = Field(min_length=2, max_length=80)
    keywords: str = ""
    material: str = ""
    description: str = ""
    price: float = Field(gt=0)
    min_price: float = Field(ge=0)
    cost: float = Field(ge=0)
    stock: int = Field(ge=0)
    max_chars: int = Field(ge=1, le=200)
    max_lines: int = Field(ge=1, le=10)
    production_days: int = Field(ge=0)
    shipping_days: str = ""
    supplier: str = ""
    manufacturer_contact: str = ""
    safety_docs: str = ""
    approved_claims: str = ""


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/state")
def state():
    return {"live_ai": bool(config.ANTHROPIC_API_KEY), "flows": flows.FLOWS, "products": db.products(),
            "runs": [{k: r[k] for k in ("id", "flow", "title", "status", "created")} for r in db.list_runs()],
            "waiting": db.list_runs("waiting", 100), "outbox": db.outbox()}


@app.post("/api/runs")
async def start_run(body: StartRun):
    if body.flow not in flows.FLOWS:
        raise HTTPException(404, "Unknown flow.")
    inputs = {}
    for field in flows.FLOWS[body.flow]["inputs"]:
        value = body.inputs.get(field["key"], "").strip()
        if not value:
            raise HTTPException(422, f"Fill in: {field['label']}.")
        inputs[field["key"]] = value[:2000]
    return {"id": flows.start(body.flow, inputs)}


@app.get("/api/runs/{run_id}")
def get_run(run_id: int):
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    return run


@app.post("/api/runs/{run_id}/decision")
async def decision(run_id: int, body: Decision):
    try:
        flows.decide(run_id, body.approve, body.edits)
    except LookupError as err:
        raise HTTPException(404, str(err))
    except ValueError as err:
        raise HTTPException(409, str(err))
    return {"ok": True}


@app.post("/api/products")
def save_product(body: Product):
    db.save_product(body.model_dump())
    return {"ok": True}


@app.post("/api/outbox/{item_id}")
def outbox_done(item_id: int, body: Done):
    db.outbox_done(item_id, body.done)
    return {"ok": True}
