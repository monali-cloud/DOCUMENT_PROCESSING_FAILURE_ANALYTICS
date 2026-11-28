"""Analytics core: error normalization, KPIs, stage delays, prioritized exception queue.
Works on the standard table produced by prep.py, whatever the user's original columns were."""
import difflib
import re
from collections import Counter

import numpy as np
import pandas as pd

# (category, severity 1-5, regex over "<code> <message>" in lowercase). First match wins.
RULES = [
    ("Timeout / Service Unavailable", 4, r"time[\s_-]?out|timed out|\b50[234]\b|unavailable|connection|network|unreachable|overload|rate limit|\b429\b"),
    ("Access / Authentication", 4, r"auth|unauthori|permission|denied|forbidden|credential|token|login|\b40[13]\b"),
    ("Duplicate Document", 2, r"dup|already exist|already processed|\b409\b"),
    ("Corrupt / Unreadable File", 3, r"corrupt|damaged|password|encrypt|cannot open|can't open|malformed|truncated|invalid file|zero[\s_-]?byte|empty file"),
    ("Poor Image Quality", 3, r"blur|skew|unreadable|handwriting|illegible|low confidence scan|e_img|ocr[-_]10|low (image )?quality|resolution|faded|noise|rotated|cut off|blank page|dark"),
    ("Low Classification Confidence", 2, r"cls|classif|unknown doc|unrecogni|unknown type|doc type"),
    ("Signature / Stamp Issue", 3, r"signature|stamp|seal|unsigned|val_sig"),
    ("Data Mismatch", 4, r"mismatch|does not match|doesn't match|inconsisten|discrepan|differs|not matching|conflict"),
    ("Missing Required Field", 4, r"missing|required|empty|mandatory|not provided|null|blank|incomplete|absent|not found"),
    ("Policy / Compliance Rejection", 4, r"policy|complian|fraud|sanction|blacklist|watchlist|threshold|limit exceeded|not eligible|ineligible|rejected by"),
    ("Format / Schema Error", 2, r"format|schema|invalid|date|unsupported|file type|too large|file size|exceed|\b4(13|22)\b|_fmt|pars(e|ing)|regex"),
    ("System / Internal Error", 4, r"internal|server error|exception|crash|memory|disk|\b500\b|unexpected|bug|null pointer|stack"),
]
SEVERITY = {c: s for c, s, _ in RULES}
FUZZY = {"timeout": "Timeout / Service Unavailable", "unavailable": "Timeout / Service Unavailable",
         "unauthorized": "Access / Authentication", "permission": "Access / Authentication",
         "duplicate": "Duplicate Document", "corrupted": "Corrupt / Unreadable File",
         "blurry": "Poor Image Quality", "illegible": "Poor Image Quality",
         "signature": "Signature / Stamp Issue", "mismatch": "Data Mismatch",
         "missing": "Missing Required Field", "mandatory": "Missing Required Field",
         "incomplete": "Missing Required Field", "format": "Format / Schema Error", "schema": "Format / Schema Error"}
ACTIONS = {
    "Timeout / Service Unavailable": "Check service health, then auto-retry with backoff",
    "Access / Authentication": "Refresh credentials / token or fix permissions, then reprocess",
    "Duplicate Document": "Confirm duplicate and close, or merge with original",
    "Corrupt / Unreadable File": "Ask submitter for a fresh copy of the file",
    "Poor Image Quality": "Request rescan from submitter or run enhancement + re-OCR",
    "Low Classification Confidence": "Route to manual classification",
    "Signature / Stamp Issue": "Return to submitter for signed copy",
    "Data Mismatch": "Manual cross-check against source of truth",
    "Missing Required Field": "Request missing data from submitter / manual entry",
    "Policy / Compliance Rejection": "Send to compliance / risk reviewer",
    "Format / Schema Error": "Fix format or convert file, then reprocess",
    "System / Internal Error": "Raise with engineering, then reprocess",
    "Stuck / SLA Breach": "Investigate worker/queue; restart the stage or reassign",
}
DEFAULT_ACTION = "Review manually, then add a rule in 'Custom error rules' so it is grouped next time"


def parse_custom_rules(text):
    """Lines like:  blur, skew = Poor Image Quality | 3   ->  [(regex, category, severity)]"""
    rules, warns = [], []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            warns.append(f"Ignored (needs '='): {line}")
            continue
        left, right = line.split("=", 1)
        cat, sev = right, 3
        if "|" in right:
            cat, s = right.rsplit("|", 1)
            try:
                sev = int(s.strip())
            except ValueError:
                warns.append(f"Bad severity in: {line}")
        keys = [k.strip().lower() for k in left.split(",") if k.strip()]
        if keys and cat.strip():
            rules.append(("|".join(re.escape(k) for k in keys), cat.strip(), min(max(sev, 1), 5)))
    return rules, warns


def categorize(code, msg, custom=()):
    text = f"{code or ''} {msg or ''}".lower().strip()
    for pat, cat, sev in custom:
        if re.search(pat, text):
            return cat, sev, True
    for cat, sev, pat in RULES:
        if re.search(pat, text):
            return cat, sev, True
    for w in re.findall(r"[a-z]{4,}", text):
        m = difflib.get_close_matches(w, list(FUZZY), n=1, cutoff=0.8)
        if m:
            return FUZZY[m[0]], SEVERITY[FUZZY[m[0]]], True
    return None, 3, False


def _template(code, msg):
    t = (msg or code or "").lower()
    t = re.sub(r"\d+", "#", t)
    t = re.sub(r"[^a-z# ]+", " ", t)
    return " ".join(t.split()[:5])


def normalize_errors(ev, custom=()):
    """Add error_category + severity to failed rows. Unknown messages are grouped by their wording."""
    ev = ev.copy()
    failed = ev["outcome"].eq("failed")
    codes, msgs = ev["error_code"].fillna(""), ev["error_message"].fillna("")
    keys = list(zip(codes[failed], msgs[failed]))
    lut = {k: categorize(k[0], k[1], custom) for k in set(keys)}
    tmpl_count = Counter(_template(*k) for k in keys if not lut[k][2])
    top = {t for t, _ in tmpl_count.most_common(8) if t}
    for k, (cat, sev, ok) in list(lut.items()):
        if ok:
            continue
        t = _template(*k)
        if not t:
            lut[k] = ("Unknown error", 3, False)
        elif t in top:
            lut[k] = (f"Other: {t}", 3, False)
        else:
            lut[k] = ("Other (rare)", 3, False)
    allkeys = list(zip(codes, msgs))
    ev["error_category"] = [lut[k][0] if f else None for k, f in zip(allkeys, failed)]
    ev["severity"] = [lut[k][1] if f else np.nan for k, f in zip(allkeys, failed)]
    return ev


# ---------------------------------------------------------------- documents + KPIs
def build_doc_table(ev, cfg):
    ev = ev.sort_values(["doc_id", "started_at", "_ord"], na_position="last", kind="stable")
    g = ev.groupby("doc_id", sort=False)
    last = g.tail(1).set_index("doc_id")
    docs = last[["doc_type", "channel", "ingested_at", "stage", "service", "outcome", "error_code",
                 "error_message", "error_category", "severity", "started_at", "ended_at"]].copy()
    docs["retries"] = g["retries"].sum()
    done = last.outcome.eq("success") & (last.stage.isin(cfg["final_stages"]) | bool(cfg["success_is_done"]))
    docs["status"] = np.select([last.outcome.eq("failed"), done], ["Failed", "Completed"], "In Progress")
    wall = (last.ended_at - last.ingested_at).dt.total_seconds() / 60
    dsum = g["duration_min"].sum(min_count=1)
    cyc = wall.where(wall >= 0).fillna(dsum)
    docs["cycle_min"] = cyc.where(docs.status.eq("Completed"))
    return docs.reset_index()


def kpis(docs):
    n = len(docs)
    f = int((docs.status == "Failed").sum())
    c = int((docs.status == "Completed").sum())
    return dict(total=n, failed=f, completed=c, in_progress=n - f - c,
                failure_rate=f / n * 100 if n else 0.0, completion_rate=c / n * 100 if n else 0.0,
                finished_failure_rate=f / (f + c) * 100 if (f + c) else 0.0,
                median_cycle=docs.cycle_min.median())


def pareto(docs):
    f = docs[docs.status == "Failed"]
    p = f.groupby("error_category").size().sort_values(ascending=False).rename("failed_docs").reset_index()
    if p.empty:
        return p.assign(share=[], cum_share=[])
    p["share"] = p.failed_docs / p.failed_docs.sum() * 100
    p["cum_share"] = p.share.cumsum()
    return p


def rate_by(docs, col):
    g = docs.groupby(col).agg(total=("doc_id", "size"),
                              failed=("status", lambda s: (s == "Failed").sum()),
                              completed=("status", lambda s: (s == "Completed").sum())).reset_index()
    g["failure_rate"] = g.failed / g.total * 100
    g["completion_rate"] = g.completed / g.total * 100
    return g


def daily_trend(docs):
    d = docs[(docs.status != "In Progress") & docs.ingested_at.notna()].copy()
    if d.empty:
        return pd.DataFrame(columns=["day", "total", "failed", "failure_rate"])
    d["day"] = d.ingested_at.dt.floor("D")
    g = d.groupby("day").agg(total=("doc_id", "size"), failed=("status", lambda s: (s == "Failed").sum())).reset_index()
    g["failure_rate"] = g.failed / g.total * 100
    return g


# ---------------------------------------------------------------- stage delays
def stage_stats(ev, cfg):
    order = list(cfg["stage_order"]) + [s for s in ev.stage.unique() if s not in cfg["stage_order"]]
    fin = ev[ev.outcome.isin(["success", "failed"])].copy()
    if fin.empty:
        return pd.DataFrame()
    fin["is_fail"] = fin.outcome.eq("failed")
    base = fin.groupby("stage").agg(attempts=("doc_id", "size"), failures=("is_fail", "sum"))
    base["fail_rate"] = base.failures / base.attempts * 100
    d = fin[fin.duration_min.notna()].copy()
    cols = ["mean_min", "median_min", "p90_min", "p95_min", "breach_pct", "excess_hours", "sla_min"]
    if d.empty:
        for c in cols:
            base[c] = np.nan
    else:
        d["sla"] = d.stage.map(cfg["sla"]).fillna(30.0)
        d["breach"] = d.duration_min > d.sla
        d["excess_h"] = (d.duration_min - d.sla).clip(lower=0) / 60
        dur = d.groupby("stage").agg(
            mean_min=("duration_min", "mean"), median_min=("duration_min", "median"),
            p90_min=("duration_min", lambda s: s.quantile(.9)), p95_min=("duration_min", lambda s: s.quantile(.95)),
            breach_pct=("breach", "mean"), excess_hours=("excess_h", "sum"), sla_min=("sla", "first"))
        dur["breach_pct"] *= 100
        base = base.join(dur)
    return base.reindex([s for s in order if s in base.index]).reset_index()


def funnel(ev, cfg):
    c = ev.groupby("stage").doc_id.nunique()
    order = [s for s in cfg["stage_order"] if s in c.index] + [s for s in c.index if s not in cfg["stage_order"]]
    return c.reindex(order).reset_index(name="docs")


def stage_category_matrix(docs, cfg):
    f = docs[docs.status == "Failed"]
    m = f.pivot_table(index="stage", columns="error_category", values="doc_id", aggfunc="count", fill_value=0)
    return m.reindex([s for s in cfg["stage_order"] if s in m.index] + [s for s in m.index if s not in cfg["stage_order"]])


# ---------------------------------------------------------------- exception queue
def exception_queue(docs, as_of, cfg):
    """Score = 100 * (0.30 severity + 0.25 doc importance + 0.25 age + 0.10 retries + 0.10 how common the cause is).
    Priority bands: P1 = top 15% of scores, P2 = next 25%, P3 = next 30%, P4 = the rest."""
    d = docs[docs.status != "Completed"].copy()
    if d.empty:
        return d
    if cfg["has_time"] and pd.notna(as_of):
        et = d.ended_at.where(d.status.eq("Failed") & d.ended_at.notna(), d.started_at)
        d["age_h"] = (as_of - et).dt.total_seconds() / 3600
    else:
        d["age_h"] = np.nan
    d["sla"] = d.stage.map(cfg["sla"]).fillna(30.0)
    stuck = d.status.eq("In Progress") & d.age_h.notna() & (d.age_h * 60 > d.sla)
    d = d[d.status.eq("Failed") | stuck].copy()
    if d.empty:
        return d
    is_stuck = d.status.eq("In Progress")
    d.loc[is_stuck, "error_category"] = "Stuck / SLA Breach"
    d.loc[is_stuck, "severity"] = 4
    sev = d.severity.fillna(3) / 5
    crit = d.doc_type.map(cfg["crit"]).fillna(0.5)
    span = max(cfg.get("span_h", 720.0), 24.0)
    age = pd.Series(np.where(is_stuck, d.age_h * 60 / (d.sla * 6), d.age_h / span), index=d.index).astype(float)
    age = age.fillna(0).clip(0, 1)
    retry = (d.retries / 3).clip(0, 1)
    cnt = d.error_category.map(d.error_category.value_counts())
    freq = cnt / cnt.max()
    d["score"] = (100 * (0.30 * sev + 0.25 * crit + 0.25 * age + 0.10 * retry + 0.10 * freq)).round(1)
    pct = d.score.rank(pct=True, method="max")
    pr = np.select([pct > 0.85, pct > 0.60, pct > 0.30], ["P1 Critical", "P2 High", "P3 Medium"], "P4 Low")
    d["priority"] = pd.Categorical(pr, categories=["P4 Low", "P3 Medium", "P2 High", "P1 Critical"], ordered=True)
    d["issue"] = d.error_category.fillna("Unknown error")
    d["action"] = d.issue.map(ACTIONS).fillna(DEFAULT_ACTION)
    d["age_h"] = d.age_h.round(1)
    d = d.sort_values("score", ascending=False).reset_index(drop=True)
    d.insert(0, "rank", d.index + 1)
    return d[["rank", "doc_id", "priority", "score", "doc_type", "channel", "stage", "status", "issue",
              "error_code", "age_h", "retries", "action"]]
