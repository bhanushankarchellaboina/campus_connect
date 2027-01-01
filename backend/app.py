import os
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, g, jsonify, request
from postgrest import APIError
from supabase import Client, create_client

load_dotenv()

app = Flask(__name__)

supabase_url = os.environ.get("SUPABASE_URL")
supabase_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY")
if not supabase_url or not supabase_key:
    raise RuntimeError("SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY must be set")

supabase: Client = create_client(supabase_url, supabase_key)


def authenticated(fn):
    """Validate the Supabase access token and use it for all DB queries."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        authorization = request.headers.get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return jsonify({"error": "Sign in to continue"}), 401
        client = create_client(supabase_url, supabase_key)
        try:
            result = client.auth.get_user(token)
        except Exception:
            return jsonify({"error": "Your session is invalid or expired. Sign in again."}), 401
        if not result or not result.user:
            return jsonify({"error": "Your session is invalid or expired. Sign in again."}), 401
        client.postgrest.auth(token)
        g.db = client
        g.user = result.user
        try:
            profile = client.table("profiles").select("role,display_name,student_id,department").eq("user_id", str(result.user.id)).limit(1).execute()
        except APIError:
            return jsonify({"error": "CampusConnect account tables are not ready. Apply migration 002_auth_and_authorization.sql in Supabase."}), 503
        g.profile = profile.data[0] if profile.data else {"role": "student"}
        return fn(*args, **kwargs)
    return wrapped


def roles_required(*roles):
    def decorate(fn):
        @wraps(fn)
        @authenticated
        def wrapped(*args, **kwargs):
            if g.profile.get("role") not in roles:
                return jsonify({"error": "Your account does not have permission to do that"}), 403
            return fn(*args, **kwargs)
        return wrapped
    return decorate


def db():
    return getattr(g, "db", supabase)


@app.after_request
def add_cors_headers(response):
    # Public API: allow browser clients hosted on any origin.
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Max-Age"] = "86400"
    return response


def api_error(error, status=500):
    return jsonify({"error": str(getattr(error, "message", error))}), status


def required_value(source, name):
    value = source.get(name)
    return value.strip() if isinstance(value, str) else value


@app.get("/")
def index():
    return jsonify({"service": "Campus Connect API", "status": "ok", "supabase": "not_checked", "endpoints": [
        "GET /api/events",
        "GET/PATCH /api/me/profile (authenticated)",
        "GET /api/events/<id>",
        "POST /api/events",
        "PUT/PATCH /api/events/<id>",
        "DELETE /api/events/<id>",
        "POST /api/registrations",
        "DELETE /api/registrations/<event_id> (authenticated)",
        "GET /api/me/registrations (authenticated)",
        "GET /api/events/<id>/registrations (organizer/admin)",
    ]})


@app.get("/health")
def health():
    """Check the API process and its required Supabase tables."""
    try:
        # A bounded, read-only query verifies credentials, connectivity, and
        # access to the events table without exposing any database contents.
        supabase.table("events").select("id").limit(1).execute()
        supabase.rpc("get_event_counts").execute()
        return jsonify({"status": "ok", "supabase": "connected", "auth_schema": "ready"})
    except APIError as error:
        app.logger.warning("Supabase health check failed: %s", getattr(error, "message", error))
        return jsonify({"status": "error", "supabase": "unavailable", "auth_schema": "not_ready"}), 503
    except Exception:
        app.logger.exception("Supabase health check failed")
        return jsonify({"status": "error", "supabase": "unavailable", "auth_schema": "not_ready"}), 503


@app.get("/api/events")
def list_events():
    try:
        response = db().table("events").select("*").execute()
        rows = response.data
        # This aggregate RPC returns no attendee data and is safe for public use.
        registration_response = db().rpc("get_event_counts").execute()
        counts = {str(row["event_id"]): int(row["registration_count"]) for row in registration_response.data}
        return jsonify([{**event, "registered_count": counts.get(str(event.get("id")), 0)} for event in rows])
    except APIError as error:
        return api_error(error)


@app.get("/api/events/<event_id>")
def get_event(event_id):
    try:
        response = (
            db().table("events")
            .select("*")
            .eq("id", event_id)
            .limit(1)
            .execute()
        )
        if not response.data:
            return jsonify({"error": "Event not found"}), 404
        return jsonify(response.data[0])
    except APIError as error:
        return api_error(error)


@app.post("/api/registrations")
@authenticated
def create_registration():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    event_id = required_value(payload, "event_id")
    user_id = str(g.user.id)
    if not event_id:
        return jsonify({"error": "event_id is required"}), 400

    try:
        # The database function locks the event row and performs the duplicate,
        # status, and capacity checks in one transaction.
        response = db().rpc("register_for_event", {
            "p_event_id": event_id,
            "p_user_id": user_id,
            "p_student_name": g.profile.get("display_name"),
            "p_student_id": g.profile.get("student_id"),
            "p_email": g.user.email,
            "p_department": g.profile.get("department"),
        }).execute()
        row = response.data
        return jsonify(row[0] if isinstance(row, list) and row else row), 201
    except APIError as error:
        if getattr(error, "code", None) == "23505":
            return jsonify({"error": "Registration already exists"}), 409
        message = str(getattr(error, "message", error))
        if "Could not find the function public.register_for_event" in message:
            return jsonify({
                "error": "Supabase is missing the registration function. Apply backend/migrations/001_event_capacity_and_profiles.sql in the Supabase SQL Editor, then retry."
            }), 503
        if "EVENT_FULL" in message:
            return jsonify({"error": "This event is full"}), 409
        if "EVENT_CLOSED" in message:
            return jsonify({"error": "Registration is closed for this event"}), 409
        if "ALREADY_REGISTERED" in message:
            return jsonify({"error": "Registration already exists"}), 409
        if "EVENT_NOT_FOUND" in message:
            return jsonify({"error": "Event not found"}), 404
        return api_error(error)


@app.delete("/api/registrations/<event_id>")
@authenticated
def delete_registration(event_id):
    try:
        db().rpc("cancel_event_registration", {
            "p_event_id": event_id,
            "p_user_id": str(g.user.id),
        }).execute()
        return jsonify({"deleted": True})
    except APIError as error:
        message = str(getattr(error, "message", error))
        if "REGISTRATION_NOT_FOUND" in message:
            return jsonify({"error": "Registration not found for this student and event"}), 404
        if "EVENT_NOT_FOUND" in message:
            return jsonify({"error": "Event not found"}), 404
        return api_error(error)


@app.post("/api/events")
@roles_required("organizer", "admin")
def create_event():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    required = ("name", "event_date", "venue", "capacity")
    if any(payload.get(key) in (None, "") for key in required):
        return jsonify({"error": "name, event_date, venue, and capacity are required"}), 400
    try:
        # The existing Supabase events table uses `title` as its required
        # column. The form calls this field `name`, so translate it at the API
        # boundary instead of inserting a nullable `name` beside `title`.
        event = {key: payload.get(key) for key in (
            "description", "category", "event_date", "time", "venue",
            "capacity") if key in payload}
        event["title"] = required_value(payload, "name")
        event["owner_id"] = str(g.user.id)
        event["organizer_id"] = str(g.user.id)
        event["organizer"] = g.profile.get("display_name") or g.user.email or "Campus organizer"
        event["status"] = event.get("status") or "open"
        event["capacity"] = int(event["capacity"])
        if event["capacity"] < 1:
            return jsonify({"error": "capacity must be greater than zero"}), 400
        response = db().table("events").insert(event).execute()
        return jsonify(response.data[0]), 201
    except (APIError, ValueError) as error:
        return api_error(error)


@app.route("/api/events/<event_id>", methods=["PUT", "PATCH"])
@roles_required("organizer", "admin")
def update_event(event_id):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    allowed = {"description", "category", "event_date", "time", "venue", "capacity", "status"}
    updates = {key: value for key, value in payload.items() if key in allowed}
    if "name" in payload:
        updates["title"] = required_value(payload, "name")
    try:
        if "capacity" in updates:
            updates["capacity"] = int(updates["capacity"])
            capacity = updates.pop("capacity")
            if capacity < 1:
                return jsonify({"error": "capacity must be greater than zero"}), 400
            db().rpc("set_event_capacity", {
                "p_event_id": event_id, "p_capacity": capacity
            }).execute()
        response = db().table("events").update(updates).eq("id", event_id).execute() if updates else db().table("events").select("*").eq("id", event_id).limit(1).execute()
        if not response.data:
            return jsonify({"error": "Event not found"}), 404
        return jsonify(response.data[0])
    except ValueError as error:
        return api_error(error)
    except APIError as error:
        message = str(getattr(error, "message", error))
        if "CAPACITY_BELOW_REGISTRATIONS" in message:
            return jsonify({"error": "Capacity cannot be lower than the current registration count"}), 409
        if "FORBIDDEN" in message:
            return jsonify({"error": "This event belongs to another organizer"}), 403
        if "EVENT_NOT_FOUND" in message:
            return jsonify({"error": "Event not found"}), 404
        return api_error(error)


@app.delete("/api/events/<event_id>")
@roles_required("organizer", "admin")
def delete_event(event_id):
    try:
        db().rpc("delete_event", {"p_event_id": event_id}).execute()
        return jsonify({"deleted": True})
    except APIError as error:
        message = str(getattr(error, "message", error))
        if "EVENT_NOT_FOUND" in message:
            return jsonify({"error": "Event not found"}), 404
        if "FORBIDDEN" in message:
            return jsonify({"error": "This event belongs to another organizer"}), 403
        return api_error(error)


@app.get("/api/me/registrations")
@authenticated
def list_my_registrations():
    user_id = str(g.user.id)
    try:
        response = (
            db().table("registrations")
            .select("*")
            .eq("user_id", user_id)
            .execute()
        )
        return jsonify(response.data)
    except APIError as error:
        return api_error(error)


@app.get("/api/events/<event_id>/registrations")
@roles_required("organizer", "admin")
def list_event_registrations(event_id):
    try:
        event_response = (
            db().table("events")
            .select("id")
            .eq("id", event_id)
            .limit(1)
            .execute()
        )
        if not event_response.data:
            return jsonify({"error": "Event not found"}), 404
        event = event_response.data[0]
        if g.profile.get("role") != "admin" and str(event.get("owner_id") or "") != str(g.user.id):
            return jsonify({"error": "Event does not belong to this organizer"}), 403

        response = (
            db().table("registrations")
            .select("*")
            .eq("event_id", event_id)
            .execute()
        )
        return jsonify(response.data)
    except APIError as error:
        return api_error(error)


@app.route("/api/me/profile", methods=["GET", "PATCH"])
@authenticated
def my_profile():
    if request.method == "GET":
        return jsonify({**g.profile, "user_id": str(g.user.id), "email": g.user.email})
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    updates = {key: payload[key].strip() for key in ("display_name", "student_id", "department") if isinstance(payload.get(key), str)}
    if not updates:
        return jsonify({"error": "No profile fields were provided"}), 400
    try:
        response = db().table("profiles").update(updates).eq("user_id", str(g.user.id)).execute()
        return jsonify(response.data[0] if response.data else {**g.profile, **updates})
    except APIError as error:
        return api_error(error)


@app.errorhandler(404)
def not_found(_error):
    return jsonify({"error": "Endpoint not found"}), 404


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true",
    )
