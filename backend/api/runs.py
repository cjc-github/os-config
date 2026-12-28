"""执行计划、运行、SSE 事件、历史、状态与已安装接口。"""

from __future__ import annotations

import json
import queue

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend.config import schema
from backend.config.security import cookie_response, require_auth
from backend.config.settings import HISTORY_LOG_LIMIT, PLAN_TIMEOUT, PLAN_VERBS
from backend.services.catalog import load_catalog
from backend.services.runner import RunJob, _capture_process
from backend.services.system import installed_summary
from backend.api.deps import catalog_index, json_body, validate_request_body

router = APIRouter()


@router.post("/plan")
async def api_plan(request: Request):
    app = request.app
    config = app.state.config
    body = await json_body(request)
    verb, pick, _params, _reset = validate_request_body(app, body)
    _ids, deps = catalog_index(app)
    selected = [schema.normalize_adhoc_id(t)[0] if ":" in t else t for t in pick]
    selected_set = set(selected)
    req_by: dict[str, list[str]] = {}
    for sel in selected:
        for dep in deps.get(sel, []):
            req_by.setdefault(dep, []).append(sel)
    cmd = list(config.engine_cmd or []) + [verb if verb in PLAN_VERBS else "install",
                                           "--dry-run", "--pick", ",".join(pick), "--yes"]
    try:
        logs, events, rc, timed_out = _capture_process(config, cmd, timeout=PLAN_TIMEOUT)
    except OSError as exc:
        raise HTTPException(502, f"setup command failed: {exc}")
    if timed_out:
        logs.append(f"[ERROR] 生成计划超时（{PLAN_TIMEOUT:g}s），进程已终止")
        rc = 1
    items = []
    seen = set()
    for ev in events:
        if ev.get("event") != "item_end":
            continue
        ident = ev.get("id")
        if not isinstance(ident, str) or ident in seen:
            continue
        seen.add(ident)
        items.append({"id": ident, "type": ev.get("type", ""), "selected": ident in selected_set,
                      "required_by": req_by.get(ident, []), "status": ev.get("status", ""),
                      "rc": ev.get("rc", rc)})
    return cookie_response(JSONResponse({"items": items, "logs": logs, "exit": rc}), request)


@router.post("/run")
async def api_run(request: Request):
    app = request.app
    body = await json_body(request)
    verb, pick, params, reset = validate_request_body(app, body)
    if verb == "remove" and body.get("confirm") is not True:
        raise HTTPException(400, "remove requires confirm")
    job = RunJob(app, verb=verb, pick=pick, params=params, reset_params=reset,
                 keep_going=bool(body.get("keep_going")), verify_after=bool(body.get("verify_after")),
                 dry_run=bool(body.get("dry_run")), force=bool(body.get("force")),
                 confirm=body.get("confirm") is True)
    try:
        started = job.start()
    except schema.ValidationError as exc:
        raise HTTPException(400, str(exc))
    except OSError as exc:
        raise HTTPException(500, str(exc))
    if not started:
        raise HTTPException(409, "another run is in progress")
    return cookie_response(JSONResponse({"run_id": job.run_id}, status_code=202), request)


@router.get("/events")
def api_events(request: Request, run_id: str | None = None, after: int | None = None):
    app = request.app
    config = app.state.config
    if run_id is not None:
        if not schema.safe_run_id(run_id):
            raise HTTPException(400, "invalid run id")
        run_dir = config.state_dir / "ui" / "runs" / run_id
        if not run_dir.is_dir():
            raise HTTPException(404, "run not found")
    header_after = request.headers.get("Last-Event-ID")
    raw_after = header_after if header_after is not None else after
    try:
        after_id = int(raw_after) if raw_after is not None else None
    except (TypeError, ValueError):
        after_id = None
    subscriber, backlog = app.state.event_bus.subscribe()

    def frame(item):
        eid, name, data = item
        return f"id: {eid}\nevent: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    def gen():
        last_id = 0
        try:
            for item in backlog:
                if after_id is not None and item[0] <= after_id:
                    continue
                if run_id is not None and item[2].get("run_id") != run_id:
                    continue
                yield frame(item)
                last_id = item[0]
                if run_id is not None and item[1] == "done":
                    return
            if run_id is not None:
                meta_path = config.state_dir / "ui" / "runs" / run_id / "meta.json"
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    meta = None
                if isinstance(meta, dict) and meta.get("finished"):
                    yield f"id: {last_id}\nevent: done\ndata: {json.dumps({'run_id': run_id, 'rc': meta.get('rc'), 'verify_rc': meta.get('verify_rc')})}\n\n"
                    return
            while True:
                try:
                    item = subscriber.get(timeout=15)
                except queue.Empty:
                    yield ": heartbeat\n\n"
                    continue
                if run_id is not None and item[2].get("run_id") != run_id:
                    continue
                yield frame(item)
                if run_id is not None and item[1] == "done":
                    return
        finally:
            app.state.event_bus.unsubscribe(subscriber)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "Connection": "close"})


@router.head("/events")
def api_events_head(_=Depends(require_auth)):
    raise HTTPException(405, "HEAD is not supported")


@router.get("/history")
def api_history_list(request: Request):
    config = request.app.state.config
    runs_dir = config.state_dir / "ui" / "runs"
    try:
        candidates = sorted(runs_dir.iterdir())
    except OSError:
        candidates = []
    runs = []
    for rd in candidates:
        if not rd.is_dir() or not schema.safe_run_id(rd.name):
            continue
        try:
            meta = json.loads((rd / "meta.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(meta, dict):
            continue
        pick = meta.get("pick") if isinstance(meta.get("pick"), list) else []
        runs.append({"run_id": meta.get("run_id") or rd.name, "verb": meta.get("verb", ""),
                     "started": meta.get("started", ""), "finished": meta.get("finished", ""),
                     "rc": meta.get("rc"), "ok": meta.get("ok", 0),
                     "skipped": meta.get("skipped", 0), "failed": meta.get("failed", 0),
                     "pick": [p for p in pick if isinstance(p, str)][:50]})
    runs.sort(key=lambda x: str(x.get("started") or ""), reverse=True)
    return JSONResponse(runs)


@router.get("/history/{run_id}")
def api_history(run_id: str, request: Request):
    config = request.app.state.config
    if not schema.safe_run_id(run_id):
        raise HTTPException(400, "invalid run id")
    rd = config.state_dir / "ui" / "runs" / run_id
    try:
        meta = json.loads((rd / "meta.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise HTTPException(404, "run not found")
    events = []
    try:
        lines = (rd / "events.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        line = line.strip()
        if line:
            try:
                ev = json.loads(line)
                if isinstance(ev, dict):
                    events.append(ev)
            except json.JSONDecodeError:
                pass
    try:
        raw = (rd / "run.log").read_bytes()
        log = raw[-HISTORY_LOG_LIMIT:].decode("utf-8", errors="replace")
    except OSError:
        log = ""
    return JSONResponse({"run_id": run_id, "meta": meta, "events": events, "log": log})


@router.get("/installed")
def api_installed(request: Request):
    config = request.app.state.config
    catalog = load_catalog(request.app)
    return JSONResponse(installed_summary(config.state_dir, catalog))


@router.get("/status")
def api_status(request: Request, pick: str = ""):
    app = request.app
    config = app.state.config
    tokens = [p.strip() for p in pick.split(",") if p.strip()]
    try:
        ids, _ = catalog_index(app)
        pick_tokens = schema.validate_pick(tokens, ids)
    except schema.ValidationError as exc:
        raise HTTPException(400, str(exc))
    cmd = list(config.engine_cmd or []) + ["verify", "--pick", ",".join(pick_tokens), "--keep-going", "--yes"]
    if not app.state.run_lock.acquire(blocking=False):
        raise HTTPException(409, "已有任务在运行，无法检查状态")
    try:
        try:
            logs, events, rc, timed_out = _capture_process(config, cmd, timeout=120)
        except OSError as exc:
            raise HTTPException(502, f"setup command failed: {exc}")
        if timed_out:
            raise HTTPException(504, "verify timed out after 120s")
        items = [{"id": ev.get("id"), "phase": ev.get("phase", "verify"),
                  "status": ev.get("status", ""), "rc": ev.get("rc", rc)}
                 for ev in events if ev.get("event") == "item_end" and isinstance(ev.get("id"), str)]
        return JSONResponse({"items": items, "logs": logs, "exit": rc})
    finally:
        app.state.run_lock.release()
