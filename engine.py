"""One-call pipeline with automatic defaults (used by the tests; the app uses the same pieces with user choices)."""
import pandas as pd

import core
import mapper
import prep


def auto_build(df, dayfirst=False, dur_unit="minutes"):
    guess = mapper.auto_map(df)
    mp = {k: v[0] for k, v in guess.items()}
    if mp.get("outcome"):
        om = prep.default_outcome_map(mp["outcome"], df[mp["outcome"]])
        omap = dict(zip(om.value, om.meaning))
    else:
        omap = {}
    ev, meta = prep.standardize(df, mp, omap, dayfirst, dur_unit)
    cfg = prep.default_cfg(ev, meta)
    ev = core.normalize_errors(ev)
    docs = core.build_doc_table(ev, cfg)
    as_of = max(ev.ended_at.max(), ev.started_at.max()) if cfg["has_time"] else pd.Timestamp.now()
    return dict(mapping=mp, guess=guess, ev=ev, meta=meta, cfg=cfg, docs=docs, kpis=core.kpis(docs),
                pareto=core.pareto(docs), stages=core.stage_stats(ev, cfg),
                queue=core.exception_queue(docs, as_of, cfg), as_of=as_of)
