import os

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from postgrest import APIError
from supabase import Client, create_client

load_dotenv()

app = Flask(__name__)

supabase_url = os.environ.get("SUPABASE_URL")
supabase_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY")
if not supabase_url or not supabase_key:
    raise RuntimeError("SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY must be set")

supabase: Client = create_client(supabase_url, supabase_key)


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
    return jsonify({"service": "Campus Connect API", "endpoints": [
        "GET /api/events",
        "GET /api/events/<id>",
        "POST /api/events",
        "PUT/PATCH /api/events/<id>",
        "DELETE /api/events/<id>",
        "POST /api/registrations",
        "DELETE /api/registrations/<event_id>/<user_id>",
        "GET /api/me/registrations?user_id=<id>",
        "GET /api/events/<id>/registrations?organizer_id=<id>",
    ]})


@app.get("/api/events")
def list_events():
    try:
        response = supabase.table("events").select("*").execute()
        rows = response.data
        # Counts are calculated from the registrations table so the UI does not
        # depend on a potentially stale denormalized counter.
        registration_response = supabase.table("registrations").select("event_id").execute()
        counts = {}
        for registration in registration_response.data:
            key = str(registration.get("event_id"))
            counts[key] = counts.get(key, 0) + 1
        return jsonify([{**event, "registered_count": counts.get(str(event.get("id")), 0)} for event in rows])
    except APIError as error:
        return api_error(error)


@app.get("/api/events/<event_id>")
def get_event(event_id):
    try:
        response = (
            supabase.table("events")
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
def create_registration():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    event_id = required_value(payload, "event_id")
    user_id = required_value(payload, "user_id")
    if not event_id or not user_id:
        return jsonify({"error": "event_id and user_id are required"}), 400

    try:
        # The database function locks the event row and performs the duplicate,
        # status, and capacity checks in one transaction.
        response = supabase.rpc("register_for_event", {
            "p_event_id": event_id,
            "p_user_id": user_id,
            "p_student_name": required_value(payload, "student_name"),
            "p_student_id": required_value(payload, "student_id"),
            "p_email": required_value(payload, "email"),
            "p_department": required_value(payload, "department"),
        }).execute()
        row = response.data
        return jsonify(row[0] if isinstance(row, list) and row else row), 201
    except APIError as error:
        if getattr(error, "code", None) == "23505":
            return jsonify({"error": "Registration already exists"}), 409
        message = str(getattr(error, "message", error))
        if "registrations_user_id_fkey" in message:
            return jsonify({
                "error": "This app uses profiles without Supabase Auth. Run the updated migration to remove the registrations_user_id_fkey constraint, then retry."
            }), 409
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


@app.delete("/api/registrations/<event_id>/<user_id>")
def delete_registration(event_id, user_id):
    try:
        supabase.rpc("cancel_event_registration", {
            "p_event_id": event_id,
            "p_user_id": user_id,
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
def create_event():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    required = ("name", "event_date", "venue", "capacity", "organizer_id", "organizer")
    if any(payload.get(key) in (None, "") for key in required):
        return jsonify({"error": "name, event_date, venue, capacity, organizer_id, and organizer are required"}), 400
    try:
        event = {key: payload.get(key) for key in (
            "name", "description", "category", "event_date", "time", "venue",
            "capacity", "organizer_id", "organizer", "status") if key in payload}
        event["status"] = event.get("status") or "open"
        event["capacity"] = int(event["capacity"])
        if event["capacity"] < 1:
            return jsonify({"error": "capacity must be greater than zero"}), 400
        response = supabase.table("events").insert(event).execute()
        return jsonify(response.data[0]), 201
    except (APIError, ValueError) as error:
        return api_error(error)


@app.route("/api/events/<event_id>", methods=["PUT", "PATCH"])
def update_event(event_id):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    allowed = {"name", "description", "category", "event_date", "time", "venue", "capacity", "organizer", "organizer_id", "status"}
    updates = {key: value for key, value in payload.items() if key in allowed}
    try:
        if "capacity" in updates:
            updates["capacity"] = int(updates["capacity"])
            capacity = updates.pop("capacity")
            if capacity < 1:
                return jsonify({"error": "capacity must be greater than zero"}), 400
            supabase.rpc("set_event_capacity", {
                "p_event_id": event_id, "p_capacity": capacity
            }).execute()
        response = supabase.table("events").update(updates).eq("id", event_id).execute() if updates else supabase.table("events").select("*").eq("id", event_id).limit(1).execute()
        if not response.data:
            return jsonify({"error": "Event not found"}), 404
        return jsonify(response.data[0])
    except ValueError as error:
        return api_error(error)
    except APIError as error:
        message = str(getattr(error, "message", error))
        if "CAPACITY_BELOW_REGISTRATIONS" in message:
            return jsonify({"error": "Capacity cannot be lower than the current registration count"}), 409
        if "EVENT_NOT_FOUND" in message:
            return jsonify({"error": "Event not found"}), 404
        return api_error(error)


@app.delete("/api/events/<event_id>")
def delete_event(event_id):
    try:
        found = supabase.table("events").select("id").eq("id", event_id).limit(1).execute()
        if not found.data:
            return jsonify({"error": "Event not found"}), 404
        # Clear children explicitly so this works with schemas without ON DELETE CASCADE.
        supabase.table("registrations").delete().eq("event_id", event_id).execute()
        supabase.table("events").delete().eq("id", event_id).execute()
        return jsonify({"deleted": True})
    except APIError as error:
        return api_error(error)


@app.get("/api/me/registrations")
def list_my_registrations():
    # No session/authentication is used; callers provide the user_id to filter by.
    user_id = request.args.get("user_id", "").strip()
    if not user_id:
        return jsonify({"error": "user_id query parameter is required"}), 400
    try:
        response = (
            supabase.table("registrations")
            .select("*")
            .eq("user_id", user_id)
            .execute()
        )
        return jsonify(response.data)
    except APIError as error:
        return api_error(error)


@app.get("/api/events/<event_id>/registrations")
def list_event_registrations(event_id):
    # This list is public because the requested API has no authentication or authorization.
    try:
        event_response = (
            supabase.table("events")
            .select("id")
            .eq("id", event_id)
            .limit(1)
            .execute()
        )
        if not event_response.data:
            return jsonify({"error": "Event not found"}), 404
        organizer_id = request.args.get("organizer_id", "").strip()
        event = event_response.data[0]
        if organizer_id and str(event.get("organizer_id") or "") != organizer_id:
            return jsonify({"error": "Event does not belong to this organizer"}), 403

        response = (
            supabase.table("registrations")
            .select("*")
            .eq("event_id", event_id)
            .execute()
        )
        return jsonify(response.data)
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
