"""Fixed Keycloak endpoints and token checks shared by the demo and API."""

import hashlib
import json
import os
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import jwt


ISSUER = os.environ["ISSUER"]
INTERNAL = "http://keycloak:8080" + urlsplit(ISSUER).path
OIDC = "/protocol/openid-connect"
CLIENTS = {"lab-oidc": "OpenID Connect", "lab-app-a": "Single sign-on · App A", "lab-app-b": "Single sign-on · App B"}
ROLES = {"read": "report-reader", "publish": "report-publisher"}
SCOPES = {"read": "reports.read", "publish": "reports.publish"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(ProxyHandler({}), NoRedirect())


def keycloak(path, data=None):
    """Use only the fixed, private service address. Never follow a token endpoint redirect."""
    body = urlencode(data).encode() if data is not None else None
    with http.open(Request(INTERNAL + path, data=body), timeout=5) as response:
        return response.read(512 * 1024)


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()[:10] if value else ""


def verify(token, audience, keys):
    kid = jwt.get_unverified_header(token)["kid"]
    key = next((key for key in keys if key.get("kid") == kid and key.get("use") == "sig"
                and key.get("alg") == "RS256" and key.get("kty") == "RSA"), None)
    if not key:
        raise ValueError("No matching signing key.")
    return jwt.decode(token, jwt.PyJWK.from_dict(key), algorithms=["RS256"], issuer=ISSUER, audience=audience,
                      options={"require": ["exp", "iat", "sub", "iss", "aud"]})


def keys():
    return json.loads(keycloak(OIDC + "/certs"))["keys"]


def access_claims(token, signing_keys):
    claims = verify(token, "reports-api", signing_keys)
    if claims.get("typ") != "Bearer" or claims.get("azp") not in (*CLIENTS, "lab-service"):
        raise ValueError("Expected a reports access token.")
    return claims


def check_permission(action, permissions, policy):
    required = policy[action]
    return {"action": action, "requires": required, "status": 200 if required in permissions else 403}
