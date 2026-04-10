# KMVTC Local Dashboard

Minimal local dashboard for KYELA MORAVIAN VOCATIONAL TRAINING CENTRE.

Prerequisites
- Python 3.8+ and `pip`

Quick setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Run the app

```powershell
# starts the built-in Flask server on 127.0.0.1:5000
python app.py
```

Open http://127.0.0.1:5000/dashboard in your browser.

Optional: environment variables
- To set a fixed session secret (recommended for repeatable sessions):

```powershell
$env:KMVTC_SECRET_KEY = 'your-secret-key-here'
```

Database / migration
- The project can run using the bundled `data.json` or a SQLite DB (`data.db`).
- To convert `data.json` -> `data.db` (creates `data.db` in the project folder):

```powershell
python tools/migrate_to_sqlite.py
```

Default accounts (username -> password)
- admin -> Admin@KMVTC2026!
- accountant -> Acc@2026!
- teacher1 -> Teach@2026!
- regofficer -> Reg@2026!
- coordinator -> Coord@2026!

Files and uploads
- Uploaded photos are stored in `static/uploads/`.
- Run `python tools/migrate_to_sqlite.py` once if you want DB-backed users and records (the project may already include `data.db`).

Notes
- The app runs at port `5000` by default and serves the dashboard at `/dashboard` and the admin UI at `/admin`.
- Use the Students page to upload photos and generate student ID PDFs via the app.

Questions or next steps
- I updated the README with clearer setup/run instructions. Would you like me to start the app now and verify it locally?
