"""SMARTAyur backend — MongoDB Atlas + GridFS + Gemini Flash.

The existing SMARTAyur visual design remains in index.html. This server replaces
local database persistence with MongoDB Atlas, stores uploaded prescription bytes in
GridFS, authenticates doctors against MongoDB, lets returning patients add
prescriptions/treatment queries, and lets doctors respond to those queries.

Required environment variables are documented in .env.example.
"""
import base64
import os
import re
from datetime import datetime, timezone
from functools import wraps
from io import BytesIO

import requests
from bson import ObjectId
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request, send_from_directory, session
from gridfs import GridFS
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "change-this-before-production")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=16 * 1024 * 1024)

MONGODB_URI = os.getenv("MONGODB_URI", "")
MONGODB_DB = os.getenv("MONGODB_DB", "smartayur")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
GEMINI_TIMEOUT_SECONDS = int(os.getenv("GEMINI_TIMEOUT_SECONDS", "120"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

if not MONGODB_URI:
    raise RuntimeError("MONGODB_URI is required. Copy .env.example to .env and set your MongoDB Atlas URI.")

client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=8000, retryWrites=True)
db = client[MONGODB_DB]
fs = GridFS(db, collection="prescription_files")
patients = db.patients
doctors = db.doctors
queries = db.treatment_queries

patients.create_index("patientId", unique=True)
doctors.create_index("doctorId", unique=True)
queries.create_index([("patientId", ASCENDING), ("createdAt", DESCENDING)])
queries.create_index([("status", ASCENDING), ("createdAt", DESCENDING)])

OCR_AND_SUMMARY_PROMPT = """You are assisting a licensed clinician reviewing a medical prescription image.
1. Transcribe all legible text faithfully.
2. Produce a concise clinical summary using ONLY information visible in the image.
Include medicines, dosage/frequency/duration, diagnoses/findings, dates, and important instructions when present.
Do not invent missing information. Mark uncertain handwriting as [unclear].
Return exactly this structure:
TRANSCRIPT:\n<text>\n\nSUMMARY:\n<summary>
"""


def now():
    return datetime.now(timezone.utc)


def oid(value):
    try:
        return ObjectId(value)
    except Exception:
        return None


def data_url_to_bytes(data_url):
    if not data_url or "," not in data_url:
        return None, None
    header, payload = data_url.split(",", 1)
    match = re.match(r"data:(.*?);base64", header)
    try:
        return (match.group(1) if match else "application/octet-stream"), base64.b64decode(payload, validate=True)
    except Exception:
        return None, None


def safe_patient(doc):
    if not doc:
        return None
    out = {k: v for k, v in doc.items() if k not in {"_id", "passwordHash"}}
    out["digitizedDocuments"] = []
    for item in doc.get("digitizedDocuments", []):
        clean = dict(item)
        clean["dbId"] = str(clean.pop("fileId", clean.get("dbId", "")))
        for k, v in list(clean.items()):
            if isinstance(v, ObjectId): clean[k] = str(v)
            elif isinstance(v, datetime): clean[k] = v.isoformat()
        out["digitizedDocuments"].append(clean)
    for k, v in list(out.items()):
        if isinstance(v, datetime): out[k] = v.isoformat()
    return out


def safe_query(doc):
    if not doc: return None
    out = dict(doc)
    out["id"] = str(out.pop("_id"))
    for k, v in list(out.items()):
        if isinstance(v, ObjectId): out[k] = str(v)
        elif isinstance(v, datetime): out[k] = v.isoformat()
    return out


def doctor_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("doctor_id"):
            return jsonify({"error": "doctor authentication required"}), 401
        return fn(*args, **kwargs)
    return wrapped


def patient_access_required(fn):
    @wraps(fn)
    def wrapped(patient_id, *args, **kwargs):
        if session.get("patient_id") != patient_id and not session.get("doctor_id"):
            return jsonify({"error": "patient authentication required"}), 401
        return fn(patient_id, *args, **kwargs)
    return wrapped


def gemini_analyze(image_bytes, mime_type):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    payload = {"contents": [{"parts": [
        {"text": OCR_AND_SUMMARY_PROMPT},
        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}}
    ]}]}
    r = requests.post(url, json=payload, timeout=GEMINI_TIMEOUT_SECONDS)
    if not r.ok:
        raise RuntimeError(f"Gemini API HTTP {r.status_code}: {r.text[:500]}")
    body = r.json()
    parts = (((body.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise RuntimeError("Gemini returned no text")
    transcript, summary = text, text
    m = re.search(r"TRANSCRIPT:\s*(.*?)\s*SUMMARY:\s*(.*)$", text, re.I | re.S)
    if m:
        transcript, summary = m.group(1).strip(), m.group(2).strip()
    return transcript, summary


def store_documents(patient_id, docs):
    stored = []
    for d in docs or []:
        # Existing Mongo document metadata should not be re-uploaded.
        existing_id = oid(d.get("dbId") or d.get("fileId"))
        if existing_id and fs.exists(existing_id):
            clean = {k: v for k, v in d.items() if k != "fileDataUrl"}
            clean["fileId"] = existing_id
            clean.pop("dbId", None)
            stored.append(clean)
            continue
        mime, raw = data_url_to_bytes(d.get("fileDataUrl"))
        if raw is None:
            continue
        if len(raw) > 10 * 1024 * 1024:
            raise ValueError(f"{d.get('fileName','file')} exceeds the 10 MB per-file limit")
        file_id = fs.put(raw, filename=d.get("fileName") or "prescription", contentType=mime or d.get("fileMime"), patientId=patient_id, uploadedAt=now())
        stored.append({
            "fileId": file_id, "fileName": d.get("fileName", ""), "docType": d.get("docType", ""),
            "date": d.get("date", ""), "fileMime": mime or d.get("fileMime", ""),
            "aiExtractedText": d.get("aiExtractedText", ""), "aiSummary": d.get("aiSummary", ""),
            "uploadedAt": now(),
        })
    return stored


@app.errorhandler(PyMongoError)
def mongo_error(exc):
    app.logger.exception("MongoDB failure")
    return jsonify({"error": "database operation failed"}), 500


@app.route("/")
def index(): return send_from_directory(BASE_DIR, "index.html")


@app.route("/admin")
def admin_page(): return send_from_directory(BASE_DIR, "admin.html")


@app.get("/api/health")
def health():
    try:
        client.admin.command("ping")
        return jsonify({"ok": True, "database": "MongoDB Atlas", "geminiConfigured": bool(GEMINI_API_KEY), "geminiModel": GEMINI_MODEL})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@app.post("/api/patient-login")
def patient_login():
    payload = request.get_json(silent=True) or {}
    pid = str(payload.get("patientId", "")).strip()
    p = patients.find_one({"patientId": pid})
    if not p: return jsonify({"error": "invalid patient ID"}), 401
    session.clear(); session["patient_id"] = pid
    return jsonify(safe_patient(p))


@app.post("/api/doctor-login")
def doctor_login():
    payload = request.get_json(silent=True) or {}
    did = str(payload.get("doctorId", "")).strip().upper()
    password = str(payload.get("passcode", ""))
    d = doctors.find_one({"doctorId": did, "active": {"$ne": False}})
    if not d or not check_password_hash(d.get("passwordHash", ""), password):
        return jsonify({"error": "invalid credentials"}), 401
    session.clear(); session["doctor_id"] = did; session["doctor_name"] = d.get("name", did)
    return jsonify({"id": did, "name": d.get("name", did)})


@app.post("/api/logout")
def logout(): session.clear(); return jsonify({"ok": True})


@app.get("/api/patients")
@doctor_required
def list_patients():
    return jsonify([safe_patient(p) for p in patients.find({}, {"passwordHash": 0}).sort("createdAt", DESCENDING)])


@app.get("/api/patients/<patient_id>")
@patient_access_required
def get_patient(patient_id):
    p = patients.find_one({"patientId": patient_id})
    return (jsonify(safe_patient(p)), 200) if p else (jsonify({"error": "not found"}), 404)


@app.post("/api/patients")
def save_patient():
    """Create/update a patient in Atlas, then attach prescription files.

    The patient record is persisted before GridFS work. This prevents an image
    upload problem from losing the entire registration. Also, createdAt is only
    present in $setOnInsert; putting the same field in both $set and
    $setOnInsert causes a MongoDB update-path conflict and was the reason new
    patient registrations could fail while admin doctor writes still worked.
    """
    payload = request.get_json(silent=True) or {}
    pid = str(payload.get("patientId", "")).strip()
    if not pid:
        return jsonify({"error": "patientId is required"}), 400

    incoming_docs = payload.pop("digitizedDocuments", [])
    existing = patients.find_one({"patientId": pid})
    existing_docs = list((existing or {}).get("digitizedDocuments", []))

    # Never trust/overwrite server-owned timestamps supplied by the browser.
    payload.pop("createdAt", None)
    payload["patientId"] = pid
    payload["updatedAt"] = now()

    try:
        # Save the core patient record FIRST. createdAt is intentionally only
        # in $setOnInsert to avoid MongoDB's conflicting-update-path error.
        patients.update_one(
            {"patientId": pid},
            {
                "$set": payload,
                "$setOnInsert": {
                    "createdAt": now(),
                    "digitizedDocuments": existing_docs,
                },
            },
            upsert=True,
        )
    except DuplicateKeyError:
        return jsonify({"error": "patient ID already exists"}), 409
    except PyMongoError:
        app.logger.exception("Failed to save core patient record %s", pid)
        return jsonify({"error": "patient record could not be saved to MongoDB Atlas"}), 500

    document_warning = None
    if incoming_docs:
        try:
            stored_docs = store_documents(pid, incoming_docs)
            if stored_docs:
                old_ids = {str(x.get("fileId")) for x in existing_docs if x.get("fileId")}
                new_docs = [d for d in stored_docs if str(d.get("fileId")) not in old_ids]
                if new_docs:
                    patients.update_one(
                        {"patientId": pid},
                        {
                            "$push": {"digitizedDocuments": {"$each": new_docs}},
                            "$set": {"updatedAt": now()},
                        },
                    )
        except (ValueError, PyMongoError) as exc:
            # Registration is already safely stored. Report the attachment
            # problem without destroying the patient's newly created record.
            app.logger.exception("Prescription upload failed for %s", pid)
            document_warning = str(exc)

    saved = patients.find_one({"patientId": pid})
    if not saved:
        return jsonify({"error": "patient was written but could not be read back"}), 500

    session.clear()
    session["patient_id"] = pid
    response = safe_patient(saved)
    if document_warning:
        response["documentUploadWarning"] = document_warning
    return jsonify(response), 200 if existing else 201


@app.post("/api/patients/<patient_id>/documents")
@patient_access_required
def add_patient_documents(patient_id):
    payload = request.get_json(silent=True) or {}
    docs = store_documents(patient_id, payload.get("documents", []))
    if not docs: return jsonify({"error": "no valid image documents supplied"}), 400
    patients.update_one({"patientId": patient_id}, {"$push": {"digitizedDocuments": {"$each": docs}}, "$set": {"updatedAt": now()}})
    return jsonify(safe_patient(patients.find_one({"patientId": patient_id})))


@app.post("/api/patients/<patient_id>/queries")
@patient_access_required
def create_query(patient_id):
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("message", "")).strip()
    if not message: return jsonify({"error": "query message is required"}), 400
    q = {"patientId": patient_id, "message": message[:4000], "status": "pending", "doctorResponse": "", "doctorId": "", "doctorName": "", "createdAt": now(), "updatedAt": now()}
    result = queries.insert_one(q); q["_id"] = result.inserted_id
    return jsonify(safe_query(q)), 201


@app.get("/api/patients/<patient_id>/queries")
@patient_access_required
def patient_queries(patient_id):
    return jsonify([safe_query(q) for q in queries.find({"patientId": patient_id}).sort("createdAt", DESCENDING)])


@app.get("/api/doctor/queries")
@doctor_required
def doctor_queries():
    result = []
    for q in queries.find({}).sort([("status", ASCENDING), ("createdAt", DESCENDING)]):
        item = safe_query(q)
        p = patients.find_one({"patientId": q["patientId"]}, {"demographics.fullName": 1})
        item["patientName"] = ((p or {}).get("demographics") or {}).get("fullName", "")
        result.append(item)
    return jsonify(result)


@app.post("/api/doctor/queries/<query_id>/respond")
@doctor_required
def respond_query(query_id):
    qid = oid(query_id)
    if not qid: return jsonify({"error": "invalid query ID"}), 400
    payload = request.get_json(silent=True) or {}
    response_text = str(payload.get("response", "")).strip()
    if not response_text: return jsonify({"error": "response is required"}), 400
    queries.update_one({"_id": qid}, {"$set": {"doctorResponse": response_text[:6000], "doctorId": session["doctor_id"], "doctorName": session.get("doctor_name", ""), "status": "answered", "updatedAt": now()}})
    return jsonify(safe_query(queries.find_one({"_id": qid})))


@app.post("/api/patients/<patient_id>/doctor-consultation")
@doctor_required
def save_consultation(patient_id):
    payload = request.get_json(silent=True) or {}
    consultation = {
        "attendedByDoctor": True, "doctorName": session.get("doctor_name", ""),
        "finalDiagnosis": str(payload.get("finalDiagnosis", ""))[:2000],
        "clinicalNotes": str(payload.get("clinicalNotes", ""))[:8000],
        "prescriptions": payload.get("prescriptions") or [],
        "dietaryLifestyleAdvice": str(payload.get("dietaryLifestyleAdvice", ""))[:8000],
        "updatedAt": now(),
    }
    result = patients.update_one({"patientId": patient_id}, {"$set": {"doctorConsultation": consultation, "updatedAt": now()}})
    if not result.matched_count: return jsonify({"error": "patient not found"}), 404
    return jsonify(safe_patient(patients.find_one({"patientId": patient_id})))


@app.get("/api/documents/<patient_id>")
def list_documents(patient_id):
    p = patients.find_one({"patientId": patient_id}, {"digitizedDocuments": 1})
    if not p: return jsonify([])
    return jsonify(safe_patient({"patientId": patient_id, "digitizedDocuments": p.get("digitizedDocuments", [])})["digitizedDocuments"])


@app.get("/api/documents/file/<doc_id>")
def get_document(doc_id):
    fid = oid(doc_id)
    if not fid: return jsonify({"error": "not found"}), 404
    try: f = fs.get(fid)
    except Exception: return jsonify({"error": "not found"}), 404
    disposition = "attachment" if request.args.get("download") else "inline"
    return Response(f.read(), mimetype=getattr(f, "content_type", None) or "application/octet-stream", headers={"Content-Disposition": f'{disposition}; filename="{f.filename}"'})


@app.post("/api/documents/<doc_id>/ai-summarize")
def summarize_document(doc_id):
    fid = oid(doc_id)
    if not fid: return jsonify({"error": "document not found"}), 404
    try: f = fs.get(fid)
    except Exception: return jsonify({"error": "document not found"}), 404
    mime = getattr(f, "content_type", "") or ""
    if not mime.startswith("image/"): return jsonify({"error": "Gemini analysis supports image prescriptions only"}), 400
    try: transcript, summary = gemini_analyze(f.read(), mime)
    except Exception as exc:
        app.logger.exception("Gemini analysis failed")
        return jsonify({"error": str(exc)}), 502
    patients.update_one({"digitizedDocuments.fileId": fid}, {"$set": {"digitizedDocuments.$.aiExtractedText": transcript, "digitizedDocuments.$.aiSummary": summary, "digitizedDocuments.$.aiAnalyzedAt": now(), "updatedAt": now()}})
    return jsonify({"id": str(fid), "extractedText": transcript, "summary": summary})


# --------------------------- Separate admin API ---------------------------
def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin"):
            return jsonify({"error": "admin authentication required"}), 401
        return fn(*args, **kwargs)
    return wrapped


@app.post("/api/admin/login")
def admin_login():
    payload = request.get_json(silent=True) or {}
    if not ADMIN_PASSWORD:
        return jsonify({"error": "ADMIN_PASSWORD is not configured"}), 503
    if payload.get("username") != ADMIN_USERNAME or payload.get("password") != ADMIN_PASSWORD:
        return jsonify({"error": "invalid admin credentials"}), 401
    session.clear(); session["admin"] = True
    return jsonify({"ok": True})


@app.get("/api/admin/doctors")
@admin_required
def admin_doctors():
    return jsonify([{"doctorId": d["doctorId"], "name": d.get("name", ""), "active": d.get("active", True)} for d in doctors.find({}).sort("doctorId", ASCENDING)])


@app.post("/api/admin/doctors")
@admin_required
def admin_add_doctor():
    payload = request.get_json(silent=True) or {}
    did, name, password = str(payload.get("doctorId", "")).strip().upper(), str(payload.get("name", "")).strip(), str(payload.get("passcode", ""))
    if not did or not name or len(password) < 4: return jsonify({"error": "doctorId, name and passcode (min 4 chars) are required"}), 400
    try:
        doctors.insert_one({"doctorId": did, "name": name, "passwordHash": generate_password_hash(password), "active": True, "createdAt": now()})
    except DuplicateKeyError: return jsonify({"error": "doctor already exists"}), 409
    return jsonify({"doctorId": did, "name": name, "active": True}), 201


@app.delete("/api/admin/doctors/<doctor_id>")
@admin_required
def admin_delete_doctor(doctor_id):
    doctors.delete_one({"doctorId": doctor_id.upper()})
    return jsonify({"ok": True})


@app.get("/api/admin/patients")
@admin_required
def admin_patients():
    return jsonify([{"patientId": p["patientId"], "name": (p.get("demographics") or {}).get("fullName", "")} for p in patients.find({}, {"patientId": 1, "demographics.fullName": 1}).sort("createdAt", DESCENDING)])


@app.delete("/api/admin/patients/<patient_id>")
@admin_required
def admin_delete_patient(patient_id):
    p = patients.find_one({"patientId": patient_id})
    if p:
        for d in p.get("digitizedDocuments", []):
            fid = d.get("fileId")
            if fid:
                try: fs.delete(fid)
                except Exception: pass
        patients.delete_one({"patientId": patient_id})
        queries.delete_many({"patientId": patient_id})
    return jsonify({"ok": True})


if __name__ == "__main__":
    print(f"SMARTAyur: MongoDB Atlas database '{MONGODB_DB}'")
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG") == "1")
