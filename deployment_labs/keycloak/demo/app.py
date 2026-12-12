"""Browser and service clients for the local Keycloak training realm."""

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request

from flask import Flask, abort, redirect, render_template, request, session
import jwt
from lxml import etree
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.idp_metadata_parser import OneLogin_Saml2_IdPMetadataParser

from provider import (CLIENTS, ISSUER, OIDC, ROLES, access_claims, check_permission, fingerprint,
                      http, keycloak, keys, verify)


ORIGIN = os.environ["ORIGIN"]
TITLES = {**CLIENTS, "lab-saml": "SAML 2.0", "lab-service": "OAuth 2.0"}
app = Flask(__name__)
app.config.update(
    SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_NAME="demo_" + str(urlsplit(ORIGIN).port),
    SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True, MAX_CONTENT_LENGTH=256 * 1024,
)


def log(client, event, **fields):
    # No headers, codes, grant material, session IDs or raw protocol messages.
    if fields.get("subject") not in ("alice", "bob", "lab-service"):
        fields.pop("subject", None)
    print(json.dumps({"client": client, "event": event, **fields}), flush=True)


@app.before_request
def check_host():
    if request.path != "/health" and request.host != urlsplit(ORIGIN).netloc:
        abort(403)


@app.after_request
def private(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    return response


# One worker, multiple threads. Bind short-lived, single-use requests to this
# browser. Only an opaque browser identifier and safe result fields go in cookies.
pending = {}
lock = threading.Lock()


def begin(client, **values):
    state = secrets.token_urlsafe(32)
    browser = session.setdefault("browser", secrets.token_urlsafe(24))
    with lock:
        now = time.monotonic()
        while pending and (len(pending) >= 256 or next(iter(pending.values()))["until"] < now):
            del pending[next(iter(pending))]
        pending[state] = dict(values, client=client, browser=browser, until=now + 300)
    return state


def consume(state, client):
    with lock:
        flow = pending.get(state)
        if (not flow or flow["client"] != client or flow["until"] < time.monotonic()
                or flow["browser"] != session.get("browser")):
            raise ValueError("This sign-in request is invalid or has expired.")
        return pending.pop(state)


def failure(client, reason="Verification failed. Start the exercise again and check the event timeline."):
    log(client, "VERIFICATION_FAILED")
    return render_template("result.html", title=TITLES[client], error=reason), 400


def api_check(action, token=None):
    """Call a separate resource server. Failed permission checks are expected results."""
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = Request("http://reports:8000/api/reports", headers=headers, method="GET" if action == "read" else "POST")
    try:
        response = http.open(req, timeout=5)
    except HTTPError as error:
        if error.code not in {401, 403}:
            raise
        response = error
    with response:
        decision = json.loads(response.read(4096))
        if decision["status"] != response.status or decision["action"] != action:
            raise ValueError("Unexpected reports response.")
        return decision


def result(client, subject, facts, *, token=None, roles=None, sid="", event="IDENTITY_VERIFIED"):
    log(client, event, subject=subject, session=sid)
    decisions = []
    try:
        if client == "lab-service":
            decisions.append(api_check("read"))
        for action in ROLES:
            if client == "lab-saml":
                decisions.append(check_permission(action, roles, ROLES))
            else:
                decisions.append(api_check(action, token))
    except (OSError, ValueError, KeyError, TypeError):
        log(client, "API_ERROR")
        return render_template("result.html", title=TITLES[client],
                               error="Identity verified. Could not reach the reports API. Check its container."), 502
    for check in decisions:
        log(client, "ACCESS_CHECK", subject=subject, session=sid, **check)
    session["result"] = dict(client=client, title=TITLES[client], subject=subject, facts=facts, decisions=decisions)
    return redirect("/result", code=303)


@app.get("/")
def index():
    return render_template("result.html", title="Choose an exercise")


@app.get("/result")
def last_result():
    if "result" not in session:
        return redirect("/")
    return render_template("result.html", **session["result"])


@app.get("/oidc")
@app.get("/sso")
@app.get("/sso/b")
def login():
    client = {"/oidc": "lab-oidc", "/sso": "lab-app-a", "/sso/b": "lab-app-b"}[request.path]
    nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = begin(client, nonce=nonce, verifier=verifier, previous=session.get("app_a"))
    params = {"client_id": client, "response_type": "code", "redirect_uri": ORIGIN + "/callback/" + client,
              "scope": "openid", "state": state, "nonce": nonce, "code_challenge": challenge,
              "code_challenge_method": "S256", "prompt": "none" if client == "lab-app-b" else "login"}
    log(client, "SILENT_REQUEST" if client == "lab-app-b" else "CODE_REQUEST")
    return redirect(ISSUER + OIDC + "/auth?" + urlencode(params))


@app.get("/callback/<client>")
def callback(client):
    if client not in CLIENTS:
        abort(404)
    try:
        flow = consume(request.args.get("state"), client)
        if request.args.get("iss", ISSUER) != ISSUER:
            return failure(client)
        if request.args.get("error") == "login_required" and client == "lab-app-b":
            log(client, "LOGIN_REQUIRED")
            return render_template("result.html", title=TITLES[client],
                                   error="login_required · No active Keycloak session. Sign in to App A first."), 401
        code = request.args.get("code")
        if not code or "error" in request.args:
            return failure(client)
        tokens = json.loads(keycloak(OIDC + "/token", {
            "client_id": client, "grant_type": "authorization_code", "code": code,
            "redirect_uri": ORIGIN + "/callback/" + client, "code_verifier": flow["verifier"],
        }))
        signing_keys = keys()
        identity = verify(tokens["id_token"], client, signing_keys)
        token = tokens["access_token"]
        claims = access_claims(token, signing_keys)
        at_hash = base64.urlsafe_b64encode(hashlib.sha256(token.encode()).digest()[:16]).decode().rstrip("=")
        if (identity.get("at_hash", at_hash) != at_hash or identity["sid"] != claims["sid"]
                or identity["nonce"] != flow["nonce"] or identity["azp"] != client or claims["azp"] != client
                or identity["sub"] != claims["sub"] or identity.get("typ") != "ID"):
            return failure(client)
        sid = fingerprint(identity["sid"])
        facts = [
            ("ID token · audience", client), ("Identity checks", "Signature, issuer, audience, time and nonce verified"),
            ("Session fingerprint", sid), ("Access token · audience", "reports-api"),
            ("Access token · roles", ", ".join(sorted(set(claims.get("realm_access", {}).get("roles", [])) & set(ROLES.values()))) or "None"),
        ]
        same = False
        if client == "lab-app-a":
            session["app_a"] = sid
        elif client == "lab-app-b":
            same = sid and sid == flow["previous"]
            facts.append(("Silent sign-in", "Same session as App A" if same else "Existing Keycloak session. No matching App A result."))
        return result(client, identity["preferred_username"], facts, token=token,
                      sid=sid, event="SESSION_REUSED" if same else "IDENTITY_VERIFIED")
    except (OSError, KeyError, ValueError, TypeError, jwt.PyJWTError):
        return failure(client)


@app.get("/logout")
def logout():
    client = session.get("result", {}).get("client")
    session.clear()
    # With no saved ID token, Keycloak will ask the user to confirm this sign-out.
    return redirect(ISSUER + OIDC + "/logout?" + urlencode({
        "client_id": client if client in CLIENTS else "lab-oidc", "post_logout_redirect_uri": ORIGIN + "/",
    }))


@app.get("/oauth2")
def machine():
    client = "lab-service"
    log(client, "SERVICE_REQUEST")
    try:
        token = json.loads(keycloak(OIDC + "/token", {
            "grant_type": "client_credentials", "client_id": client, "client_secret": os.environ["LAB_SERVICE_SECRET"],
        }))["access_token"]
        signing_keys = keys()
        claims = access_claims(token, signing_keys)
        if claims["azp"] != client:
            return failure(client)
        facts = [("Grant", "client_credentials"), ("Subject", "Service account · no user sign-in"),
                 ("Access token · audience", "reports-api"), ("Access token · scopes", claims.get("scope", "None"))]
        return result(client, client, facts, token=token, event="SERVICE_VERIFIED")
    except (OSError, KeyError, ValueError, TypeError, jwt.PyJWTError):
        return failure(client)


def saml_settings():
    metadata = OneLogin_Saml2_IdPMetadataParser.parse(keycloak("/protocol/saml/descriptor"))
    idp = metadata["idp"]
    if idp["entityId"] != ISSUER or idp["singleSignOnService"]["url"] != ISSUER + "/protocol/saml":
        raise ValueError("Unexpected SAML provider.")
    return {
        "strict": True, "debug": False, "idp": idp,
        "sp": {"entityId": "lab-saml", "assertionConsumerService": {"url": ORIGIN + "/saml/acs"},
               "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"},
        "security": {"wantAssertionsSigned": True, "wantMessagesSigned": True,
                     "requestedAuthnContext": False, "rejectDeprecatedAlgorithm": True},
    }


def saml_auth():
    return OneLogin_Saml2_Auth({
        "https": "off", "http_host": urlsplit(ORIGIN).netloc, "script_name": request.path,
        "get_data": request.args.to_dict(), "post_data": request.form.to_dict(),
    }, saml_settings())


@app.get("/saml")
def saml():
    try:
        auth = saml_auth()
        # RelayState is opaque and can never choose a redirect destination.
        relay = secrets.token_urlsafe(32)
        url = auth.login(return_to=relay, force_authn=True, set_nameid_policy=False)
        session["saml_state"] = begin("lab-saml", relay=relay, request_id=auth.get_last_request_id())
        log("lab-saml", "AUTHN_REQUEST")
        return redirect(url)
    except Exception:
        # Keep XML and library diagnostics (which can include assertions) out of logs.
        return failure("lab-saml", "Could not load Keycloak signing metadata. Check that the realm is running.")


@app.post("/saml/acs")
def saml_response():
    client = "lab-saml"
    try:
        flow = consume(session.pop("saml_state", None), client)
        if request.form.get("RelayState") != flow["relay"]:
            return failure(client)
        auth = saml_auth()
        auth.process_response(request_id=flow["request_id"])
        if (auth.get_errors() or not auth.is_authenticated()
                or auth.get_last_response_in_response_to() != flow["request_id"]):
            return failure(client)
        # Tighten the toolkit's optional destination and audience checks. Use only
        # the already signature-checked response and never trust an embedded key.
        root = etree.fromstring(auth.get_last_response_xml().encode(), etree.XMLParser(resolve_entities=False, no_network=True))
        if (root.get("Destination") != ORIGIN + "/saml/acs"
                or root.findtext("{*}Assertion/{*}Conditions/{*}AudienceRestriction/{*}Audience") != client
                or root.findtext("{*}Assertion/{*}Issuer") != ISSUER):
            return failure(client)
        roles = set(auth.get_attributes().get("roles", [])) & set(ROLES.values())
        facts = [("NameID", auth.get_nameid()), ("Assertion · audience", client),
                 ("Verification", "Response and assertion signatures, issuer, request, time and destination verified"),
                 ("Assertion · roles", ", ".join(sorted(roles)) or "None")]
        return result(client, auth.get_nameid(), facts, roles=roles,
                      event="ASSERTION_VERIFIED")
    except Exception:
        return failure(client)


@app.get("/health")
def health():
    try:
        with http.open("http://reports:8000/health", timeout=2) as response:
            if response.status == 200 and keys() and saml_settings():
                return {"issuer": ISSUER}
    except Exception:
        pass
    return {"ready": False}, 503
