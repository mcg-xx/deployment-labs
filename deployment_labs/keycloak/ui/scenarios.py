"""One realm supports all exercises. A scenario chooses the first walkthrough."""

WORKFLOWS = {
    "oidc": {
        "title": "OpenID Connect",
        "label": "OIDC",
        "description": "Distinguish an ID token from an access token.",
        "steps": [
            "Copy a demo password, open the portal and enter the credentials on the Keycloak page.",
            "Keycloak returns a one-time code. The portal exchanges it using the matching PKCE verifier.",
            "Compare the verified identity with the API permissions. Repeat as the other user.",
        ],
        "success": "By default both users can read reports and only bob can publish. Look for LOGIN and CODE_TO_TOKEN before the API decisions.",
        "clients": ["lab-oidc"],
        "launch": "Sign in to portal",
    },
    "sso": {
        "title": "Single sign-on",
        "label": "SSO",
        "description": "Reuse one Keycloak session across two OIDC clients.",
        "steps": [
            "Sign in to App A with a demo user. This first step asks for credentials.",
            "From the result, open App B in the same browser. It sends its own request with prompt=none.",
            "Compare the session fingerprints and the two different ID token audiences. Try App B after signing out.",
        ],
        "success": "App B gets its own tokens without a second password prompt. Without a Keycloak session it returns login_required.",
        "clients": ["lab-app-a", "lab-app-b"],
        "launch": "Sign in to App A",
    },
    "saml": {
        "title": "SAML 2.0",
        "label": "SAML",
        "description": "Follow a service provider request and a signed XML assertion.",
        "steps": [
            "Open the reports service provider. Its AuthnRequest redirects the browser to Keycloak.",
            "Sign in as alice or bob. The browser posts the signed SAML response to the assertion consumer service.",
            "Inspect the verified subject, audience and role attributes. Compare the read and publish decisions.",
        ],
        "success": "The service provider verifies the response and assertion before checking roles. Keycloak records LOGIN without an OIDC code exchange.",
        "clients": ["lab-saml"],
        "launch": "Open SAML service provider",
    },
    "oauth2": {
        "title": "OAuth 2.0",
        "label": "OAuth 2.0",
        "description": "Authorize a service account without a user login.",
        "steps": [
            "Run the service client. It requests an access token using client credentials on the server.",
            "The API checks the token signature, issuer, expiration, audience and granted scopes.",
            "Compare a request without a token, a read with reports.read and a publish without reports.publish.",
        ],
        "success": "CLIENT_LOGIN records the machine grant. The API returns 401 without a token, 200 for read and 403 for publish.",
        "clients": ["lab-service"],
        "launch": "Run service client",
    },
}

FEATURES = [
    {"id": "stack", "label": "Keycloak", "description": "Keycloak with a persistent database and an isolated training realm."},
    {"id": "apps", "label": "Demo apps", "description": "OIDC clients, a SAML service provider, an OAuth service client and a private reports API."},
]
IDENTITY = {"id": "identity", "label": "Identity lab", "components": "Keycloak + demo apps and reports API",
            "description": "All four workflows in one deployment", "minMajor": 26, "features": ["apps"]}
SETUPS = [
    IDENTITY,
    {"id": "minimal", "label": "Minimal lab", "components": "Keycloak with a training realm",
     "description": "Explore users, roles and clients in the admin console", "minMajor": 26, "features": []},
    *[{**IDENTITY, "id": key, "preset": "identity", "label": workflow["title"] + " walkthrough",
       "description": workflow["description"], "scenario": workflow}
      for key, workflow in WORKFLOWS.items()],
]
SETUP_IDS = {setup["id"] for setup in SETUPS}
