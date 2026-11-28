"""Synthetic document-processing event generator.

One row = one document passing through one processing stage.
Failure codes intentionally differ per service (and use messy casing/wording),
so the normalization step in core.py has real work to do.
"""
import numpy as np
import pandas as pd

STAGES = ["Ingestion", "OCR", "Classification", "Extraction", "Validation", "Approval", "Archival"]

SERVICE = {
    "Ingestion": "intake-svc", "OCR": "ocr-engine", "Classification": "classifier-svc",
    "Extraction": "extract-svc", "Validation": "rules-svc", "Approval": "workflow-svc",
    "Archival": "archive-svc",
}

DOC_TYPES = {"Invoice": 0.28, "KYC Form": 0.18, "Claim Form": 0.16,
             "Contract": 0.12, "Receipt": 0.14, "ID Proof": 0.12}
TYPE_MULT = {"Invoice": 1.0, "KYC Form": 1.3, "Claim Form": 1.2,
             "Contract": 1.5, "Receipt": 0.8, "ID Proof": 1.1}

FAIL_P = {"Ingestion": 0.015, "OCR": 0.035, "Classification": 0.02, "Extraction": 0.04,
          "Validation": 0.05, "Approval": 0.02, "Archival": 0.01}
MEDIAN_MIN = {"Ingestion": 1, "OCR": 6, "Classification": 2, "Extraction": 8,
              "Validation": 12, "Approval": 90, "Archival": 3}

# (raw code, raw message, weight) - different services use different vocab
ERRORS = {
    "Ingestion": [("ING-413", "File too large", .3), ("ING_UNSUPPORTED", "Unsupported file type .heic", .3),
                  ("DUP-909", "duplicate document detected", .4)],
    "OCR": [("OCR-101", "Low confidence scan", .35), ("E_IMG_BLUR", "image blurry / skewed", .25),
            ("OCR_TIMEOUT", "ocr engine timeout 504", .2), ("ocr-102", "unreadable handwriting", .2)],
    "Classification": [("CLS-301", "Low classification confidence", .6), ("CLS_UNKNOWN", "unknown doc type", .4)],
    "Extraction": [("EXT-4001", "required field missing: PAN", .3), ("EXT_MISSING_FIELD", "Missing field - invoice number", .3),
                   ("SCHEMA_422", "invalid date format", .2), ("EXT-TIMEOUT", "gateway timeout", .2)],
    "Validation": [("VAL-501", "Name mismatch with ID", .25), ("VAL_SIG", "signature missing", .2),
                   ("VAL-502", "amount total does not match line items", .25), ("VAL_STAMP", "stamp not found", .1),
                   ("VAL_DATE_FMT", "date format invalid", .1), ("VAL_MISSING_FIELD", "mandatory field is empty", .1)],
    "Approval": [("AUTH_401", "unauthorized - approver token expired", .4), ("APR-TO", "approval timeout - no response", .6)],
    "Archival": [("ARC-503", "storage service unavailable", .6), ("ARC_AUTH", "permission denied on bucket", .4)],
}


def _messy(rng, msg):
    return rng.choice([msg, msg.upper(), msg.title(), " " + msg + " "])


def generate(n_docs=3000, seed=42, days=30):
    rng = np.random.default_rng(seed)
    now = pd.Timestamp.now().floor("min")
    types = list(DOC_TYPES)
    p = np.array(list(DOC_TYPES.values()))
    p = p / p.sum()
    rows = []

    for i in range(n_docs):
        doc_id = f"DOC-{100000 + i}"
        dtype = rng.choice(types, p=p)
        channel = rng.choice(["Scanned", "Digital"], p=[.55, .45])
        ingested = now - pd.Timedelta(minutes=float(rng.uniform(0, days * 24 * 60)))
        t = ingested

        for stage in STAGES:
            fp = FAIL_P[stage] * TYPE_MULT[dtype]
            if channel == "Scanned" and stage in ("OCR", "Classification", "Extraction"):
                fp *= 1.6
            if channel == "Digital" and stage == "OCR":
                fp *= 0.2
            failed = rng.random() < fp
            dur = rng.lognormal(np.log(MEDIAN_MIN[stage]), 0.6)
            if stage in ("Validation", "Approval") and rng.random() < 0.012:
                dur = rng.uniform(1500, 6000)  # genuinely stuck / very slow
            if failed:
                dur *= 1.5
            start, end = t, t + pd.Timedelta(minutes=float(dur))
            base = dict(doc_id=doc_id, doc_type=dtype, channel=channel, ingested_at=ingested,
                        stage=stage, service=SERVICE[stage], started_at=start)

            if end > now:  # still running
                rows.append({**base, "ended_at": pd.NaT, "duration_min": np.nan, "outcome": "in_progress",
                             "error_code": None, "error_message": None, "retries": 0})
                break
            if failed:
                opts = ERRORS[stage]
                w = np.array([o[2] for o in opts]); w = w / w.sum()
                code, msg, _ = opts[rng.choice(len(opts), p=w)]
                rows.append({**base, "ended_at": end, "duration_min": round(dur, 2), "outcome": "failed",
                             "error_code": code, "error_message": _messy(rng, msg),
                             "retries": int(rng.integers(0, 4))})
                break
            rows.append({**base, "ended_at": end, "duration_min": round(dur, 2), "outcome": "success",
                         "error_code": None, "error_message": None, "retries": int(rng.poisson(0.2))})
            t = end

    return pd.DataFrame(rows)


if __name__ == "__main__":
    df = generate()
    df.to_csv("sample_documents.csv", index=False)
    print(f"Wrote sample_documents.csv with {len(df):,} rows / {df.doc_id.nunique():,} documents")
