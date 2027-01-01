# SMARTAyur — MediKiosk Intake & Diagnostic Platform

SMARTAyur is a web-based patient intake and clinical-support platform. This repository contains the frontend, a Flask API, and a MongoDB Atlas backend for storing patient records, prescription images, doctor accounts, consultations, and follow-up queries.

The interface uses a deep-green and gold visual theme and includes English, Hindi, and Bengali language options.

> **Important:** SMARTAyur is a clinical-support and record-management project, not a replacement for professional medical judgement. AI-generated prescription text and summaries must be checked by a qualified clinician against the original document.

## Features

### Patient experience
- Four-stage patient intake flow covering consent, history, and document collection.
- Patient registration and returning-patient login using a patient ID.
- Patient profile and clinical-history records stored in MongoDB.
- Upload and view digitized prescription documents.
- Follow-up treatment queries that can be reviewed and answered by a doctor.
- English, Hindi, and Bengali interface language options.
- Voice/audio-related interface features included in the frontend.

### Doctor experience
- Doctor login using a doctor ID and passcode.
- View patient records.
- Review uploaded prescription documents.
- Use Gemini to extract visible text from prescription images and produce a concise summary.
- Record consultation information, including diagnosis, clinical notes, prescriptions, and dietary/lifestyle advice.
- Review and respond to patient follow-up queries.

### Administrator experience
- Separate administration portal at `/admin`.
- Add doctor accounts with hashed passcodes.
- View registered doctors and patients.
- Remove doctor accounts and patient records.

### Backend and storage
- Flask REST API.
- MongoDB Atlas for application data.
- MongoDB GridFS for prescription-image file storage.
- Google Gemini API for prescription-image transcription and summarization.
- MongoDB indexes for patient IDs, doctor IDs, and treatment-query retrieval.

## Technology stack

| Layer | Technologies |
|---|---|
| Frontend | HTML, CSS, JavaScript |
| Backend | Python, Flask |
| Database | MongoDB Atlas, PyMongo |
| File storage | MongoDB GridFS |
| AI integration | Google Gemini API |
| Authentication utilities | Flask sessions, Werkzeug password hashing |
| Environment configuration | `python-dotenv` |

## Project structure

```text
SMARTAyur_MongoDB_Fixed/
├── index.html          # Main patient and doctor-facing application
├── admin.html          # Separate database administration interface
├── app.py              # Flask server, API routes, MongoDB and Gemini integration
├── requirements.txt    # Python dependencies
├── .env.example        # Environment-variable template
└── README.md           # Project documentation
```

## Requirements

- Python 3.10 or newer recommended.
- A MongoDB Atlas cluster and database user.
- A Google Gemini API key for AI prescription analysis.
- Internet access from the machine running the Flask backend.

## Installation and setup

### 1. Clone the repository

```bash
git clone <YOUR_REPOSITORY_URL>
cd SMARTAyur_MongoDB_Fixed
```

### 2. Create and activate a virtual environment

**Windows (PowerShell):**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy `.env.example` to `.env`.

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

**Linux / macOS:**

```bash
cp .env.example .env
```

Open `.env` and replace the placeholder values:

```dotenv
MONGODB_URI=mongodb+srv://<USERNAME>:<PASSWORD>@<CLUSTER>/?retryWrites=true&w=majority
MONGODB_DB=smartayur

GEMINI_API_KEY=<YOUR_GEMINI_API_KEY>
GEMINI_MODEL=gemini-2.5-flash
GEMINI_TIMEOUT_SECONDS=120

FLASK_SECRET_KEY=<A_LONG_RANDOM_SECRET>

ADMIN_USERNAME=admin
ADMIN_PASSWORD=<A_STRONG_ADMIN_PASSWORD>

HOST=127.0.0.1
PORT=5000
FLASK_DEBUG=1
```

Configuration notes:

- Get the MongoDB connection string from **MongoDB Atlas → Connect → Drivers → Python**.
- Create a database user and allow the deployment machine's IP address in Atlas Network Access.
- Generate a Gemini API key through Google AI Studio.
- Use a long, random value for `FLASK_SECRET_KEY`.
- Replace the default administrator username/password with credentials you choose.
- Keep `.env` private. Never commit API keys, database credentials, or production secrets to GitHub.

### 5. Run the application

```bash
python app.py
```

Open the application in your browser:

| Page | URL |
|---|---|
| Main SMARTAyur application | `http://127.0.0.1:5000/` |
| Database administration | `http://127.0.0.1:5000/admin` |
| Backend health check | `http://127.0.0.1:5000/api/health` |

The health endpoint reports whether the backend can reach MongoDB and whether the Gemini key is configured.

## First-time administrator and doctor setup

1. Open `http://127.0.0.1:5000/admin`.
2. Sign in using `ADMIN_USERNAME` and `ADMIN_PASSWORD` from `.env`.
3. Use **Add doctor** to create a doctor ID, name, and passcode.
4. Sign in to the Doctor's Portal in the main application using the new doctor credentials.

Doctor passcodes are stored as Werkzeug password hashes rather than plaintext values.

## Data collections

The backend uses the following MongoDB collections:

| Collection | Purpose |
|---|---|
| `patients` | Patient IDs, demographics, clinical history, consultation details, and prescription metadata |
| `doctors` | Doctor IDs, names, active status, and password hashes |
| `treatment_queries` | Patient follow-up messages, status, and doctor responses |
| `prescription_files.files` and `prescription_files.chunks` | Original prescription-file data managed by GridFS |

The backend creates indexes for unique patient IDs and doctor IDs, as well as query retrieval by patient, status, and creation date.

## AI prescription analysis

When configured with a valid Gemini API key, the backend can send an uploaded prescription image to the configured Gemini model. The prompt requests:

- A faithful transcription of legible text.
- A concise summary based only on information visible in the image.
- Medicine names and dosage/frequency/duration when legible.
- Diagnoses, findings, dates, and instructions when present.
- `[unclear]` markers for uncertain handwriting instead of guessed text.

AI output can be incomplete or incorrect. A qualified clinician must verify it against the original prescription before using it in care decisions.

## API overview

The Flask backend exposes routes for:

- Patient registration, login, profile retrieval, and document upload.
- Patient follow-up query creation and retrieval.
- Doctor login, patient listing, consultation saving, and query responses.
- Prescription-file retrieval and Gemini analysis.
- Administrator login and doctor/patient administration.
- Backend/database health checks.

The route definitions and request handling are implemented in `app.py`.

## Security and deployment notes

This project should be treated as a development starting point, not a production-ready medical records service without further review.

Before deploying it publicly:

- Set `FLASK_DEBUG=0`.
- Set a strong, unique `FLASK_SECRET_KEY` and strong administrator credentials.
- Serve the application over HTTPS.
- Restrict MongoDB Atlas Network Access to trusted deployment IPs.
- Do not expose the Flask development server directly to the public internet; use a production WSGI server and a properly configured reverse proxy.
- Review authentication and authorization for every API route, especially routes that retrieve patient documents or invoke AI analysis.
- Add appropriate consent, audit logging, retention, backup, access-control, and incident-response procedures.
- Review applicable privacy, data-protection, and healthcare requirements before storing real patient information.

**Do not use real patient data in a public demo or development deployment.**

## Troubleshooting

**`MONGODB_URI is required`**

- Confirm that `.env` exists in the project directory.
- Check that `MONGODB_URI` is set and the Atlas username/password are correct.
- Confirm the deployment machine is allowed in MongoDB Atlas Network Access.

**MongoDB connection or server-selection errors**

- Check internet connectivity and the Atlas cluster status.
- Verify the connection string and database-user permissions.
- Check whether the current IP address is allowed by Atlas.

**Gemini analysis fails**

- Confirm `GEMINI_API_KEY` is set correctly.
- Check that the selected model is available to your API key.
- Confirm the uploaded document is an image; the backend's Gemini analysis route supports image prescriptions.
- Check the Flask terminal output for the reported API error.

**Doctor login fails**

- Confirm that the doctor was created through `/admin`.
- Check the doctor ID and passcode.
- Confirm the doctor account has not been removed.

## Contributing

Contributions, bug reports, and suggestions are welcome. For a change:

1. Fork the repository.
2. Create a feature branch.
3. Make and test your changes.
4. Submit a pull request with a clear description.

## License

No license is specified in this project yet. Add a `LICENSE` file before treating the repository as open-source or permitting reuse.
