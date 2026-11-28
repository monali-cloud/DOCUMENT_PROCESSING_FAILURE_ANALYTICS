"""Read almost any tabular file: CSV / TSV / TXT / Excel / JSON / JSON-lines."""
import io
import json

import pandas as pd

SUPPORTED = ["csv", "tsv", "txt", "xlsx", "xlsm", "xls", "json", "jsonl"]
EXCEL = (".xlsx", ".xlsm", ".xls")


def sheet_names(name, data):
    if name.lower().endswith(EXCEL):
        try:
            return pd.ExcelFile(io.BytesIO(data)).sheet_names
        except Exception:
            return []
    return []


def read_table(name, data, sheet=None):
    n = name.lower()
    if n.endswith(EXCEL):
        df = pd.read_excel(io.BytesIO(data), sheet_name=sheet if sheet else 0)
    elif n.endswith((".json", ".jsonl")):
        df = _read_json(data)
    else:
        df = _read_text(data)
    return _clean(df)


def _read_text(data):
    last = None
    for enc in ("utf-8-sig", "latin-1"):
        try:
            try:
                return pd.read_csv(io.BytesIO(data), sep=None, engine="python", encoding=enc)
            except UnicodeDecodeError:
                raise
            except Exception:
                return pd.read_csv(io.BytesIO(data), encoding=enc)
        except UnicodeDecodeError as e:
            last = e
    raise ValueError(f"Could not read the file as text: {last}")


def _read_json(data):
    txt = data.decode("utf-8-sig", errors="replace")
    try:
        obj = json.loads(txt)
    except json.JSONDecodeError:
        return pd.read_json(io.StringIO(txt), lines=True)
    if isinstance(obj, list):
        return pd.json_normalize(obj)
    if isinstance(obj, dict):
        for v in obj.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return pd.json_normalize(v)
        return pd.json_normalize(obj)
    raise ValueError("JSON must contain a list of records.")


def _clean(df):
    seen, cols = {}, []
    for c in df.columns:
        c = str(c).strip() or "unnamed"
        if c in seen:
            seen[c] += 1
            c = f"{c}_{seen[c]}"
        else:
            seen[c] = 0
        cols.append(c)
    df = df.copy()
    df.columns = cols
    df = df.dropna(how="all").dropna(axis=1, how="all")
    return df.reset_index(drop=True)
