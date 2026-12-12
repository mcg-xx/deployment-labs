"""The reports resource server receives only bearer tokens, never a demo password or service secret."""

from flask import Flask, request
import jwt

from provider import ROLES, SCOPES, access_claims, check_permission, keys


app = Flask(__name__)


def report(action, token, signing_keys):
    """A missing or invalid bearer credential fails before any permission check."""
    if token:
        try:
            claims = access_claims(token, signing_keys)
        except (jwt.PyJWTError, ValueError, KeyError, TypeError):
            pass
        else:
            if claims["azp"] == "lab-service":
                return check_permission(action, claims.get("scope", "").split(), SCOPES)
            return check_permission(action, claims.get("realm_access", {}).get("roles", []), ROLES)
    return {"action": action, "requires": "Valid access token", "status": 401}


@app.route("/api/reports", methods=["GET", "POST"])
def reports():
    auth = request.authorization
    token = auth.token if auth and auth.type == "bearer" else None
    decision = report("read" if request.method == "GET" else "publish", token, keys() if token else [])
    return decision, decision["status"], ({"WWW-Authenticate": "Bearer"} if decision["status"] == 401 else {})


@app.get("/health")
def health():
    return {"ready": True}
