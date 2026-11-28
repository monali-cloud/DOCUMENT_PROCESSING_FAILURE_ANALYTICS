"""Guess which of the user's columns means what (doc id, stage, outcome, error ...)."""
import difflib
import re
import warnings

import pandas as pd

# key: (label shown to the user, help text)
FIELD_INFO = {
    "doc_id": ("Document ID", "Unique ID/name of each document or case. If you don't have one, each row is treated as one document."),
    "doc_type": ("Document type", "Kind of document: invoice, KYC form, claim..."),
    "stage": ("Processing stage / step", "The step the document was in: OCR, validation, approval..."),
    "outcome": ("Outcome / status", "Did this step succeed, fail, or is it still running? (Optional if you have an error column.)"),
    "started_at": ("Start time / date", "When the step started (or when the document arrived)."),
    "ended_at": ("End time / date", "When the step finished."),
    "duration": ("Duration (time taken)", "How long the step took. Not needed if you have start and end times."),
    "error_code": ("Error code", "Short failure code like E_IMG_BLUR."),
    "error_message": ("Error message / reason", "Failure text or reason, e.g. 'signature missing'."),
    "channel": ("Channel / source", "How it arrived: scanned, digital, email, portal..."),
    "service": ("Service / system", "Which system handled it."),
    "retries": ("Retries / attempts", "How many times it was retried."),
}

SYN = {
    "doc_id": ["doc_id", "document_id", "docid", "document_no", "document_number", "id", "file_id", "file", "filename",
               "file_name", "case_id", "case_no", "case_number", "ticket", "ticket_id", "reference", "ref", "ref_no",
               "invoice_no", "application_id", "app_id", "record_id", "batch_id", "uuid", "request_id", "item_id"],
    "doc_type": ["doc_type", "document_type", "type", "form_type", "form", "doc_category", "document_category",
                 "category", "document", "doc_class", "document_class", "kind", "doctype"],
    "stage": ["stage", "step", "processing_stage", "process_stage", "phase", "current_stage", "pipeline_stage",
              "workflow_step", "workflow_stage", "task", "current_step", "activity", "process_step"],
    "outcome": ["outcome", "status", "result", "final_status", "processing_status", "step_status", "stage_status",
                "success", "passed", "is_failed", "failed", "error_flag", "state", "decision"],
    "started_at": ["started_at", "start_time", "start", "start_date", "began", "begin", "timestamp", "time", "created_at",
                   "created", "received_at", "received", "upload_time", "uploaded_at", "submitted_at", "submitted_on",
                   "date", "datetime", "event_time", "ingested_at", "ingestion_time", "created_on", "start_datetime"],
    "ended_at": ["ended_at", "end_time", "end", "completed_at", "completed_on", "finished_at", "completion_time",
                 "end_date", "processed_at", "finish_time", "closed_at", "finished", "completed", "end_datetime"],
    "duration": ["duration", "duration_min", "duration_minutes", "duration_mins", "processing_time", "time_taken",
                 "elapsed", "latency", "tat", "turnaround", "turnaround_time", "duration_sec", "duration_seconds",
                 "processing_time_min", "processing_time_sec", "time_spent", "total_time", "total_time_min"],
    "error_code": ["error_code", "err_code", "failure_code", "error_id", "code", "fail_code", "error", "errorcode"],
    "error_message": ["error_message", "error_msg", "error_description", "error_desc", "failure_reason", "reason",
                      "message", "error_detail", "error_details", "validation_error", "validation_errors", "exception",
                      "failure_message", "remarks", "comments", "error_text", "errors", "fail_reason", "rejection_reason",
                      "log_message", "failure_description", "msg", "description"],
    "channel": ["channel", "source", "mode", "input_type", "scan_type", "origin", "medium", "submission_channel",
                "input_channel", "ingestion_channel", "intake_mode"],
    "service": ["service", "system", "component", "engine", "module", "service_name", "app", "processor", "microservice"],
    "retries": ["retries", "retry_count", "retry", "attempts", "attempt", "num_retries", "no_of_retries", "tries"],
}

FAIL_W = ["fail", "error", "reject", "exception", "abort", "invalid", "declin", "denied", "timeout", "timed out",
          "unsuccess", "not ok", "cancel", "stuck"]
PROG_W = ["progress", "pending", "running", "queue", "waiting", "hold", "review", "started", "open", "processing",
          "submitted", "validating", "active", "inprogress", "ongoing"]
OK_W = ["success", "done", "complete", "pass", "approv", "processed", "finish", "archiv", "accept", "valid", "verified",
        "cleared"]
TRUE_T = ("true", "1", "yes", "y", "t", "1.0")
FALSE_T = ("false", "0", "no", "n", "f", "0.0")


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")


def guess_outcome(v):
    t = str(v).strip().lower()
    if t in ("", "nan", "none", "null"):
        return None
    if t in ("ok", "okay"):
        return "success"
    if t in TRUE_T:
        return "__true__"
    if t in FALSE_T:
        return "__false__"
    if any(w in t for w in FAIL_W):
        return "failed"
    if any(w in t for w in PROG_W):
        return "in_progress"
    if any(w in t for w in OK_W):
        return "success"
    return None


def _name_score(col, syns):
    c = norm(col)
    best = 0.0
    for i, s in enumerate(syns):
        if c == s:
            return 1.0 - 0.001 * i
        if len(s) >= 4 and f"_{s}_" in f"_{c}_":
            best = max(best, 0.75)
        r = difflib.SequenceMatcher(None, c, s).ratio()
        if r >= 0.8:
            best = max(best, 0.7 * r)
    return best


def _frac_numeric(s):
    return pd.to_numeric(s, errors="coerce").notna().mean()


def _frac_date(s):
    if pd.api.types.is_numeric_dtype(s):
        return 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(s.astype(str), errors="coerce", utc=True).notna().mean()


def _content_ok(field, s):
    """0..1: does the column's content look right for this field?"""
    s = s.dropna()
    if s.empty:
        return 0.0
    sample = s.sample(min(len(s), 400), random_state=0)
    nun = s.nunique()
    if field in ("started_at", "ended_at"):
        return _frac_date(sample)
    if field in ("duration", "retries"):
        return _frac_numeric(sample)
    if field == "outcome":
        return 1.0 if nun <= 15 else 0.2
    if field in ("stage", "channel", "service"):
        return 1.0 if nun <= 40 else 0.25
    if field == "doc_type":
        return 1.0 if (nun <= 60 and (len(s) < 20 or nun < len(s) * 0.9)) else 0.3
    return 1.0


def auto_map(df):
    """Return {field: (column or None, confidence 0..1)}."""
    cands = []
    for col in df.columns:
        s = df[col]
        for field, syns in SYN.items():
            base = _name_score(col, syns)
            if field == "outcome" and base < 0.6:  # content-based fallback
                vals = s.dropna().astype(str).str.strip().unique()[:30]
                if 0 < len(vals) <= 15 and sum(guess_outcome(v) is not None for v in vals) / len(vals) >= 0.8:
                    base = 0.6
            if field == "started_at" and base < 0.5 and _frac_date(s.dropna().head(300)) >= 0.9 and not s.dropna().empty:
                base = 0.5
            if base < 0.5:
                continue
            score = base * (0.3 + 0.7 * _content_ok(field, s))
            if score >= 0.4:
                cands.append((score, field, col))
    cands.sort(key=lambda t: -t[0])
    out, used = {f: (None, 0.0) for f in FIELD_INFO}, set()
    for score, field, col in cands:
        if out[field][0] is None and col not in used:
            out[field] = (col, round(score, 2))
            used.add(col)
    return out
