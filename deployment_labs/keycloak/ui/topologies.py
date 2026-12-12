"""Build the local training realm, demo clients and private reports service."""

from deployment_labs.catalog import VERSIONS
from .deployments import BASE_PORTS
from .scenarios import WORKFLOWS


KEYCLOAK_IMAGE = "quay.io/keycloak/keycloak"
DEMO_IMAGE = "deployment-labs/keycloak-demo"
KEYCLOAK_PORT, APP_PORT = BASE_PORTS
CREDENTIALS = ("KC_BOOTSTRAP_ADMIN_PASSWORD", "LAB_ALICE_PASSWORD", "LAB_BOB_PASSWORD", "LAB_SERVICE_SECRET")
ROLES = ["report-reader", "report-publisher"]


def validate_version(version):
    if not isinstance(version, str) or not VERSIONS["keycloak"].fullmatch(version):
        raise ValueError("Choose a stable Keycloak 26.x release from 26.4.0 onward.")
    return version


def realm_name(offset):
    # Cookies are scoped by host and path, not port. Each live lab needs a distinct realm path.
    return f"lab-{KEYCLOAK_PORT + offset}"


def issuer(offset):
    return f"http://127.0.0.1:{KEYCLOAK_PORT + offset}/realms/{realm_name(offset)}"


def demo_url(offset):
    return f"http://127.0.0.1:{APP_PORT + offset}"


def user(name, roles):
    return {
        "username": name, "enabled": True, "firstName": name.capitalize(), "lastName": "Demo",
        "email": f"{name}@example.invalid", "emailVerified": True, "realmRoles": roles,
        "credentials": [{"type": "password", "value": "${LAB_" + name.upper() + "_PASSWORD}", "temporary": False}],
    }


def api_audience():
    return {"name": "Reports API", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
            "config": {"included.custom.audience": "reports-api", "access.token.claim": "true", "id.token.claim": "false"}}


def browser_client(client, origin):
    return {
        "clientId": client, "protocol": "openid-connect", "enabled": True,
        "publicClient": True, "standardFlowEnabled": True, "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False, "serviceAccountsEnabled": False,
        "redirectUris": [f"{origin}/callback/{client}"],
        "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": origin + "/"},
        "defaultClientScopes": ["lab-profile"], "fullScopeAllowed": False,
        "protocolMappers": [api_audience()],
    }


def saml_client(origin):
    acs = origin + "/saml/acs"
    return {
        "clientId": "lab-saml", "protocol": "saml", "enabled": True, "frontchannelLogout": False,
        "redirectUris": [acs], "adminUrl": acs,
        "attributes": {
            "saml.assertion.consumer.url.post": acs, "saml.force.post.binding": "true",
            "saml.authnstatement": "true", "saml.server.signature": "true", "saml.assertion.signature": "true",
            "saml.signature.algorithm": "RSA_SHA256", "saml.client.signature": "false",
            "saml_name_id_format": "username", "saml_force_name_id_format": "true",
        },
        "defaultClientScopes": [], "fullScopeAllowed": False,
        "protocolMappers": [
            {"name": "Report roles", "protocol": "saml", "protocolMapper": "saml-role-list-mapper",
             "config": {"attribute.name": "roles", "attribute.nameformat": "Basic", "single": "true"}},
        ],
    }


def realm_config(offset):
    origin = demo_url(offset)
    browser_clients = [client for key in ("oidc", "sso") for client in WORKFLOWS[key]["clients"]]
    return {
        "realm": realm_name(offset), "enabled": True, "displayName": "Deployment Labs",
        "sslRequired": "none", "registrationAllowed": False, "resetPasswordAllowed": False,
        "eventsEnabled": True, "eventsExpiration": 86400, "eventsListeners": ["jboss-logging"],
        "enabledEventTypes": [event + suffix for event in ("LOGIN", "LOGOUT", "CODE_TO_TOKEN", "CLIENT_LOGIN")
                              for suffix in ("", "_ERROR")],
        "roles": {"realm": [{"name": role} for role in ROLES]},
        "users": [user("alice", ["report-reader"]), user("bob", ROLES)],
        "scopeMappings": [{"client": client, "roles": ROLES} for client in [*browser_clients, "lab-saml"]],
        "clientScopes": [
            {"name": "lab-profile", "protocol": "openid-connect", "protocolMappers": [
                {"name": "sub", "protocol": "openid-connect", "protocolMapper": "oidc-sub-mapper",
                 "config": {"access.token.claim": "true"}},
                {"name": "username", "protocol": "openid-connect", "protocolMapper": "oidc-usermodel-attribute-mapper",
                 "config": {"user.attribute": "username", "id.token.claim": "true", "access.token.claim": "true",
                            "claim.name": "preferred_username", "jsonType.label": "String"}},
                {"name": "roles", "protocol": "openid-connect", "protocolMapper": "oidc-usermodel-realm-role-mapper",
                 "config": {"claim.name": "realm_access.roles", "jsonType.label": "String", "multivalued": "true",
                            "access.token.claim": "true", "id.token.claim": "false"}},
            ]},
            {"name": "reports.read", "protocol": "openid-connect",
             "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"}},
        ],
        "clients": [
            *[browser_client(client, origin) for client in browser_clients],
            saml_client(origin),
            {"clientId": "lab-service", "enabled": True, "protocol": "openid-connect", "publicClient": False,
             "secret": "${LAB_SERVICE_SECRET}", "clientAuthenticatorType": "client-secret",
             "standardFlowEnabled": False, "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
             "serviceAccountsEnabled": True, "fullScopeAllowed": False, "defaultClientScopes": ["reports.read"],
             "optionalClientScopes": [], "protocolMappers": [api_audience()]},
        ],
    }


def binding(host, target):
    return {"host_ip": "127.0.0.1", "target": target, "published": str(host), "protocol": "tcp"}


def build_stack(version, offset):
    return {
        "services": {
            "keycloak": {
                "image": f"{KEYCLOAK_IMAGE}:{validate_version(version)}",
                "command": ["start-dev", "--import-realm", "--health-enabled=true", "--log-console-output=json",
                            "--spi-events-listener--jboss-logging--success-level=info"],
                "environment": {
                    "KC_BOOTSTRAP_ADMIN_USERNAME": "admin", "KC_HOSTNAME": f"http://127.0.0.1:{KEYCLOAK_PORT + offset}",
                    **{key: "${" + key + ":?Missing lab setting}" for key in CREDENTIALS},
                },
                "ports": [binding(KEYCLOAK_PORT + offset, 8080)],
                "volumes": ["keycloak-data:/opt/keycloak/data"],
                "healthcheck": {
                    "test": ["CMD", "bash", "-ec", "exec 3<>/dev/tcp/127.0.0.1/9000; "
                             "printf 'GET /health/ready HTTP/1.0\\r\\n\\r\\n' >&3; grep -q '200 OK' <&3"],
                    "interval": "5s", "timeout": "4s", "retries": 12, "start_period": "90s",
                },
            }
        },
        "volumes": {"keycloak-data": {}},
    }


def build_apps(offset):
    common = {
        "image": DEMO_IMAGE + ":1", "pull_policy": "never",
        "read_only": True, "tmpfs": ["/tmp"], "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "healthcheck": {"test": ["CMD", "python", "-c",
                                 "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"],
                        "interval": "10s", "timeout": "5s", "retries": 6, "start_period": "10s"},
    }
    return {"services": {
        "reports": {
            **common, "command": ["reports:app"], "environment": {"ISSUER": issuer(offset)},
            "depends_on": {"keycloak": {"condition": "service_healthy"}},
        },
        "demo": {
            **common, "build": "./demo",
            "depends_on": {"reports": {"condition": "service_healthy"}},
            "ports": [binding(APP_PORT + offset, 8000)],
            "environment": {"ISSUER": issuer(offset), "ORIGIN": demo_url(offset),
                            "LAB_SERVICE_SECRET": "${LAB_SERVICE_SECRET:?Missing lab setting}"},
        },
    }}
