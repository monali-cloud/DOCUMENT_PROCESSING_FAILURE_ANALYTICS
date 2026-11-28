"""Turn ANY user table into one standard events table (one row = one document at one step)."""
import warnings

import numpy as np
import pandas as pd

from mapper import guess_outcome

DEFAULT_CRIT = {"KYC Form": 1.0, "Claim Form": 0.9, "Contract": 0.8, "Invoice": 0.7, "ID Proof": 0.6, "Receipt": 0.3}
STAGE_KEYWORDS = ["intake", "ingest", "upload", "receiv", "submit", "scan", "ocr", "read", "classif", "identif",
                  "extract", "captur", "pars", "valid", "verif", "check", "review", "approv", "sign", "archiv",
                  "stor", "complet", "clos", "final"]
BLANKS = ["", "nan", "none", "null", "n/a", "na", "-"]


def default_outcome_map(col, series):
    """Table of every distinct value in the outcome column + our guess of what it means."""
    vc = series.dropna().astype(str).str.strip().value_counts().head(200)
    flip = any(w in str(col).lower() for w in ("fail", "error", "reject"))
    rows = []
    for v, c in vc.items():
        g = guess_outcome(v)
        if g == "__true__":
            g = "failed" if flip else "success"
        elif g == "__false__":
            g = "success" if flip else "failed"
        rows.append((v, int(c), g or "in_progress"))
    return pd.DataFrame(rows, columns=["value", "count", "meaning"])


def _to_dt(s, dayfirst):
    if s is None:
        return None
    if pd.api.types.is_numeric_dtype(s):
        med = s.dropna().median() if s.notna().any() else 0
        if med > 1e11:
            return pd.to_datetime(s, unit="ms", errors="coerce")
        if med > 1e8:
            return pd.to_datetime(s, unit="s", errors="coerce")
        return pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out = pd.to_datetime(s, errors="coerce", dayfirst=dayfirst, utc=True)
    return out.dt.tz_localize(None)


def guess_dayfirst(series):
    """True if reading dates day-first parses clearly more of them (e.g. 31/12/2026)."""
    if series is None or pd.api.types.is_numeric_dtype(series):
        return False
    smp = series.dropna().astype(str).head(300)
    if smp.empty:
        return False
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        a = pd.to_datetime(smp, errors="coerce", dayfirst=False, utc=True).notna().mean()
        b = pd.to_datetime(smp, errors="coerce", dayfirst=True, utc=True).notna().mean()
    return bool(b > a + 0.1)


def standardize(df, mp, omap, dayfirst=False, dur_unit="minutes"):
    """mp: {field: column or None}. omap: {raw outcome value: success|failed|in_progress}."""
    n, idx = len(df), df.index

    def get(k):
        c = mp.get(k)
        return df[c] if c and c in df.columns else None

    ev = pd.DataFrame(index=idx)
    s = get("doc_id")
    ev["doc_id"] = s.astype(str).str.strip() if s is not None else [f"ROW-{i + 1}" for i in range(n)]
    bad = ev.doc_id.str.lower().isin(BLANKS)
    ev.loc[bad, "doc_id"] = [f"ROW-{i + 1}" for i in np.where(bad)[0]]
    for key, default in (("doc_type", "All documents"), ("stage", "Process"), ("channel", "Unknown"), ("service", "Unknown")):
        s = get(key)
        if s is None:
            ev[key] = default
        else:
            t = s.astype(str).str.strip()
            ev[key] = t.where(~t.str.lower().isin(BLANKS), default)

    # ---- times
    st, en, dur = _to_dt(get("started_at"), dayfirst), _to_dt(get("ended_at"), dayfirst), get("duration")
    nat = pd.Series(pd.NaT, index=idx, dtype="datetime64[ns]")
    st = st if st is not None else nat.copy()
    en = en if en is not None else nat.copy()
    if dur is not None:
        mult = {"seconds": 1 / 60, "minutes": 1, "hours": 60, "days": 1440}[dur_unit]
        dm = pd.to_numeric(dur, errors="coerce") * mult
    else:
        dm = pd.Series(np.nan, index=idx)
    calc = (en - st).dt.total_seconds() / 60
    dm = dm.fillna(calc.where(calc >= 0))
    delta = pd.to_timedelta(dm, unit="m")
    st = st.fillna(en - delta)
    en = en.fillna(st + delta)
    ev["started_at"], ev["ended_at"], ev["duration_min"] = st, en, dm
    ev["ingested_at"] = ev.groupby("doc_id")["started_at"].transform("min")

    # ---- errors
    for k in ("error_code", "error_message"):
        s = get(k)
        if s is None:
            ev[k] = None
        else:
            t = s.astype(str).str.strip()
            ev[k] = t.where(~t.str.lower().isin(BLANKS), None)
    has_err = ev.error_code.notna() | ev.error_message.notna()

    # ---- outcome
    oc = get("outcome")
    if oc is not None:
        raw = oc.astype(str).str.strip()
        mapped = raw.map(lambda v: omap.get(v, "in_progress"))
        blank = raw.str.lower().isin(BLANKS)
        mapped = mapped.where(~blank, np.where(has_err, "failed", "in_progress"))
        ev["outcome"] = mapped
    else:
        ev["outcome"] = np.where(has_err, "failed", "success")

    rt = get("retries")
    ev["retries"] = pd.to_numeric(rt, errors="coerce").fillna(0) if rt is not None else 0
    ev["_ord"] = np.arange(n)

    # ---- facts about the data
    started_col = mp.get("started_at")
    bad_dates = 0.0
    if started_col and started_col in df.columns and df[started_col].notna().any():
        bad_dates = float(ev.started_at.isna().mean())
    meta = dict(
        has_time=bool(ev.started_at.notna().mean() > 0.5),
        has_duration=bool(ev.duration_min.notna().mean() > 0.3),
        rows_per_doc=n / max(ev.doc_id.nunique(), 1),
        bad_date_share=bad_dates,
        n_rows=n, n_docs=int(ev.doc_id.nunique()),
    )
    return ev, meta


def infer_stage_order(ev):
    stages = list(dict.fromkeys(ev.stage))
    if len(stages) <= 1:
        return stages
    e = ev.sort_values(["doc_id", "started_at", "_ord"], na_position="last", kind="stable")
    pos = e.groupby("doc_id").cumcount()
    mean_pos = pos.groupby(e.stage).mean()

    def kw(s):
        low = s.lower()
        for i, k in enumerate(STAGE_KEYWORDS):
            if k in low:
                return i
        return None

    ks = {s: kw(s) for s in stages}
    if all(v is not None for v in ks.values()) and len(set(ks.values())) > 1:
        return sorted(stages, key=lambda s: (ks[s], mean_pos.get(s, 0)))
    return sorted(stages, key=lambda s: (mean_pos.get(s, 0), stages.index(s)))


def default_cfg(ev, meta, order=None):
    order = order or infer_stage_order(ev)
    med = ev.groupby("stage").duration_min.median()
    sla = {s: (float(max(1, round(2 * med[s]))) if (s in med.index and pd.notna(med[s])) else 30.0) for s in order}
    crit = {t: DEFAULT_CRIT.get(t, 0.5) for t in sorted(ev.doc_type.unique())}
    t0, t1 = ev.started_at.min(), max(ev.ended_at.max(), ev.started_at.max())
    span_h = float((t1 - t0).total_seconds() / 3600) if meta["has_time"] and pd.notna(t0) else 720.0
    return dict(stage_order=order, final_stages=[order[-1]] if order else [], sla=sla, crit=crit,
                success_is_done=bool(meta["rows_per_doc"] <= 1.2),
                has_time=meta["has_time"], has_duration=meta["has_duration"], span_h=max(span_h, 24.0))
