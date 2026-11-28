import hashlib

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import core
import datagen
import loader
import mapper
import prep

st.set_page_config(page_title="DocFlow · Failure Analytics", page_icon="📄", layout="wide")

INDIGO, RED, GREEN, AMBER, SLATE, PINK = "#6366F1", "#EF4444", "#10B981", "#F59E0B", "#64748B", "#EC4899"
NONE = "— not in my file —"

st.markdown("""
<style>
.block-container{padding-top:1.2rem;max-width:1400px}
.hero{background:linear-gradient(120deg,#4338CA,#7C3AED 55%,#EC4899);padding:24px 30px;border-radius:20px;color:#fff;margin-bottom:16px}
.hero h1{margin:0;font-size:1.7rem;color:#fff}
.hero p{margin:6px 0 0;opacity:.93;font-size:.97rem}
.kpi{background:rgba(128,128,128,.08);border:1px solid rgba(128,128,128,.22);border-left:6px solid var(--c);
     border-radius:14px;padding:14px 18px;height:100%}
.kpi .l{font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;opacity:.7}
.kpi .v{font-size:1.85rem;font-weight:700;line-height:1.25}
.kpi .s{font-size:.78rem;opacity:.65}
.say{background:rgba(99,102,241,.09);border-left:4px solid #6366F1;border-radius:8px;padding:9px 14px;margin:4px 0 18px;font-size:.93rem}
.find{background:rgba(16,185,129,.09);border:1px solid rgba(16,185,129,.35);border-radius:14px;padding:12px 20px;margin:14px 0}
.find b.t{font-size:1rem}
.find li{margin:3px 0}
.sec{font-size:1.05rem;font-weight:700;margin:6px 0 0}
.chip{display:inline-block;background:rgba(99,102,241,.15);border-radius:999px;padding:2px 12px;margin:2px 3px;font-size:.82rem}
</style>
""", unsafe_allow_html=True)


def kpi(label, value, sub="", color=INDIGO):
    return (f'<div class="kpi" style="--c:{color}"><div class="l">{label}</div>'
            f'<div class="v">{value}</div><div class="s">{sub}</div></div>')


def say(text):
    st.markdown(f'<div class="say">💬 {text}</div>', unsafe_allow_html=True)


def fmt_min(m):
    if pd.isna(m):
        return "–"
    return f"{m:.0f} min" if m < 120 else (f"{m / 60:.1f} h" if m < 2880 else f"{m / 1440:.1f} days")


def style(fig, h=380):
    fig.update_layout(height=h, margin=dict(l=10, r=10, t=45, b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", legend=dict(orientation="h", y=-0.22))
    return fig


@st.cache_data(show_spinner="Generating demo data…")
def load_demo(n, seed):
    return datagen.generate(n, seed)


@st.cache_data(show_spinner="Reading file…")
def read_upload(name, data, sheet):
    return loader.read_table(name, data, sheet)


# ============================================================ Sidebar: data source
st.sidebar.title("📄 DocFlow")
st.sidebar.caption("Document processing failure analytics")
source = st.sidebar.radio("Where is your data?", ["Demo data", "Upload my file"])
raw, src_label = None, ""
if source == "Demo data":
    n = st.sidebar.slider("How many fake documents", 500, 10000, 3000, 500)
    seed = st.sidebar.number_input("Random seed (same number = same fake data)", 0, 9999, 42)
    raw = load_demo(n, int(seed))
    src_label = f"Demo data (seed {int(seed)}, {n:,} docs)"
else:
    up = st.sidebar.file_uploader("CSV, Excel, JSON or TXT file", type=loader.SUPPORTED)
    st.sidebar.caption("Any column names are fine. You'll tell the app what each column means in Step 1.")
    if up is not None:
        data = up.getvalue()
        sheets = loader.sheet_names(up.name, data)
        sheet = st.sidebar.selectbox("Excel sheet", sheets) if len(sheets) > 1 else (sheets[0] if sheets else None)
        try:
            raw = read_upload(up.name, data, sheet)
            src_label = f"Uploaded file: {up.name}" + (f" (sheet {sheet})" if sheet else "")
        except Exception as e:
            st.error(f"Could not read this file: {e}")
            st.stop()

st.markdown('<div class="hero"><h1>Document Processing Failure Analytics</h1>'
            '<p>Where documents fail, why they fail, how long each step takes, and what to fix first.</p></div>',
            unsafe_allow_html=True)

if raw is None or raw.empty:
    st.info("👈 Pick **Demo data**, or upload your own file in the sidebar.")
    st.markdown("**The app accepts:** CSV · TSV · TXT · Excel (.xlsx/.xls) · JSON — with any column names. "
                "Try the sample files in the `test_datasets` folder.")
    st.stop()

sig = hashlib.md5(f"{src_label}|{raw.shape}|{list(raw.columns)}".encode()).hexdigest()[:8]
cols = list(raw.columns)

# ============================================================ Step 1: column mapping
guess = mapper.auto_map(raw)
with st.expander("⚙️ Step 1 · Tell the app what your columns mean (auto-detected — fix if wrong)",
                 expanded=(source != "Demo data")):
    st.caption("The app guessed which of your columns is the document ID, stage, outcome, error text and so on. "
               "Change any box that is wrong. Columns you don't have can stay on “not in my file”.")
    mp, grid = {}, st.columns(3)
    for i, (key, (label, hint)) in enumerate(mapper.FIELD_INFO.items()):
        g_col, g_score = guess.get(key, (None, 0))
        opts = [NONE] + cols
        sel = grid[i % 3].selectbox(label, opts, index=opts.index(g_col) if g_col in cols else 0,
                                    key=f"map_{key}_{sig}", help=hint)
        mp[key] = None if sel == NONE else sel
        if sel != NONE and sel == g_col:
            grid[i % 3].caption(f"✅ auto-detected ({g_score:.0%} sure)")

    if not (mp["outcome"] or mp["error_code"] or mp["error_message"]):
        st.error("The app needs at least one of: **Outcome/status**, **Error code** or **Error message**, "
                 "otherwise it can't tell which documents failed.")
        st.stop()

    c1, c2 = st.columns(2)
    df_guess = prep.guess_dayfirst(raw[mp["started_at"]]) if mp["started_at"] else False
    dayfirst = c1.checkbox("Dates are written day-first (31/12/2026)", value=df_guess, key=f"df_{sig}")
    dur_unit = c2.selectbox("Duration column is in", ["minutes", "seconds", "hours", "days"],
                            key=f"du_{sig}") if mp["duration"] else "minutes"

    omap = {}
    if mp["outcome"]:
        st.markdown("**What does each value in your outcome column mean?**")
        base_map = prep.default_outcome_map(mp["outcome"], raw[mp["outcome"]])
        edited = st.data_editor(
            base_map, key=f"omap_{sig}_{mp['outcome']}", hide_index=True, disabled=["value", "count"],
            column_config={"meaning": st.column_config.SelectboxColumn(
                "Meaning", options=["success", "failed", "in_progress"], required=True)})
        omap = dict(zip(edited["value"].astype(str), edited["meaning"]))
    else:
        st.info("No outcome column: a row with an error code/message is treated as **failed**, otherwise **success**.")

ev, meta = prep.standardize(raw, mp, omap, dayfirst, dur_unit)
if meta["bad_date_share"] > 0.2:
    st.warning(f"{meta['bad_date_share']:.0%} of the start dates could not be read. If your dates look like "
               "31/12/2026, tick “Dates are written day-first” in Step 1.")

# ============================================================ Step 2: stages, SLAs, importance, custom rules
cfg0 = prep.default_cfg(ev, meta)
with st.expander("⚙️ Step 2 · Steps, time limits, document importance, custom error rules (optional)"):
    order0 = cfg0["stage_order"]
    if len(order0) > 1:
        sel = st.multiselect("Order of the processing steps (first → last)", order0, default=order0, key=f"ord_{sig}")
        order = sel + [s for s in order0 if s not in sel]
        final = st.multiselect("Which step(s) mean the document is **completed**?", order,
                               default=[order[-1]], key=f"fin_{sig}")
    else:
        order, final = order0, order0
        st.caption("Your data has one step only, so every successful document counts as completed.")
    done_all = st.checkbox("Count every 'success' as completed (my data is one row per document)",
                           value=cfg0["success_is_done"], key=f"sid_{sig}")
    a, b = st.columns(2)
    with a:
        st.markdown("**Time limit (SLA) per step, in minutes**")
        sla_df = pd.DataFrame({"stage": order, "sla_min": [cfg0["sla"].get(s, 30.0) for s in order]})
        sla_ed = st.data_editor(sla_df, hide_index=True, disabled=["stage"], key=f"sla_{sig}_{'|'.join(order)}")
        st.caption("Default = 2 × the typical time of that step. Change it to your real business limit.")
    with b:
        st.markdown("**How important is each document type? (0 = low, 1 = very high)**")
        cr_df = pd.DataFrame({"doc_type": list(cfg0["crit"]), "importance": list(cfg0["crit"].values())})
        cr_ed = st.data_editor(cr_df, hide_index=True, disabled=["doc_type"], key=f"crit_{sig}",
                               column_config={"importance": st.column_config.NumberColumn(min_value=0.0, max_value=1.0, step=0.1)})
    st.markdown("**Custom error rules** — teach the app your own wording. One per line: `keyword, keyword = Category | severity(1-5)`")
    rules_txt = st.text_area("Custom rules", key=f"rules_{sig}", height=90, label_visibility="collapsed",
                             placeholder="stamp paper, notary = Legal Formalities | 3\npan invalid = Identity Check Failed | 4")
    custom, rule_warns = core.parse_custom_rules(rules_txt)
    for w in rule_warns:
        st.warning(w)

cfg = dict(cfg0)
cfg.update(stage_order=order, final_stages=final or order[-1:], success_is_done=bool(done_all),
           sla=dict(zip(sla_ed["stage"], sla_ed["sla_min"].astype(float))),
           crit=dict(zip(cr_ed["doc_type"], cr_ed["importance"].astype(float))))

ev_all = core.normalize_errors(ev, custom)
as_of = max(ev_all.ended_at.max(), ev_all.started_at.max()) if cfg["has_time"] else pd.Timestamp.now()

# ============================================================ Sidebar filters
st.sidebar.markdown("---")
st.sidebar.markdown("**Filters**")
types = st.sidebar.multiselect("Document type", sorted(ev_all.doc_type.unique()), default=sorted(ev_all.doc_type.unique()))
chans = st.sidebar.multiselect("Channel", sorted(ev_all.channel.unique()), default=sorted(ev_all.channel.unique()))
mask = ev_all.doc_type.isin(types) & ev_all.channel.isin(chans)
if cfg["has_time"]:
    dmin, dmax = ev_all.ingested_at.min().date(), ev_all.ingested_at.max().date()
    rng = st.sidebar.date_input("Ingested between", (dmin, dmax), min_value=dmin, max_value=dmax)
    if isinstance(rng, tuple) and len(rng) == 2:
        mask &= (ev_all.ingested_at.dt.date >= rng[0]) & (ev_all.ingested_at.dt.date <= rng[1])
ev = ev_all[mask]
if ev.empty:
    st.warning("No data for the selected filters.")
    st.stop()

docs = core.build_doc_table(ev, cfg)
K = core.kpis(docs)
par = core.pareto(docs)
stg = core.stage_stats(ev, cfg)
queue = core.exception_queue(docs, as_of, cfg)
multi_stage = ev.stage.nunique() > 1
has_dur = cfg["has_duration"] and not stg.empty and stg.excess_hours.notna().any()

st.success(f"**Data in use → {src_label}** · {meta['n_docs']:,} documents · {meta['n_rows']:,} rows · "
           f"{ev.doc_type.nunique()} document type(s) · {ev.stage.nunique()} step(s)", icon="✅")

# ============================================================ KPI cards
c = st.columns(5)
c[0].markdown(kpi("Documents", f"{K['total']:,}", f"{K['in_progress']:,} still in progress"), unsafe_allow_html=True)
c[1].markdown(kpi("Completion rate", f"{K['completion_rate']:.1f}%", f"{K['completed']:,} completed", GREEN), unsafe_allow_html=True)
c[2].markdown(kpi("Failure rate", f"{K['failure_rate']:.1f}%", f"{K['failed']:,} documents failed", RED), unsafe_allow_html=True)
c[3].markdown(kpi("Typical total time", fmt_min(K["median_cycle"]), "start → completed (median)", AMBER), unsafe_allow_html=True)
p1 = int((queue.priority == "P1 Critical").sum()) if not queue.empty else 0
c[4].markdown(kpi("Needs a human", f"{len(queue):,}", f"{p1:,} are P1 critical", PINK), unsafe_allow_html=True)

# ============================================================ Key findings (auto-written)
find = []
if not par.empty:
    top = par.iloc[0]
    k = int((par.cum_share < 80).sum()) + 1
    find.append(f"The biggest cause of failure is <b>{top.error_category}</b> ({top.share:.0f}% of all failures). "
                f"Just <b>{min(k, len(par))}</b> cause(s) explain about 80% of the failures.")
if multi_stage and not stg.empty:
    w = stg.sort_values("fail_rate", ascending=False).iloc[0]
    find.append(f"Documents fail most at the <b>{w.stage}</b> step ({w.fail_rate:.1f}% of attempts fail there).")
if has_dur:
    s = stg.sort_values("excess_hours", ascending=False).iloc[0]
    if s.excess_hours > 0:
        find.append(f"<b>{s.stage}</b> is the slowest problem step: it wastes about <b>{s.excess_hours:,.0f} hours</b> beyond its time limit.")
if docs.doc_type.nunique() > 1:
    r = core.rate_by(docs, "doc_type").sort_values("failure_rate", ascending=False).iloc[0]
    find.append(f"<b>{r.doc_type}</b> documents fail the most ({r.failure_rate:.0f}%).")
if not queue.empty:
    find.append(f"<b>{len(queue):,}</b> documents need a human; start with the <b>{p1:,}</b> P1 items in the Exception queue tab.")
if find:
    st.markdown('<div class="find"><b class="t">🔎 What this data is telling us</b><ul>' +
                "".join(f"<li>{f}</li>" for f in find) + "</ul></div>", unsafe_allow_html=True)

tabs = st.tabs(["📊 Overview", "🎯 Root causes", "⏱️ Stage delays", "🚨 Exception queue", "🧹 Error cleanup", "📘 Guide"])

# ============================================================ Overview
with tabs[0]:
    a, b = st.columns([1, 2])
    with a:
        s = docs.status.value_counts().reset_index()
        s.columns = ["status", "docs"]
        fig = px.pie(s, names="status", values="docs", hole=.62, color="status",
                     color_discrete_map={"Completed": GREEN, "Failed": RED, "In Progress": AMBER},
                     title="What happened to the documents")
        st.plotly_chart(style(fig, 340), width="stretch")
        say(f"Out of every 100 documents, about <b>{K['completion_rate']:.0f}</b> finished and <b>{K['failure_rate']:.0f}</b> failed.")
    with b:
        tr = core.daily_trend(docs)
        if cfg["has_time"] and len(tr) > 1:
            fig = go.Figure()
            fig.add_bar(x=tr.day, y=tr.total, name="Documents finished", marker_color="rgba(99,102,241,.35)")
            fig.add_scatter(x=tr.day, y=tr.failure_rate, name="Failure rate %", yaxis="y2", mode="lines+markers",
                            line=dict(color=RED, width=2.5))
            fig.update_layout(title="Each day: how many documents, and what % failed",
                              yaxis2=dict(overlaying="y", side="right", ticksuffix="%", showgrid=False))
            st.plotly_chart(style(fig, 340), width="stretch")
            big = tr[tr.total >= max(5, tr.total.median() * 0.5)]
            if not big.empty:
                wd = big.sort_values("failure_rate", ascending=False).iloc[0]
                say(f"Bars = how busy the day was. Red line = % that failed. A sudden jump means something broke. "
                    f"Worst day: <b>{wd.day:%d %b}</b> ({wd.failure_rate:.0f}% failed).")
        else:
            st.info("Your data has no usable dates, so the day-by-day trend is skipped.")

    cols_ = st.columns(3)
    r = core.rate_by(docs, "doc_type").sort_values("failure_rate")
    if len(r) > 1:
        fig = px.bar(r, x="failure_rate", y="doc_type", orientation="h", text=r.failure_rate.map("{:.1f}%".format),
                     title="Failure rate by document type", color_discrete_sequence=[RED])
        cols_[0].plotly_chart(style(fig, 330), width="stretch")
        cols_[0].markdown(f'<div class="say">💬 <b>{r.iloc[-1].doc_type}</b> fails most ({r.iloc[-1].failure_rate:.0f}%).</div>', unsafe_allow_html=True)
    r = core.rate_by(docs, "channel").sort_values("failure_rate")
    if len(r) > 1:
        fig = px.bar(r, x="failure_rate", y="channel", orientation="h", text=r.failure_rate.map("{:.1f}%".format),
                     title="Failure rate by channel", color_discrete_sequence=[RED])
        cols_[1].plotly_chart(style(fig, 330), width="stretch")
        cols_[1].markdown(f'<div class="say">💬 <b>{r.iloc[-1].channel}</b> documents fail more.</div>', unsafe_allow_html=True)
    if multi_stage:
        fn = core.funnel(ev, cfg)
        fig = go.Figure(go.Funnel(y=fn.stage, x=fn.docs, marker=dict(color=INDIGO), textinfo="value+percent initial"))
        fig.update_layout(title="How many documents reach each step")
        cols_[2].plotly_chart(style(fig, 330), width="stretch")
        drops = fn.docs.diff().fillna(0)
        if len(fn) > 1 and drops.min() < 0:
            i = int(drops.idxmin())
            cols_[2].markdown(f'<div class="say">💬 Biggest drop-off just before <b>{fn.stage[i]}</b> ({int(-drops[i]):,} documents lost).</div>', unsafe_allow_html=True)

# ============================================================ Root causes
with tabs[1]:
    if par.empty:
        st.success("No failures in the selected data.")
    else:
        fig = go.Figure()
        fig.add_bar(x=par.error_category, y=par.failed_docs, marker_color=INDIGO, name="Failed documents")
        fig.add_scatter(x=par.error_category, y=par.cum_share, yaxis="y2", mode="lines+markers",
                        line=dict(color=RED, width=2.5), name="Running total %")
        fig.update_layout(title="Why documents fail — biggest cause first (Pareto chart)",
                          yaxis2=dict(overlaying="y", side="right", range=[0, 105], ticksuffix="%", showgrid=False))
        st.plotly_chart(style(fig, 420), width="stretch")
        k = int((par.cum_share < 80).sum()) + 1
        say(f"Bars = how many documents failed for that reason. Red line = running total. "
            f"<b>{par.iloc[0].error_category}</b> is #1 ({par.iloc[0].share:.0f}%); the first <b>{min(k, len(par))}</b> cause(s) "
            f"already make up ~80% of all failures — <b>fix these first</b>.")
        if multi_stage:
            m = core.stage_category_matrix(docs, cfg)
            fig = px.imshow(m, text_auto=True, aspect="auto", color_continuous_scale="Purples",
                            title="Which step does each problem happen in?")
            st.plotly_chart(style(fig, 400), width="stretch")
            stk = m.stack()
            if not stk.empty:
                (stg_n, cat_n), val = stk.idxmax(), stk.max()
                say(f"Darker box = more failures. The single biggest hotspot: <b>{cat_n}</b> at the <b>{stg_n}</b> step ({int(val)} documents).")
        show = par.copy()
        show["share"], show["cum_share"] = show.share.round(1), show.cum_share.round(1)
        st.dataframe(show.rename(columns={"error_category": "Category", "failed_docs": "Failed docs",
                                          "share": "Share %", "cum_share": "Running total %"}),
                     width="stretch", hide_index=True)

# ============================================================ Stage delays
with tabs[2]:
    if not multi_stage and not has_dur:
        st.info("Your data has no step names or durations, so there is nothing to show about delays. "
                "Add a Stage column and Start/End times (or a Duration column) to unlock this tab.")
    if not stg.empty and multi_stage:
        fig = px.bar(stg, x="stage", y="fail_rate", title="How often does each step fail? (%)",
                     color_discrete_sequence=[RED], text=stg.fail_rate.map("{:.1f}%".format))
        st.plotly_chart(style(fig, 340), width="stretch")
        w = stg.sort_values("fail_rate", ascending=False).iloc[0]
        say(f"<b>{w.stage}</b> is where documents fail most often ({w.fail_rate:.1f}% of attempts).")
    if has_dur:
        fig = go.Figure()
        fig.add_bar(x=stg.stage, y=stg.median_min, name="Typical (median)", marker_color=INDIGO)
        fig.add_bar(x=stg.stage, y=stg.p90_min, name="Slow cases (P90)", marker_color="#A78BFA")
        fig.add_scatter(x=stg.stage, y=stg.sla_min, name="Time limit (SLA)", mode="markers",
                        marker=dict(symbol="line-ew", size=26, line=dict(width=3, color=RED)))
        fig.update_layout(barmode="group", yaxis_type="log", title="Time taken per step vs its time limit (minutes, log scale)")
        st.plotly_chart(style(fig, 400), width="stretch")
        say("The red mark is the time limit. If a bar is <b>above the red mark</b>, that step is too slow. "
            "<b>P90</b> means “9 out of 10 documents were faster than this”, so it shows the slow cases.")
        fig = px.bar(stg, x="stage", y="excess_hours", title="Total hours wasted beyond the time limit",
                     color_discrete_sequence=[AMBER])
        st.plotly_chart(style(fig, 340), width="stretch")
        s = stg.sort_values("excess_hours", ascending=False).iloc[0]
        say(f"<b>{s.stage}</b> wastes the most time: about <b>{s.excess_hours:,.0f} hours</b> beyond its limit. "
            "Speeding this step up gives the biggest time saving.")
        t = stg[["stage", "attempts", "failures", "fail_rate", "mean_min", "median_min", "p90_min", "p95_min",
                 "sla_min", "breach_pct", "excess_hours"]].round(1)
        st.dataframe(t, width="stretch", hide_index=True, column_config={
            "fail_rate": "Fail %", "mean_min": "Average (min)", "median_min": "Typical (min)", "p90_min": "P90 (min)",
            "p95_min": "P95 (min)", "sla_min": "Limit (min)", "excess_hours": "Wasted (h)",
            "breach_pct": st.column_config.ProgressColumn("Over limit %", min_value=0, max_value=100, format="%.1f")})
    elif multi_stage:
        st.info("No durations found (no start/end times or duration column), so delay charts are skipped.")

# ============================================================ Exception queue
with tabs[3]:
    say("This is the <b>to-do list</b>. Every failed document (and every document stuck longer than its time limit) gets a "
        "score from 0–100: <b>30%</b> how serious the error is, <b>25%</b> how important the document type is, "
        "<b>25%</b> how long it has waited, <b>10%</b> retries, <b>10%</b> how common the cause is. "
        "Priorities: P1 = top 15% scores, P2 = next 25%, P3 = next 30%, P4 = rest.")
    if queue.empty:
        st.success("No open exceptions 🎉")
    else:
        f1, f2 = st.columns(2)
        pri = f1.multiselect("Priority", list(queue.priority.cat.categories[::-1]), default=["P1 Critical", "P2 High"])
        iss = f2.multiselect("Issue", sorted(queue.issue.unique()), default=sorted(queue.issue.unique()))
        q = queue[queue.priority.isin(pri) & queue.issue.isin(iss)]
        cnt = queue.priority.value_counts()
        cc = st.columns(4)
        for col, (lbl, colr) in zip(cc, [("P1 Critical", RED), ("P2 High", AMBER), ("P3 Medium", INDIGO), ("P4 Low", SLATE)]):
            col.markdown(kpi(lbl, f"{int(cnt.get(lbl, 0)):,}", "open items", colr), unsafe_allow_html=True)
        st.write("")
        st.dataframe(q, width="stretch", hide_index=True, height=520, column_config={
            "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%.1f"),
            "age_h": st.column_config.NumberColumn("Waiting (h)"),
            "action": st.column_config.TextColumn("What to do", width="large")})
        st.download_button("⬇️ Download this queue (CSV)", q.to_csv(index=False), "exception_queue.csv", "text/csv")

# ============================================================ Error cleanup
with tabs[4]:
    f = ev[ev.outcome == "failed"]
    other = int(f.error_category.fillna("").str.startswith(("Other", "Unknown")).sum())
    say(f"Different systems describe the same problem in different words. This tab shows how the app grouped them: "
        f"<b>{f.error_code.nunique() + f.error_message.nunique()}</b> raw labels became "
        f"<b>{f.error_category.nunique()}</b> clean categories. "
        f"{other:,} failure(s) didn't match any rule and were grouped as “Other…”. "
        "To fix that, add a line in <i>Step 2 → Custom error rules</i>.")
    if f.empty:
        st.success("No failed rows.")
    else:
        mp_t = (f.assign(raw_text=f.error_message.fillna(f.error_code).astype(str).str.strip().str.lower())
                .groupby(["service", "error_code", "raw_text", "error_category"], dropna=False).size()
                .reset_index(name="count").sort_values("count", ascending=False))
        st.dataframe(mp_t.rename(columns={"raw_text": "raw message", "error_category": "became →"}),
                     width="stretch", hide_index=True, height=480)
    st.download_button("⬇️ Download cleaned data (CSV)", ev.drop(columns=["_ord"]).to_csv(index=False),
                       "cleaned_events.csv", "text/csv")

# ============================================================ Guide
with tabs[5]:
    st.markdown("""
### 📘 What is this project? (in simple words)
A company receives thousands of documents. Each goes through steps like a conveyor belt:
**Upload → Read scan → Find type → Pull out data → Check → Approve → Store.**
Sometimes a document fails, and every system reports the failure in its own confusing way.
This app collects all of that and answers three questions: **what fails most, where is it slow, and what should we fix first?**

### How the app works — 5 steps
1. **Read any file.** CSV, Excel or JSON, with any column names.
2. **Understand the columns.** It guesses which column is the document ID, step, outcome, error text, dates… and you can correct it (Step 1).
3. **Clean the errors.** It looks for keywords: “blur”, “unreadable”, “skew” → *Poor Image Quality*. Unknown wording is grouped by similar text.
4. **Count and time.** Failure rate = failed ÷ total × 100. Each step's time is compared with its time limit (SLA).
5. **Rank the problems.** A score from 0–100 decides which broken documents a person should open first.

### Words 
| Word | Meaning |
|---|---|
| **Stage / step** | One station on the conveyor belt (OCR, Validation, Approval…) |
| **OCR** | Computer reading text from a scanned image |
| **Normalize** | Turn many different error labels into one clear name |
| **Pareto chart** | Biggest cause first. A few causes create most of the trouble |
| **SLA** | The time limit a step should finish in |
| **Median** | The middle value; one crazy value doesn't spoil it |
| **P90** | 9 out of 10 documents were faster than this (shows slow cases) |
| **Funnel** | Gets narrower as documents drop out at each step |
| **Exception queue** | The to-do list of documents that need a human |
| **Severity** | How serious the error type is |
| **Retries** | How many times the system tried again |

""")