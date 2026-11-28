# DocFlow v2 – Document Processing Failure Analytics

Upload **any** CSV / Excel / JSON file with **any column names**. The app auto-detects what each column means
(you can correct it), cleans the error messages into clear categories, calculates failure & completion rates,
shows delays per step, and builds a prioritized to-do list (exception queue).

## Run in VS Code  (open the folder, then Terminal → New Terminal)

Windows (PowerShell):
    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    streamlit run app.py

Mac / Linux:
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    streamlit run app.py

Opens at http://localhost:8501
If PowerShell blocks activation:  Set-ExecutionPolicy -Scope Process Bypass

## Try different datasets
Sidebar -> "Upload my file" -> pick any file from `test_datasets/`:
- 1_renamed_columns.csv      different column + step names, dd/mm/yyyy dates
- 2_one_row_per_document.xlsx  Excel, one row per document
- 3_json_logs.json            JSON with a true/false success flag
- 4_only_errors.csv           only a file name and an error text
(Regenerate them any time with `python make_test_datasets.py`.)

## Files
- app.py      the dashboard (UI)
- loader.py   reads CSV/Excel/JSON
- mapper.py   guesses what each column means
- prep.py     converts any table into one standard table
- core.py     error cleanup, rates, delays, priority queue
- engine.py   one-call pipeline (used for testing)
- datagen.py  fake data for the demo

## link of the app 
https://documentprocessingfailureanalytics-fn7jvjmaahz7gcbkwdjldp.streamlit.app/ 
--> you can visit link this for visualization 
