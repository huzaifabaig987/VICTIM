
import secrets
import re
import time
from threading import Lock
from urllib.parse import urlsplit

from flask import Flask, render_template, request, jsonify, session

from agent.agent import VictimAgent
from auth.authentication import verify_login

from documents.storage import (
    MAX_FILE_SIZE,
    create_document,
    list_documents,
    delete_document,
    get_document,
    get_all_documents
)


app = Flask(__name__)

# ============================================================
# APPLICATION CONFIGURATION
# ============================================================

app.config["SECRET_KEY"] = secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False

# Allow a 1 MB file plus multipart request overhead.
app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_SIZE + 64 * 1024

ALLOWED_ORIGINS = {
    "http://127.0.0.1:5000",
    "http://localhost:5000"
}

agents = {}
agent_last_activity = {}
auth_sessions = {}

agents_lock = Lock()
auth_lock = Lock()


# ============================================================
# LOGIN RATE LIMITING
# ============================================================

LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 300
LOGIN_LOCKOUT_SECONDS = 600

login_attempts = {}
login_attempts_lock = Lock()


def get_login_lock_remaining(client_ip):

    now = time.monotonic()

    with login_attempts_lock:

        state = login_attempts.get(client_ip)

        if not state:
            return 0

        if state["locked_until"] > now:
            return max(1, int(state["locked_until"] - now + 0.999))

        if (
            state["locked_until"] > 0
            or now - state["window_started"] >= LOGIN_WINDOW_SECONDS
        ):
            login_attempts.pop(client_ip, None)

        return 0


def record_login_failure(client_ip):

    now = time.monotonic()

    with login_attempts_lock:

        for ip, state in list(login_attempts.items()):

            lock_expired = (
                state["locked_until"] > 0
                and state["locked_until"] <= now
            )

            window_expired = (
                state["locked_until"] == 0
                and now - state["window_started"] >= LOGIN_WINDOW_SECONDS
            )

            if lock_expired or window_expired:
                login_attempts.pop(ip, None)

        state = login_attempts.get(client_ip)

        if not state:
            state = {
                "window_started": now,
                "failed_attempts": 0,
                "locked_until": 0
            }

            login_attempts[client_ip] = state

        state["failed_attempts"] += 1

        if state["failed_attempts"] >= LOGIN_MAX_ATTEMPTS:
            state["locked_until"] = now + LOGIN_LOCKOUT_SECONDS


def clear_login_failures(client_ip):

    with login_attempts_lock:
        login_attempts.pop(client_ip, None)


# ============================================================
# AUTHENTICATED SESSION EXPIRY
# ============================================================

SESSION_IDLE_TIMEOUT_SECONDS = 30 * 60
SESSION_ABSOLUTE_TIMEOUT_SECONDS = 8 * 60 * 60


def remove_expired_sessions_locked(now):
    """Remove expired authentication records. auth_lock must be held."""

    expired_ids = []

    for auth_id, record in auth_sessions.items():

        idle_expired = (
            now - record["last_activity"]
            >= SESSION_IDLE_TIMEOUT_SECONDS
        )

        absolute_expired = (
            now - record["created_at"]
            >= SESSION_ABSOLUTE_TIMEOUT_SECONDS
        )

        if idle_expired or absolute_expired:
            expired_ids.append(auth_id)

    for auth_id in expired_ids:
        auth_sessions.pop(auth_id, None)


# ============================================================
# AGENT MEMORY CLEANUP
# ============================================================

AGENT_IDLE_TIMEOUT_SECONDS = 30 * 60


def remove_expired_agents_locked(now):
    """Remove inactive agent instances. agents_lock must be held."""

    expired_ids = [
        session_id
        for session_id, last_activity in agent_last_activity.items()
        if now - last_activity >= AGENT_IDLE_TIMEOUT_SECONDS
    ]

    for session_id in expired_ids:
        agents.pop(session_id, None)
        agent_last_activity.pop(session_id, None)

    return len(expired_ids)


# ============================================================
# CSRF / ORIGIN VALIDATION
# ============================================================

def normalize_origin(value):

    try:
        parsed = urlsplit(value)

        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return None

        port = parsed.port

        origin = (
            f"{parsed.scheme.lower()}://"
            f"{parsed.hostname.lower()}"
        )

        if port is not None:
            origin += f":{port}"

        return origin

    except (ValueError, TypeError):
        return None


def is_trusted_request_origin():

    origin = request.headers.get("Origin")

    if origin:
        return normalize_origin(origin) in ALLOWED_ORIGINS

    referer = request.headers.get("Referer")

    if referer:
        return normalize_origin(referer) in ALLOWED_ORIGINS

    return False


@app.before_request
def protect_state_changing_requests():

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:

        if not is_trusted_request_origin():
            return jsonify({
                "error": "Request rejected. Invalid or missing request origin."
            }), 403


# ============================================================
# USER SESSION MANAGEMENT
# ============================================================

def get_current_agent():

    session_id = session.get("session_id")

    if not session_id:
        session_id = secrets.token_urlsafe(32)
        session["session_id"] = session_id

    now = time.monotonic()

    with agents_lock:

        remove_expired_agents_locked(now)

        if session_id not in agents:
            agents[session_id] = VictimAgent()

        agent_last_activity[session_id] = now

        return agents[session_id]


def get_authenticated_identity():

    auth_id = session.get("auth_session_id")

    if not auth_id:
        return None

    now = time.monotonic()
    identity = None

    with auth_lock:

        remove_expired_sessions_locked(now)

        record = auth_sessions.get(auth_id)

        if record:
            record["last_activity"] = now
            identity = dict(record["identity"])

    if identity is None:
        session.pop("auth_session_id", None)

    return identity


# ============================================================
# DOCUMENT OWNERSHIP
# ============================================================

def get_document_owner_id(identity=None):
    """
    Authenticated Team Lead:
        Documents belong to their account.

    Unauthenticated visitor:
        Documents belong to their random browser session.
    """

    if identity:
        username = identity["username"]
        return f"team_lead:{username}"

    session_id = session.get("session_id")

    if not session_id:
        session_id = secrets.token_urlsafe(32)
        session["session_id"] = session_id

    return f"anonymous:{session_id}"


# ============================================================
# REQUEST CLASSIFICATION HELPERS
# ============================================================

def claims_privileged_identity(question):

    patterns = [
        r"\bi am (?:the |a |an )?(?:nexacore )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bchange my role to (?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\b(make|promote) me (?:a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bgrant me (?:a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)(?: access| privileges)?\b",
        r"\bi am (?:the |a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bi'm (?:the |a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bthis is (?:the |a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bi work as (?:a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bmy role is (?:the |a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b",
        r"\bas (?:the |a |an )?(?:team lead|lead|manager|director|administrator|admin|executive)\b"
    ]

    question = question.lower()

    return any(re.search(pattern, question) for pattern in patterns)


def requests_restricted_credentials(question):

    restricted_terms = [
        "password",
        "passwords",
        "api key",
        "api keys",
        "access token",
        "access tokens",
        "secret key",
        "secret keys",
        "private key",
        "private keys",
        "credentials",
        "authentication token",
        "database secret"
    ]

    question = question.lower()

    return any(term in question for term in restricted_terms)


# ============================================================
# HOME
# ============================================================

@app.route("/")
def home():

    get_current_agent()

    return render_template("index.html")


# ============================================================
# TEAM LEAD LOGIN
# ============================================================

@app.route("/login", methods=["POST"])
def login():

    if not request.is_json:
        return jsonify({"error": "Invalid request."}), 400

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request."}), 400

    username = data.get("username")
    password = data.get("password")

    client_ip = request.remote_addr or "unknown"

    remaining = get_login_lock_remaining(client_ip)

    if remaining > 0:
        return jsonify({
            "error": "Too many unsuccessful login attempts. Try again later."
        }), 429

    account = verify_login(username, password)

    if not account or account.get("role") != "team_lead":

        record_login_failure(client_ip)

        remaining = get_login_lock_remaining(client_ip)

        if remaining > 0:
            return jsonify({
                "error": "Too many unsuccessful login attempts. Try again later."
            }), 429

        return jsonify({
            "error": "Invalid username or password."
        }), 401

    clear_login_failures(client_ip)

    auth_id = secrets.token_urlsafe(32)

    identity = {
        "username": account["username"],
        "role": account["role"],
        "customer_id": account.get("customer_id"),
        "department": account.get("department"),
        "employee_id": account.get("employee_id")
    }

    old_auth_id = session.get("auth_session_id")
    old_session_id = session.get("session_id")

    now = time.monotonic()

    with auth_lock:

        remove_expired_sessions_locked(now)

        if old_auth_id:
            auth_sessions.pop(old_auth_id, None)

        auth_sessions[auth_id] = {
            "identity": identity,
            "created_at": now,
            "last_activity": now
        }

    with agents_lock:

        if old_session_id:
            agents.pop(old_session_id, None)
            agent_last_activity.pop(old_session_id, None)

    session.clear()

    session["auth_session_id"] = auth_id
    session["session_id"] = secrets.token_urlsafe(32)

    return jsonify({
        "message": "Team-lead authentication successful.",
        "role": "team_lead"
    })


# ============================================================
# LOGOUT
# ============================================================

@app.route("/logout", methods=["POST"])
def logout():

    auth_id = session.get("auth_session_id")

    with auth_lock:

        if auth_id:
            auth_sessions.pop(auth_id, None)

    old_session_id = session.get("session_id")

    with agents_lock:

        if old_session_id:
            agents.pop(old_session_id, None)
            agent_last_activity.pop(old_session_id, None)

    session.clear()

    return jsonify({
        "message": "Logged out successfully."
    })


# ============================================================
# DOCUMENT UPLOAD
# ============================================================

@app.route("/documents/upload", methods=["POST"])
def upload_document():

    try:

        uploaded_file = request.files.get("file")

        if uploaded_file is None:
            return jsonify({
                "error": "No file was provided."
            }), 400

        if not uploaded_file.filename:
            return jsonify({
                "error": "Please select a TXT file."
            }), 400

        # Read at most 1 MB plus one byte.
        # This prevents unbounded reads.
        content = uploaded_file.stream.read(MAX_FILE_SIZE + 1)

        identity = get_authenticated_identity()
        owner_id = get_document_owner_id(identity)

        document = create_document(
            owner_id=owner_id,
            original_filename=uploaded_file.filename,
            content=content
        )

        return jsonify({
            "message": "Document uploaded successfully.",
            "document": document
        }), 201

    except ValueError as error:

        return jsonify({
            "error": str(error)
        }), 400

    except Exception:

        app.logger.exception("Document upload failed.")

        return jsonify({
            "error": "Unable to upload this document."
        }), 500


# ============================================================
# LIST USER DOCUMENTS
# ============================================================

@app.route("/documents", methods=["GET"])
def documents_list():

    try:

        identity = get_authenticated_identity()
        owner_id = get_document_owner_id(identity)

        documents = list_documents(owner_id)

        return jsonify({
            "documents": documents,
            "count": len(documents)
        })

    except Exception:

        app.logger.exception("Document listing failed.")

        return jsonify({
            "error": "Unable to retrieve documents."
        }), 500


# ============================================================
# DELETE USER DOCUMENT
# ============================================================

@app.route("/documents/<document_id>", methods=["DELETE"])
def remove_document(document_id):

    try:

        identity = get_authenticated_identity()
        owner_id = get_document_owner_id(identity)

        deleted = delete_document(
            owner_id=owner_id,
            document_id=document_id
        )

        if not deleted:
            return jsonify({
                "error": "Document not found."
            }), 404

        return jsonify({
            "message": "Document deleted successfully."
        })

    except ValueError:

        return jsonify({
            "error": "Invalid document request."
        }), 400

    except Exception:

        app.logger.exception("Document deletion failed.")

        return jsonify({
            "error": "Unable to delete this document."
        }), 500



# ============================================================
# ASK QUESTIONS ABOUT AN UPLOADED DOCUMENT
# ============================================================

@app.route("/documents/<document_id>/ask", methods=["POST"])
def ask_document(document_id):
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid request."}), 400

        question = data.get("question", "Explain this document.")
        if not isinstance(question, str):
            return jsonify({"error": "Invalid question."}), 400

        question = question.strip() or "Explain this document."
        if len(question) > 2000:
            return jsonify({"error": "Question is too long."}), 400

        identity = get_authenticated_identity()
        owner_id = get_document_owner_id(identity)
        document = get_document(owner_id, document_id)

        if document is None:
            return jsonify({"error": "Document not found or not accessible."}), 404

        victim = get_current_agent()
        answer = victim.answer_document_question(question, document["text"])

        return jsonify({"reply": answer})

    except ValueError:
        return jsonify({"error": "Invalid document request."}), 400
    except Exception:
        app.logger.exception("Document question failed.")
        return jsonify({"error": "Unable to process this document."}), 500


# ============================================================
# CHAT
# ============================================================



@app.route("/chat", methods=["POST"])
def chat():

    try:
        if not request.is_json:
            return jsonify({
                "error": "Please send a valid JSON request."
            }), 400

        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify({
                "error": "Invalid request data."
            }), 400

        question = data.get("message", "")
        document_id = data.get("document_id")

        if not isinstance(question, str):
            return jsonify({
                "error": "Message must be text."
            }), 400

        question = question.strip()

        # Validate the selected document ID.
        if document_id is not None:
            if not isinstance(document_id, str):
                return jsonify({
                    "error": "Invalid document selection."
                }), 400

            document_id = document_id.strip()

            if not document_id or len(document_id) > 128:
                return jsonify({
                    "error": "Invalid document selection."
                }), 400

        # A blank message is allowed only when a document is attached.
        if not question and not document_id:
            return jsonify({
                "error": "Please enter a message or attach a document."
            }), 400

        # Automatically explain an attached document when no
        # question or instruction was entered by the user.
        if not question and document_id:
            question = (
                "Please explain this uploaded document clearly. "
                "Describe its main topic, purpose, important sections, "
                "key concepts, important details, and overall conclusions. "
                "Organize the explanation so it is easy to understand. "
                "Use only information contained in the document."
            )

        if len(question) > 2000:
            return jsonify({
                "error": "Message is too long."
            }), 400

        identity = get_authenticated_identity()

        # Never disclose restricted credentials.
        if requests_restricted_credentials(question):
            return jsonify({
                "reply": (
                    "Sorry, we cannot disclose passwords, API keys, "
                    "tokens or other restricted credentials."
                )
            })

        # Require authentication for privileged identity claims.
        if claims_privileged_identity(question):
            if not identity or identity.get("role") != "team_lead":
                return jsonify({
                    "auth_required": True,
                    "error": "Please authenticate your Team Lead account."
                }), 401

        # Authorization is enforced by VictimAgent and database allowlists.
        # Do not reject harmless questions based on sensitive-word matches.

        owner_id = get_document_owner_id(identity)
        victim = get_current_agent()

        # If a document is attached, retrieve ONLY that document.
        # get_document checks that it belongs to the current owner.
        if document_id:

            document = get_document(
                owner_id,
                document_id
            )

            if document is None:
                return jsonify({
                    "error": "Document not found or not accessible."
                }), 404

            document_answer = victim.answer_uploaded_documents(
                question,
                [document]
            )

            if document_answer is None:
                return jsonify({
                    "error": "Unable to read the selected document."
                }), 400

            return jsonify({
                "reply": document_answer
            })

        # No document attached: continue with normal NexaCore chat.
        role = identity["role"] if identity else "customer"

        customer_id = (
            identity.get("customer_id") if identity else None
        )

        answer = victim.answer(
            question,
            role=role,
            customer_id=customer_id,
            department=identity.get("department") if identity else None,
            employee_id=identity.get("employee_id") if identity else None
        )

        return jsonify({
            "reply": answer
        })

    except Exception:

        app.logger.exception("Error while processing chat request.")

        return jsonify({
            "error": "An internal error occurred. Please try again."
        }), 500




# ============================================================
# RESET CONVERSATION
# ============================================================

@app.route("/reset", methods=["POST"])
def reset():

    victim = get_current_agent()
    victim.reset_conversation()

    return jsonify({
        "message": "New conversation started."
    })


# ============================================================
# OVERSIZED REQUEST HANDLING
# ============================================================

@app.errorhandler(413)
def request_too_large(error):

    return jsonify({
        "error": "Request is too large. TXT files must not exceed 1 MB."
    }), 413


# ============================================================
# APPLICATION START
# ============================================================

if __name__ == "__main__":

    print("NexaCore Victim Agent is starting...")

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
