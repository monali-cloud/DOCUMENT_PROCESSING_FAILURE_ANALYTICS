"""Creates 4 differently-shaped datasets in test_datasets/ to prove the app accepts any layout."""
import os

import numpy as np
import pandas as pd

import datagen

os.makedirs("test_datasets", exist_ok=True)
base = datagen.generate(2500, seed=11, days=40)
rng = np.random.default_rng(5)

# 1) Different column names, different stage names, different outcome words, dd/mm/yyyy dates, semicolon-free CSV
stage_names = {"Ingestion": "Upload", "OCR": "Scan Read", "Classification": "Classify", "Extraction": "Data Capture",
               "Validation": "Rule Check", "Approval": "Manager Approval", "Archival": "Storage"}
a = pd.DataFrame({
    "Case No": base.doc_id, "Form Type": base.doc_type, "Step": base.stage.map(stage_names),
    "Status": base.outcome.map({"success": "Completed", "failed": "Rejected", "in_progress": "Pending"}),
    "Began": base.started_at.dt.strftime("%d/%m/%Y %H:%M"), "Finished": base.ended_at.dt.strftime("%d/%m/%Y %H:%M"),
    "Reason": base.error_message, "Source": base.channel, "Tries": base.retries,
})
a.to_csv("test_datasets/1_renamed_columns.csv", index=False)

# 2) Wide format: ONE row per document (final result only), Excel file
last = base.sort_values(["doc_id", "started_at"]).groupby("doc_id").tail(1)
total = base.groupby("doc_id").duration_min.sum()
b = pd.DataFrame({
    "Application ID": last.doc_id.values, "Document Type": last.doc_type.values, "Current Stage": last.stage.values,
    "Result": last.outcome.map({"success": "Processed", "failed": "Failed", "in_progress": "In Review"}).values,
    "Submitted On": last.ingested_at.values, "Total Time (min)": total.reindex(last.doc_id).values,
    "Failure Reason": last.error_message.values,
})
b.to_excel("test_datasets/2_one_row_per_document.xlsx", index=False)

# 3) JSON records with boolean success flag and short keys
c = pd.DataFrame({"id": base.doc_id, "type": base.doc_type, "step": base.stage, "ok": base.outcome.eq("success"),
                  "error": base.error_message, "ts": base.started_at.astype(str)})
c = c[base.outcome.ne("in_progress")]
c.to_json("test_datasets/3_json_logs.json", orient="records", indent=1)

# 4) Minimal: only a file name and a free-text error (blank = fine)
d = base.sort_values(["doc_id", "started_at"]).groupby("doc_id").tail(1)
pd.DataFrame({"file_name": d.doc_id.values, "error": d.error_message.values}).to_csv(
    "test_datasets/4_only_errors.csv", index=False)
print("done")
