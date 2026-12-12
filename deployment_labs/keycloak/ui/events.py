"""Translate allowlisted Keycloak and demo log fields into a bounded activity timeline."""

import hashlib
import json
import re
import subprocess

from .scenarios import WORKFLOWS


CLIENTS = {client: key for key, workflow in WORKFLOWS.items() for client in workflow["clients"]}
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{9}Z")
FIELD = re.compile(r'(?:^|, )([A-Za-z_]+)="([^"]*)"')
KEYCLOAK = {
    "LOGIN": ("Sign-in", "Keycloak accepted the user or an existing session."),
    "CODE_TO_TOKEN": ("Token exchange", "Keycloak exchanged the authorization code for tokens."),
    "CLIENT_LOGIN": ("Service grant", "Keycloak authenticated the service client and issued an access token."),
    "LOGOUT": ("Sign-out", "Keycloak ended the browser session."),
}
ERRORS = {
    "invalid_user_credentials": "Keycloak rejected the supplied credentials.",
    "user_not_found": "The username was not found in this realm.",
    "user_disabled": "The user is disabled in this realm.",
    "invalid_client_credentials": "Keycloak rejected the service credentials.",
    "login_required": "The request needed an active sign-in session.",
    "expired_code": "The sign-in request expired.",
    "invalid_code": "Keycloak rejected the authorization code.",
}
DEMO = {
    "CODE_REQUEST": ("Request", "The client requested an authorization code with a PKCE challenge."),
    "SILENT_REQUEST": ("Request", "App B requested its own code with prompt=none."),
    "AUTHN_REQUEST": ("Request", "The service provider sent a SAML AuthnRequest."),
    "SERVICE_REQUEST": ("Request", "The service requested a token with the client credentials grant."),
    "IDENTITY_VERIFIED": ("Identity", "The client verified the ID token and matched the access token."),
    "SESSION_REUSED": ("Identity", "App B verified its own tokens and matched App A’s session."),
    "SERVICE_VERIFIED": ("Identity", "The client verified its access token for the reports API."),
    "ASSERTION_VERIFIED": ("Identity", "The service provider verified both SAML signatures and the request ID."),
    "VERIFICATION_FAILED": ("Verification", "The client could not verify the response. No access was granted."),
    "LOGIN_REQUIRED": ("Sign-in", "App B could not sign in silently. Sign in to App A first."),
    "API_ERROR": ("Authorization", "The client received no valid decision from the reports API."),
}
PERMISSIONS = {"report-reader", "report-publisher", "reports.read", "reports.publish", "Valid access token"}


def subject(value):
    if value in ("lab-service", "service-account-lab-service"):
        return "lab-service"
    return value if value in ("alice", "bob") else ""


def keycloak_event(record, realm):
    if record.get("loggerName") != "org.keycloak.events" or not isinstance(record.get("message"), str):
        return None
    fields = dict(FIELD.findall(record["message"]))
    client, event = fields.get("clientId"), fields.get("type", "")
    kind = event.removesuffix("_ERROR")
    if fields.get("realmName") != realm or client not in CLIENTS or kind not in KEYCLOAK:
        return None
    stage, text = KEYCLOAK[kind]
    error = fields.get("error")
    failed = bool(error) or event.endswith("_ERROR")
    if failed:
        text = ERRORS.get(error, "Keycloak rejected this request. Check the client and sign-in settings.")
    elif client == "lab-saml" and kind == "LOGIN":
        text = "Keycloak accepted the SAML login. The service provider still has to verify the assertion."
    sid = fields.get("sessionId", "")
    session = hashlib.sha256(sid.encode()).hexdigest()[:10] if sid and sid != "null" else ""
    # Do not forward the original message, redirect URI, IDs, arbitrary names or exception text.
    details = {key: fields[key] for key, allowed in (
        ("auth_method", ("openid-connect", "saml")), ("auth_type", ("code",)),
        ("grant_type", ("authorization_code", "client_credentials")), ("error", ERRORS),
    ) if fields.get(key) in allowed}
    if "reports.read" in fields.get("scope", "").split():
        details["scope"] = "reports.read"
    return {"source": "Keycloak", "client": client, "event": event, "subject": subject(fields.get("username")),
            "stage": stage, "outcome": "Failed" if failed else "Success", "text": text,
            "session": session, "details": details}


def demo_event(record):
    client, event = record.get("client"), record.get("event")
    if not isinstance(client, str) or client not in CLIENTS or not isinstance(event, str):
        return None
    details = {}
    if event == "ACCESS_CHECK":
        action, required, status = record.get("action"), record.get("requires"), record.get("status")
        if (action not in ("read", "publish") or not isinstance(required, str) or required not in PERMISSIONS
                or type(status) is not int or status not in (200, 401, 403)):
            return None
        stage = "Authorization"
        outcome = {200: "Allowed", 401: "Unauthorized", 403: "Denied"}[status]
        details = {"action": action, "requires": required, "status": status}
        if status == 401:
            text = "The API needs a valid bearer token before it can check permissions."
        else:
            task = "Reading" if action == "read" else "Publishing"
            text = f"{task} reports requires {required}. The permission is {'present' if status == 200 else 'missing'}."
    elif event in DEMO:
        stage, text = DEMO[event]
        outcome = ("Failed" if event in {"VERIFICATION_FAILED", "LOGIN_REQUIRED", "API_ERROR"}
                   else "Started" if stage == "Request" else "Verified")
    else:
        return None
    sid = record.get("session")
    return {"source": "Demo app", "client": client, "event": event, "subject": subject(record.get("subject")),
            "stage": stage, "outcome": outcome, "text": text, "details": details,
            "session": sid if isinstance(sid, str) and re.fullmatch("[a-f0-9]{10}", sid) else ""}


def parse_events(output, service, realm):
    for line in output.splitlines():
        timestamp, _, message = line.partition(" ")
        if not TIMESTAMP.fullmatch(timestamp) or len(message) > 32768 or not message.startswith("{"):
            continue
        try:
            record = json.loads(message)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict):
            continue
        item = keycloak_event(record, realm) if service == "keycloak" else demo_event(record)
        if item:
            yield {**item, "time": timestamp, "workflow": CLIENTS[item["client"]]}


def timeline(containers, realm):
    events = []
    for container in containers:
        service = container["service"]
        if service not in {"keycloak", "demo"}:
            continue
        if not re.fullmatch("[a-f0-9]{12,64}", container["id"]):
            raise ValueError("Docker returned an invalid container identifier.")
        try:
            result = subprocess.run(["docker", "logs", "--timestamps", "--tail", "400", container["id"]],
                                    capture_output=True, timeout=5, text=True, errors="replace", check=True)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("Unable to read the selected lab’s container logs. Check Docker and refresh.") from error
        for output in (result.stdout, result.stderr):
            events.extend(parse_events(output, service, realm))
    events.sort(key=lambda event: event["time"])
    # Sign-out uses the OIDC endpoint even after SAML sign-in. Associate it
    # with the last observed login for that session, keeping the real client ID.
    sessions = {}
    for event in events:
        if event["session"]:
            if event["event"] == "LOGIN":
                sessions[event["session"]] = event["workflow"]
            elif event["event"] == "LOGOUT":
                event["workflow"] = sessions.get(event["session"], event["workflow"])
    return events[-300:]
