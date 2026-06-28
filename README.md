
# Fitscore — Small ATS prototype

This workspace contains a small Flask-based Applicant Tracking System prototype used for experimenting with resume → job matching, Chroma vector search, and LLM-based scoring.

Quick summary
- Backend: Flask + Flask-Login + Flask-SQLAlchemy (SQLite)
- Vector DB: Chroma (local persistent client in ./chromadb)
- LLM: OpenAI-compatible client (Groq/OpenAI API) via `openai.OpenAI`
- Resume parsing: `pypdf.PdfReader` (PDF uploads)

Files of interest
- `main.py` — Flask app with routes for company & candidate flows, Chroma indexing, resume upload, and LLM scoring.
- `models.py` — SQLAlchemy models: `Company`, `Job`, `Candidate`, `Application`.
- `templates/` — HTML templates used by the app.
- `static/` — CSS and static assets.
- `instance/resumes/` — Uploaded resumes are stored here. This folder is ignored by git.

Setup

1. Create and activate a virtualenv (recommended):

	Windows (PowerShell):

	```powershell
	python -m venv .venv
	.\.venv\Scripts\Activate.ps1
	pip install -r requirements.txt
	```

	macOS / Linux:

	```bash
	python3 -m venv .venv
	source .venv/bin/activate
	pip install -r requirements.txt
	```

2. Create a `.env` file in the project root and set these values:

	- `API_KEY` — your OpenAI/Groq key
	- `SECRET_KEY` — Flask secret key (optional; defaults to `dev-secret-key`)

3. Initialize the DB (first run is automatic in `main.py`):

	```bash
	python main.py
	```

Run notes
- On Windows the Flask reloader can intermittently raise socket errors. To avoid that while developing run without the reloader:

  ```bash
  python -c "import main; main.app.run(debug=True, use_reloader=False)"
  ```

Security & storage
- Uploaded resumes are saved to `instance/resumes/` with timestamped filenames. That folder is gitignored by `.gitignore`.
- Do not commit your API keys or any sensitive data.

Troubleshooting
- If the LLM replies are truncated or the JSON parsing fails, increase `max_output_tokens` in `main.py` or add a reformat-on-failure retry.
- If you accidentally committed a resume or `temp_resume.pdf`, remove it from git tracking:

  ```bash
  git rm --cached temp_resume.pdf
  git commit -m "Remove temp resume"
  ```

Extras
- To improve reliability, consider adding a background worker (Celery/RQ) for LLM scoring and chunking JDs before indexing.

If you want, I can also add a `Makefile` or `run.bat` scripts to simplify startup.

