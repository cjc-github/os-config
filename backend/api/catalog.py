"""catalog 与初始状态接口。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.config import schema
from backend.config.security import cookie_response
from backend.services.catalog import catalog_with_custom, custom_profile_entries, load_catalog
from backend.services.system import sudo_available
from backend.api.deps import selection_from_state

router = APIRouter()


@router.get("/catalog")
def api_catalog(request: Request):
    return cookie_response(JSONResponse(catalog_with_custom(request.app)), request)


@router.get("/state")
def api_state(request: Request):
    app = request.app
    config = app.state.config
    try:
        catalog = load_catalog(app)
    except HTTPException:
        catalog = {"catalog": [], "profiles": []}
    selection = selection_from_state(config.state_dir, catalog)
    merged = {}
    merged.update(schema.read_env_file(config.config_dir / "versions.env"))
    merged.update(schema.read_env_file(config.config_dir / "user.env"))
    merged.update(schema.read_env_file(config.config_dir / "ui.env"))
    secrets_present = {k: k in merged for k, spec in schema.PARAM_SPECS.items() if spec["secret"]}
    params = {k: v for k, v in merged.items() if not schema.PARAM_SPECS[k]["secret"]}
    defaults = {k: v for k, v in schema.read_env_file(config.config_dir / "versions.env").items()
                if not schema.PARAM_SPECS[k]["secret"]}
    defaults.update({k: v for k, v in schema.read_env_file(config.config_dir / "user.env").items()
                     if not schema.PARAM_SPECS[k]["secret"]})
    job = app.state.current_job
    running = bool(getattr(job, "running", True)) if job else False
    current = {"run_id": getattr(job, "run_id", None), "verb": getattr(job, "verb", None),
               "pick": list(getattr(job, "pick", []) or [])} if job else None
    payload = {
        "selection": selection, "params": params, "defaults": defaults,
        "secrets": secrets_present, "profiles": [*catalog.get("profiles", []), *custom_profile_entries(config)],
        "running": running, "current": current, "sudo": sudo_available(),
    }
    return cookie_response(JSONResponse(payload), request)
