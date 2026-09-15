# SMARTAyur backend upgrade

This package keeps the existing SMARTAyur visual language and replaces the persistence/AI path with MongoDB Atlas + GridFS + Gemini Flash.

## Setup
1. Create a MongoDB Atlas cluster, database user, and Network Access rule for the machine that will run Flask.
2. Copy `.env.example` to `.env` and set `MONGODB_URI`, `GEMINI_API_KEY`, `FLASK_SECRET_KEY`, and `ADMIN_PASSWORD`.
3. Install dependencies: `pip install -r requirements.txt`
5. Start: `python app.py`
6. Main site: `http://127.0.0.1:5000/`
7. Separate database administration: `http://127.0.0.1:5000/admin`

## First doctor
The main website no longer contains hard-coded doctor credentials. Sign into `/admin`, add a doctor ID/name/passcode, then use those credentials in the existing Doctor's Portal.

## Data model
- `patients`: demographics, clinical history, doctor consultation, document metadata and Gemini summaries.
- `prescription_files.files` / `.chunks`: original prescription image bytes via MongoDB GridFS.
- `doctors`: doctor accounts with Werkzeug password hashes (never plaintext passcodes).
- `treatment_queries`: returning-patient follow-up queries and doctor responses.

## Important production notes
- Do not commit `.env` or API/database secrets to Git.
- Restrict Atlas Network Access to your deployment IPs instead of `0.0.0.0/0` for production.
- Use HTTPS and set `FLASK_DEBUG=0` in production.
- Medical image summaries are assistive only; the doctor should verify Gemini output against the original image.
