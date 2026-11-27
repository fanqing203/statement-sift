# -*- coding: utf-8 -*-
"""Local web server for Statement Sift (金融数据分析助手).

Binds to 127.0.0.1 only. API keys arrive per-request in POST bodies, are held
in memory just long enough to call the chosen provider, and are never written
to disk or logs. The AI flag walkthrough runs as a server-side job that
survives a page refresh: the frontend re-attaches via GET /api/jobs.
"""
from __future__ import annotations

import json
import mimetypes
import threading
import traceback
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs

import provider
from domain import ai as ai_module
from domain import brief as brief_module
from domain.clean import build_table
from domain.crosscheck import run_crosschecks
from domain.dupont import decompose
from domain.evidence import build_evidence
from domain.report import build_report
from domain.ingest import FIELDS, IngestError
from domain.model import merged_config
from domain.ratios import by_family, compute_ratios
from domain.redflags import evaluate_flags
from domain.trends import common_size, trend_block

VERSION = "0.1.0"
ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
FIXTURES = ROOT / "fixtures"
MAX_BODY = 25 * 1024 * 1024
MAX_CONCURRENT_JOBS = 2   # a job may issue N sequential 90s provider calls
MAX_JOBS_KEPT = 30        # finished job history retained for the UI

STATE_LOCK = threading.Lock()
DATASETS: Dict[str, Dict[str, Any]] = {}
JOBS: Dict[str, Dict[str, Any]] = {}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.hint = hint


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _as_dict(value: Any, field: str) -> Dict[str, Any]:
    """Coerce an optional JSON object field; reject truthy non-objects so a
    string can never reach code that calls .get() / .items()."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ApiError(400, "bad_type",
                       "%s must be an object, got %s." % (field, type(value).__name__),
                       "")
    return value


def _log_internal() -> str:
    """Log the full stack server-side and return a short ref for the client.
    The exception text itself never crosses the wire (it can carry paths)."""
    ref = uuid.uuid4().hex[:8]
    print("[%s] internal error (ref: %s)" % (_now(), ref))
    traceback.print_exc()
    return ref


def _internal_payload(ref: str) -> Dict[str, Any]:
    return {"error": {"code": "internal",
                      "message": "internal error (ref: %s)" % ref,
                      "hint": ""}}


def _dataset(dataset_id: Any) -> Dict[str, Any]:
    with STATE_LOCK:
        ds = DATASETS.get(str(dataset_id or ""))
    if ds is None:
        raise ApiError(404, "dataset_missing", "Dataset not found (server may "
                       "have restarted).", "Re-import the file or reload a sample.")
    return ds


def fixture_manifest() -> List[Dict[str, Any]]:
    path = FIXTURES / "index.json"
    if not path.exists():
        return []
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ApiError(500, "fixture_manifest_broken",
                       "fixtures/index.json is unreadable or not valid JSON: %s"
                       % type(exc).__name__,
                       "Restore the bundled fixtures/index.json and reload.")
    if not isinstance(manifest, list):
        raise ApiError(500, "fixture_manifest_broken",
                       "fixtures/index.json must be a JSON list.",
                       "Restore the bundled fixtures/index.json and reload.")
    return manifest


def load_fixture(fixture_id: str) -> Dict[str, Any]:
    for entry in fixture_manifest():
        if entry["id"] == fixture_id:
            return entry
    raise ApiError(404, "fixture_missing", "No bundled sample '%s'." % fixture_id,
                   "GET /api/fixtures lists available samples.")


def _analyze(ds: Dict[str, Any]) -> None:
    """(Re)compute everything downstream of the cleaned table."""
    table = ds["table"]
    cfg = ds["config"]
    ds["ratios"] = compute_ratios(table, cfg)
    ds["ratio_families"] = by_family(ds["ratios"])
    ds["dupont"] = decompose(table, cfg)
    ds["trends"] = trend_block(table)
    ds["common"] = common_size(table)
    ds["flags"] = [f.to_dict() for f in evaluate_flags(table, cfg)]


# ------------------------------------------------------------------ handlers
def handle_ingest(body: Dict[str, Any]) -> Dict[str, Any]:
    fixture_id = body.get("fixture")
    synthetic = False
    if fixture_id:
        entry = load_fixture(str(fixture_id))
        content = (FIXTURES / entry["file"]).read_text(encoding="utf-8")
        name = entry["name"]
        synthetic = bool(entry.get("synthetic"))
    else:
        content = str(body.get("content") or "")
        name = str(body.get("name") or "pasted table")[:80]
        if len(content) > MAX_BODY:
            raise ApiError(413, "too_large", "File exceeds the 25MB limit.",
                           "Trim the export to the statement rows.")
    user_map = body.get("user_map") if isinstance(body.get("user_map"), dict) else None
    cfg = merged_config(_as_dict(body.get("config"), "config"))
    try:
        table, report = build_table(content, str(body.get("preset") or "auto"),
                                    user_map, cfg)
    except IngestError as exc:
        raise ApiError(422, exc.code, str(exc), exc.hint)
    if not table.periods:
        raise ApiError(422, "no_periods", "No period rows survived cleaning.",
                       "The report lists what was dropped; a period column "
                       "(2023 / 2023年报 / 2023Q3) is required.")
    dataset_id = uuid.uuid4().hex[:12]
    ds = {"id": dataset_id, "name": name, "content": content,
          "table": table, "report": report, "config": cfg,
          "synthetic": synthetic, "created": _now(),
          "ai_summary": None, "flag_explanations": []}
    _analyze(ds)
    with STATE_LOCK:
        DATASETS[dataset_id] = ds
        if len(DATASETS) > 10:
            oldest = sorted(DATASETS.values(), key=lambda d: d["created"])[0]
            if oldest["id"] != dataset_id:
                del DATASETS[oldest["id"]]
    return {"dataset_id": dataset_id, "name": name,
            "clean_report": report.to_dict(),
            "table": table.to_dict(),
            "fields_present": table.fields_present(),
            "field_labels": {k: {"en": v["en"], "zh": v["zh"]}
                             for k, v in FIELDS.items()},
            "synthetic": synthetic}


def handle_remap(body: Dict[str, Any]) -> Dict[str, Any]:
    """Re-ingest the stored content with a user-adjusted column mapping.

    A remap without an explicit config must keep the cleaning settings the
    dataset was imported with; silently falling back to defaults would make
    the same data produce different conclusions.
    """
    ds = _dataset(body.get("dataset_id"))
    config = body.get("config") or ds["config"]
    result = handle_ingest({"content": ds["content"], "name": ds["name"],
                            "user_map": body.get("user_map"),
                            "preset": body.get("preset") or "auto",
                            "config": config})
    result["config"] = merged_config(_as_dict(config, "config"))
    return result


def handle_ratios(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    return {"families": ds["ratio_families"],
            "periods": ds["table"].period_labels}


def handle_dupont(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    return ds["dupont"]


def handle_trends(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    return {"trends": ds["trends"], "common_size": ds["common"],
            "periods": ds["table"].period_labels}


def handle_flags(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    flags = ds["flags"]
    return {"flags": flags,
            "triggered": sum(1 for f in flags if f["triggered"]),
            "not_evaluable": sum(1 for f in flags
                                 if f["confidence"] == "not-evaluable")}


def handle_validate(body: Dict[str, Any]) -> Dict[str, Any]:
    return provider.validate_key(
        _as_dict(body.get("provider_config"), "provider_config"))


def _bundle(ds: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": ds["name"], "quality": ds["report"].to_dict(),
            "ratios": ds["ratio_families"], "dupont": ds["dupont"],
            "flags": ds["flags"]}


def handle_interpret(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    try:
        result = ai_module.interpret(
            _as_dict(body.get("provider_config"), "provider_config"), _bundle(ds))
    except provider.ProviderError as exc:
        raise ApiError(502, exc.code, str(exc), exc.hint)
    with STATE_LOCK:
        ds["ai_summary"] = result["text"]
    return result


def _run_flags_job(job_id: str, config: Dict[str, Any],
                   ds: Dict[str, Any]) -> None:
    job = JOBS.get(job_id)
    if job is None:  # evicted from JOBS before the thread got scheduled
        return
    try:
        targets = [f for f in ds["flags"]
                   if f["confidence"] != "not-evaluable"]
        with STATE_LOCK:
            job.update(total=len(targets), status="running", updated=_now())
            # The previous run's explanations are only discarded once this
            # job actually starts — never at POST time, where a rejected
            # request would still have wiped them.
            ds["flag_explanations"] = []
            ds["flag_job_id"] = job_id
        if not targets:
            with STATE_LOCK:
                job.update(status="done", message="No evaluable flags.",
                           updated=_now())
            return
        done = 0
        for flag in targets:
            if job.get("cancel"):
                with STATE_LOCK:
                    job.update(status="cancelled", updated=_now(),
                               message="Cancelled after %d of %d flags."
                                       % (done, len(targets)))
                return
            row = ai_module.explain_flag(config, flag)
            with STATE_LOCK:
                if job.get("cancel"):  # cancelled while the provider call ran
                    job.update(status="cancelled", updated=_now(),
                               message="Cancelled after %d of %d flags."
                                       % (done, len(targets)))
                    return
                usage = row.pop("usage", None)
                if usage:
                    job["usage"]["prompt_tokens"] += usage.get("prompt_tokens", 0)
                    job["usage"]["completion_tokens"] += usage.get("completion_tokens", 0)
                    job["usage"]["calls"] += 1
                job.setdefault("results", []).append(row)
                ds.setdefault("flag_explanations", []).append(row)
                done += 1
                job.update(progress=done, updated=_now())
        with STATE_LOCK:
            job.update(status="done", updated=_now(),
                       message="Explained %d flag(s)." % done)
    except provider.ProviderError as exc:
        with STATE_LOCK:
            job.update(status="error", updated=_now(), message=str(exc),
                       error={"code": exc.code, "message": str(exc),
                              "hint": exc.hint})
    except Exception:  # defensive: job threads must never die silently
        ref = _log_internal()
        with STATE_LOCK:
            job.update(status="error", updated=_now(),
                       message="internal error (ref: %s)" % ref,
                       error={"code": "internal",
                              "message": "internal error (ref: %s)" % ref,
                              "hint": ""})


def _trim_jobs_locked() -> None:
    """Drop the least recently touched jobs beyond MAX_JOBS_KEPT. A job that
    still holds a slot is cancelled, never deleted out from under its thread."""
    overflow = len(JOBS) - MAX_JOBS_KEPT
    if overflow <= 0:
        return
    ordered = sorted(JOBS.values(),
                     key=lambda j: (j.get("updated") or j.get("created") or "",
                                    j.get("created") or ""))
    for job in ordered[:overflow]:
        if job.get("status") in ("running", "queued"):
            job["cancel"] = True
            job.update(status="cancelled", updated=_now(),
                       message="Cancelled: job history limit reached.")
        else:
            JOBS.pop(job["id"], None)


def handle_ai_flags(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    config = _as_dict(body.get("provider_config"), "provider_config")
    try:
        resolved = provider.resolve_config(config)
    except provider.ProviderError as exc:
        raise ApiError(400, exc.code, str(exc), exc.hint)
    job_id = uuid.uuid4().hex[:10]
    job = {"id": job_id, "kind": "flag_walkthrough", "status": "queued",
           "progress": 0, "total": None, "created": _now(), "updated": _now(),
           "dataset_id": ds["id"], "provider_name": resolved["provider"],
           "message": "", "cancel": False, "results": [],
           "usage": {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}}
    with STATE_LOCK:
        # One walkthrough per dataset at a time: a second one would clear the
        # first one's explanations and pay the provider twice over.
        for existing in JOBS.values():
            if (existing.get("dataset_id") == ds["id"]
                    and existing.get("status") in ("running", "queued")):
                raise ApiError(409, "job_in_progress",
                               "An AI flag job is already running for this "
                               "dataset.",
                               "Wait for it to finish or cancel it, then retry.")
        active = sum(1 for j in JOBS.values()
                     if j.get("status") in ("running", "queued"))
        if active >= MAX_CONCURRENT_JOBS:
            raise ApiError(429, "too_many_jobs",
                           "At most %d AI jobs may run at once."
                           % MAX_CONCURRENT_JOBS,
                           "Wait for a running job to finish, then retry.")
        JOBS[job_id] = job
        _trim_jobs_locked()
    thread = threading.Thread(target=_run_flags_job,
                              args=(job_id, config, ds), daemon=True)
    thread.start()
    return {"job_id": job_id}


def handle_get_dataset(dataset_id: str) -> Dict[str, Any]:
    """Read-only recovery for a page refresh: rebuild the frontend state."""
    with STATE_LOCK:
        ds = DATASETS.get(dataset_id)
    if ds is None:
        raise ApiError(404, "dataset_gone", "Dataset no longer in memory "
                       "(it may have been evicted by newer imports, or the "
                       "server restarted).", "Re-import the file or reload a sample.")
    return {"dataset_id": ds["id"], "name": ds["name"],
            "clean_report": ds["report"].to_dict(),
            "table": ds["table"].to_dict(),
            "fields_present": ds["table"].fields_present(),
            "field_labels": {k: {"en": v["en"], "zh": v["zh"]}
                             for k, v in FIELDS.items()},
            "synthetic": bool(ds.get("synthetic")),
            "ai_summary": ds.get("ai_summary"),
            "flag_explanations": ds.get("flag_explanations") or []}


def handle_export(body: Dict[str, Any]) -> Dict[str, Any]:
    ds = _dataset(body.get("dataset_id"))
    return brief_module.build_record(
        name=ds["name"], quality=ds["report"].to_dict(),
        ratio_families=ds["ratio_families"], dupont=ds["dupont"],
        trends=ds["trends"], common=ds["common"], flags=ds["flags"],
        ai_summary=ds.get("ai_summary"),
        flag_explanations=ds.get("flag_explanations") or None,
        generated_at=_now(), synthetic_fixture=bool(ds.get("synthetic")))


POST_ROUTES = {
    "/api/ingest": handle_ingest,
    "/api/remap": handle_remap,
    "/api/ratios": handle_ratios,
    "/api/dupont": handle_dupont,
    "/api/trends": handle_trends,
    "/api/flags": handle_flags,
    "/api/provider/validate": handle_validate,
    "/api/ai/interpret": handle_interpret,
    "/api/ai/flags": handle_ai_flags,
    "/api/export/record": handle_export,
}


def _job_public(job: Dict[str, Any], with_results: bool = False) -> Dict[str, Any]:
    out = {key: job[key] for key in ("id", "kind", "status", "progress", "total",
                                     "created", "updated", "dataset_id",
                                     "provider_name", "message", "usage")}
    if with_results:
        out["results"] = job.get("results", [])
        out["error"] = job.get("error")
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "StatementSift/" + VERSION
    timeout = 30  # socket read timeout; a stalled client must not hold a thread

    def log_message(self, fmt, *args):  # keep logs free of bodies and queries
        print("[%s] %s %s" % (_now(), self.command, self.path.split("?")[0]))

    def _check_host(self) -> bool:
        """Refuse requests whose Host is not this machine (DNS rebinding)."""
        raw = (self.headers.get("Host") or "").strip().lower()
        if raw.startswith("["):  # bracketed IPv6 literal, e.g. [::1]:8162
            host = raw[1:].split("]", 1)[0]
        else:
            host = raw.split(":")[0]
        if host in {"127.0.0.1", "localhost", "::1", ""}:
            return True
        self._send_json({"error": {"code": "forbidden_host",
                                   "message": "Host not allowed"}}, 403)
        return False

    def _check_origin(self) -> bool:
        """Refuse cross-origin browser requests aimed at the local API."""
        origin = (self.headers.get("Origin") or "").strip().lower()
        if not origin:
            return True
        port = self.server.server_address[1]
        allowed = {"http://127.0.0.1:%d" % port,
                   "http://localhost:%d" % port,
                   "http://[::1]:%d" % port}
        if origin in allowed:
            return True
        self._send_json({"error": {"code": "forbidden_origin",
                                   "message": "Origin not allowed"}}, 403)
        return False

    def _send_json(self, payload: Any, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_error_json(self, exc: ApiError) -> None:
        self._send_json({"error": {"code": exc.code, "message": str(exc),
                                   "hint": exc.hint}}, exc.status)

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if not (self._check_host() and self._check_origin()):
                return
            if path == "/api/health":
                return self._send_json({"ok": True, "version": VERSION,
                                        "product": "statement-sift"})
            if path == "/api/fixtures":
                return self._send_json({"fixtures": [
                    {k: v for k, v in entry.items() if k != "file"}
                    for entry in fixture_manifest()]})
            if path.startswith("/api/datasets/"):
                dataset_id = path.split("/")[3]
                return self._send_json(handle_get_dataset(dataset_id))
            if path == "/api/crosscheck":
                query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path
                                 else "")
                dataset_id = str((query.get("dataset_id") or [""])[0])
                with STATE_LOCK:
                    ds = DATASETS.get(dataset_id)
                if ds is None:
                    raise ApiError(404, "dataset_gone", "Dataset no longer in "
                                   "memory (it may have been evicted by newer "
                                   "imports, or the server restarted).",
                                   "Re-import the file or reload a sample.")
                return self._send_json(run_crosschecks(
                    ds["table"], ds.get("report"), ds.get("config")))
            if path in ("/api/evidence", "/api/report"):
                query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path
                                 else "")
                dataset_id = str((query.get("dataset_id") or [""])[0])
                with STATE_LOCK:
                    ds = DATASETS.get(dataset_id)
                if ds is None:
                    raise ApiError(404, "dataset_gone", "Dataset no longer in "
                                   "memory (it may have been evicted by newer "
                                   "imports, or the server restarted).",
                                   "Re-import the file or reload a sample.")
                evidence = build_evidence(ds["table"], ds.get("report"),
                                          ds.get("config"))
                if path == "/api/evidence":
                    return self._send_json(evidence)
                markdown = build_report(evidence, ds["table"], ds.get("report"),
                                        ds.get("config"))
                return self._send_json({"markdown": markdown})
            if path == "/api/jobs":
                with STATE_LOCK:
                    jobs = [_job_public(j) for j in
                            sorted(JOBS.values(), key=lambda j: j["created"],
                                   reverse=True)]
                return self._send_json({"jobs": jobs})
            if path.startswith("/api/jobs/"):
                job_id = path.split("/")[3]
                with STATE_LOCK:
                    job = JOBS.get(job_id)
                if job is None:
                    raise ApiError(404, "job_missing", "Job not found (server "
                                   "restart clears jobs).", "Start a new run.")
                return self._send_json(_job_public(job, with_results=True))
            return self._serve_static(path)
        except ApiError as exc:
            self._send_error_json(exc)
        except (BrokenPipeError, ConnectionAbortedError):
            pass
        except Exception:  # defensive top-level guard: never drop the socket
            ref = _log_internal()
            try:
                self._send_json(_internal_payload(ref), 500)
            except (BrokenPipeError, ConnectionAbortedError):
                pass

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            if not (self._check_host() and self._check_origin()):
                return
            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = path.split("/")[3]
                with STATE_LOCK:
                    job = JOBS.get(job_id)
                    if job is None:
                        raise ApiError(404, "job_missing", "Job not found.", "")
                    job["cancel"] = True
                return self._send_json({"ok": True})
            handler = POST_ROUTES.get(path)
            if handler is None:
                raise ApiError(404, "not_found", "No route %s." % path, "")
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length or 0)
            except (TypeError, ValueError):
                raise ApiError(400, "bad_length",
                               "Content-Length is not a number.", "")
            if length < 0 or length > MAX_BODY:
                raise ApiError(400, "bad_length",
                               "Content-Length must be 0..%d." % MAX_BODY, "")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8", "replace") or "{}")
            except json.JSONDecodeError:
                raise ApiError(400, "bad_json", "Request body is not valid JSON.", "")
            if not isinstance(body, dict):
                raise ApiError(400, "bad_json", "Request body must be an object.", "")
            self._send_json(handler(body))
        except ApiError as exc:
            self._send_error_json(exc)
        except (BrokenPipeError, ConnectionAbortedError):
            pass
        except Exception:  # defensive top-level guard: never drop the socket
            ref = _log_internal()
            try:
                self._send_json(_internal_payload(ref), 500)
            except (BrokenPipeError, ConnectionAbortedError):
                pass

    def _serve_static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            target = WEB / "index.html"
        else:
            candidate = (WEB / path.lstrip("/")).resolve()
            if WEB.resolve() not in candidate.parents and candidate != WEB.resolve():
                raise ApiError(403, "forbidden", "Path escapes web root.", "")
            target = candidate
        if not target.is_file():
            raise ApiError(404, "not_found", "%s not found." % path, "")
        content = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def build_server(host: str = "127.0.0.1", port: int = 8162) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    server = build_server()
    print("Statement Sift v%s" % VERSION)
    print("Serving on http://127.0.0.1:8162  (Ctrl+C to stop)")
    print("Keys are request-scoped and never persisted or logged.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
