"""
Shortcut Bridge: a self-hosted IFTTT replacement.

Siri Shortcut  --HTTPS-->  this Lambda (Function URL)
                              |
                              v  ChangeReport (Alexa Event Gateway)
                   virtual contact sensor "Trigger <name>"
                              |
                              v
                     Alexa Routine ("When Trigger <name> opens")

The same Lambda is also the backend of a private Alexa Smart Home skill, which
is how the virtual sensors show up in your Alexa app.

Environment variables
---------------------
TRIGGERS             Comma-separated trigger names, e.g. "goodnight,movie time,leaving"
WEBHOOK_SECRET       Long random string; Shortcuts must send it in the X-Shortcut-Key header
ALEXA_CLIENT_ID      Skill console > Permissions > Send Alexa Events > Client ID
ALEXA_CLIENT_SECRET  Skill console > Permissions > Send Alexa Events > Client Secret
TABLE_NAME           DynamoDB table (partition key "pk", type String)
ALEXA_REGION         NA (default), EU or FE
RESET_SECONDS        Seconds the sensor stays "open" before closing again (default 3)

No third-party packages: only the Python standard library and boto3 (built into Lambda).
"""

import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3

# --------------------------------------------------------------------------- config

TRIGGERS = [t.strip() for t in os.environ.get("TRIGGERS", "").split(",") if t.strip()]
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
ALEXA_CLIENT_ID = os.environ.get("ALEXA_CLIENT_ID", "")
ALEXA_CLIENT_SECRET = os.environ.get("ALEXA_CLIENT_SECRET", "")
TABLE_NAME = os.environ.get("TABLE_NAME", "shortcut-bridge")
RESET_SECONDS = float(os.environ.get("RESET_SECONDS", "3"))

EVENT_GATEWAYS = {
    "NA": "https://api.amazonalexa.com/v3/events",
    "EU": "https://api.eu.amazonalexa.com/v3/events",
    "FE": "https://api.fe.amazonalexa.com/v3/events",
}
EVENT_GATEWAY = EVENT_GATEWAYS.get(os.environ.get("ALEXA_REGION", "NA").upper(), EVENT_GATEWAYS["NA"])
LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"

_table = boto3.resource("dynamodb").Table(TABLE_NAME)
TOKEN_KEY = "alexa-event-tokens"


def slug(name):
    """'Movie Time' -> 'movie-time' (valid Alexa endpointId and URL path)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


TRIGGER_BY_SLUG = {slug(t): t for t in TRIGGERS}


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S.00Z", time.gmtime())


# --------------------------------------------------------------------------- entry point

def lambda_handler(event, context):
    if "directive" in event:  # called by Alexa
        return handle_alexa(event["directive"])
    if "requestContext" in event:  # called through the Lambda Function URL
        return handle_webhook(event)
    return {"error": "unrecognised event"}


# --------------------------------------------------------------------------- webhook (Siri)

def http_response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def handle_webhook(event):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get("x-shortcut-key", "")
    if not WEBHOOK_SECRET or not hmac.compare_digest(supplied.encode(), WEBHOOK_SECRET.encode()):
        return http_response(401, {"ok": False, "error": "bad or missing X-Shortcut-Key"})

    # Trigger name comes from the path (/goodnight) or a JSON body {"trigger": "goodnight"}.
    name = (event.get("rawPath") or "/").strip("/")
    if not name and event.get("body"):
        body = event["body"]
        if event.get("isBase64Encoded"):
            import base64
            body = base64.b64decode(body).decode()
        try:
            name = str(json.loads(body).get("trigger", ""))
        except (ValueError, AttributeError):
            name = ""

    if not name:  # health check: list triggers and whether Alexa is linked
        return http_response(200, {
            "ok": True,
            "triggers": sorted(TRIGGER_BY_SLUG),
            "alexa_linked": load_tokens() is not None,
        })

    endpoint_id = slug(urllib.parse.unquote(name))
    if endpoint_id not in TRIGGER_BY_SLUG:
        return http_response(404, {"ok": False, "error": f"unknown trigger '{name}'",
                                   "triggers": sorted(TRIGGER_BY_SLUG)})

    try:
        send_change_report(endpoint_id, "DETECTED")
        time.sleep(RESET_SECONDS)
        send_change_report(endpoint_id, "NOT_DETECTED")
    except Exception as exc:  # surface the reason to the Shortcut
        print("trigger failed:", repr(exc))
        return http_response(502, {"ok": False, "error": str(exc)})

    return http_response(200, {"ok": True, "triggered": TRIGGER_BY_SLUG[endpoint_id]})


# --------------------------------------------------------------------------- Alexa directives

def alexa_header(namespace, name, correlation_token=None):
    header = {"namespace": namespace, "name": name, "payloadVersion": "3",
              "messageId": str(uuid.uuid4())}
    if correlation_token:
        header["correlationToken"] = correlation_token
    return header


def handle_alexa(directive):
    header = directive["header"]
    namespace, name = header["namespace"], header["name"]
    print("directive:", namespace, name)

    if namespace == "Alexa.Authorization" and name == "AcceptGrant":
        return accept_grant(directive)
    if namespace == "Alexa.Discovery" and name == "Discover":
        return discover()
    if namespace == "Alexa" and name == "ReportState":
        return report_state(directive)

    return {"event": {
        "header": alexa_header("Alexa", "ErrorResponse", header.get("correlationToken")),
        "endpoint": directive.get("endpoint", {}),
        "payload": {"type": "INVALID_DIRECTIVE", "message": f"Unsupported: {namespace}.{name}"},
    }}


def accept_grant(directive):
    code = directive["payload"]["grant"]["code"]
    try:
        tokens = lwa_token_request({"grant_type": "authorization_code", "code": code})
        save_tokens(tokens)
    except Exception as exc:
        print("AcceptGrant failed:", repr(exc))
        return {"event": {
            "header": alexa_header("Alexa.Authorization", "ErrorResponse"),
            "payload": {"type": "ACCEPT_GRANT_FAILED", "message": str(exc)[:200]},
        }}
    return {"event": {
        "header": alexa_header("Alexa.Authorization", "AcceptGrant.Response"),
        "payload": {},
    }}


def discover():
    endpoints = []
    for endpoint_id, name in TRIGGER_BY_SLUG.items():
        endpoints.append({
            "endpointId": endpoint_id,
            "manufacturerName": "Shortcut Bridge",
            "friendlyName": f"Trigger {name}",
            "description": "Virtual sensor fired by a Siri Shortcut",
            "displayCategories": ["CONTACT_SENSOR"],
            "capabilities": [
                {"type": "AlexaInterface", "interface": "Alexa.ContactSensor", "version": "3",
                 "properties": {"supported": [{"name": "detectionState"}],
                                "proactivelyReported": True, "retrievable": True}},
                {"type": "AlexaInterface", "interface": "Alexa.EndpointHealth", "version": "3",
                 "properties": {"supported": [{"name": "connectivity"}],
                                "proactivelyReported": True, "retrievable": True}},
                {"type": "AlexaInterface", "interface": "Alexa", "version": "3"},
            ],
        })
    return {"event": {"header": alexa_header("Alexa.Discovery", "Discover.Response"),
                      "payload": {"endpoints": endpoints}}}


def state_properties(detection_state):
    ts = now_iso()
    return [
        {"namespace": "Alexa.ContactSensor", "name": "detectionState", "value": detection_state,
         "timeOfSample": ts, "uncertaintyInMilliseconds": 0},
        {"namespace": "Alexa.EndpointHealth", "name": "connectivity", "value": {"value": "OK"},
         "timeOfSample": ts, "uncertaintyInMilliseconds": 0},
    ]


def report_state(directive):
    endpoint = directive["endpoint"]
    return {
        "event": {
            "header": alexa_header("Alexa", "StateReport", directive["header"].get("correlationToken")),
            "endpoint": endpoint,
            "payload": {},
        },
        # Sensors are only "open" for a few seconds, so the resting state is closed.
        "context": {"properties": state_properties("NOT_DETECTED")},
    }


# --------------------------------------------------------------------------- Event Gateway

def send_change_report(endpoint_id, detection_state):
    sensor, health = state_properties(detection_state)
    message = {
        "event": {
            "header": alexa_header("Alexa", "ChangeReport"),
            "endpoint": {"scope": {"type": "BearerToken", "token": get_access_token()},
                         "endpointId": endpoint_id},
            "payload": {"change": {"cause": {"type": "PHYSICAL_INTERACTION"},
                                   "properties": [sensor]}},
        },
        "context": {"properties": [health]},
    }
    req = urllib.request.Request(
        EVENT_GATEWAY,
        data=json.dumps(message).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + message["event"]["endpoint"]["scope"]["token"]},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            print("ChangeReport", endpoint_id, detection_state, resp.status)
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"Alexa Event Gateway {err.code}: {err.read().decode()[:300]}")


# --------------------------------------------------------------------------- tokens

def lwa_token_request(fields):
    if not ALEXA_CLIENT_ID or not ALEXA_CLIENT_SECRET:
        raise RuntimeError("ALEXA_CLIENT_ID / ALEXA_CLIENT_SECRET are not set")
    data = urllib.parse.urlencode(dict(fields, client_id=ALEXA_CLIENT_ID,
                                       client_secret=ALEXA_CLIENT_SECRET)).encode()
    req = urllib.request.Request(LWA_TOKEN_URL, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"Login with Amazon {err.code}: {err.read().decode()[:300]}")


def save_tokens(tokens, old_refresh=None):
    _table.put_item(Item={
        "pk": TOKEN_KEY,
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token") or old_refresh,
        "expires_at": int(time.time()) + int(tokens.get("expires_in", 3600)),
    })


def load_tokens():
    return _table.get_item(Key={"pk": TOKEN_KEY}).get("Item")


def get_access_token():
    item = load_tokens()
    if not item:
        raise RuntimeError("Alexa not linked yet: enable the skill in the Alexa app first")
    if int(item["expires_at"]) - 60 > time.time():
        return item["access_token"]
    tokens = lwa_token_request({"grant_type": "refresh_token",
                                "refresh_token": item["refresh_token"]})
    save_tokens(tokens, old_refresh=item["refresh_token"])
    return tokens["access_token"]
