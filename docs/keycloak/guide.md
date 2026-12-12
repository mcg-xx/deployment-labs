# Keycloak deployment lab

Use one local Keycloak realm to show **who signed in** and **what that identity can do**. Start with Alice. Her sign-in succeeds, she can read reports, and she receives a 403 when she tries to publish. The timeline shows exactly where those outcomes diverge.

## Start the lab

You need Python 3.10 or later, Bash, Docker with Compose V2 and a browser on the same machine. Check that `docker info` and `docker compose version` work in the shell that starts the dashboard. The first build needs Quay for Keycloak, Docker Hub for the Python base image and PyPI for the demo dependencies. The clients and API run in containers. The dashboard needs no Python packages.

1. From the repository root, run `python3 server.py` and open [Keycloak](http://127.0.0.1:8765/keycloak/).
2. Keep **Identity lab**, choose a release, and review the deployment. The picker lists stable Keycloak 26.x tags from 26.4.0 onward. The workflows have been exercised on 26.4.0 and 26.8.2.
3. Check the directory and ports, then select **Create deployment**. Watch **Activity** until setup completes and **Monitor** shows three healthy containers.
4. Open [Workflows](http://127.0.0.1:8765/keycloak/workflows). Choose **OIDC**, select **Copy alice password**, then **Sign in to portal**. In the new tab enter `alice` and paste the password on the Keycloak sign-in page.
5. Inspect the result and return to **Workflows** for the events. Use **Sign out** and confirm in Keycloak before switching users. Repeat as `bob`.

**Minimal lab** imports the same training realm and starts only Keycloak. With Keycloak running, select **Demo apps** on **Overview** and choose **Add components** to enable the exercises. The four walkthrough presets deploy the same services as **Identity lab** and select the corresponding exercise first. Use **Preview** before deployment, or expand **Message sequence** in any exercise to compare the diagram with the live events.

## What to demonstrate

The demo clients verify the identity returned by Keycloak. The private reports API checks access tokens and applies its own policy. The SAML service provider checks roles locally. Each action is a permission check and leaves reports unchanged.

| Identity | Permission in a fresh lab | Read | Publish |
| --- | --- | --- | --- |
| `alice` | Realm role `report-reader` | 200 | 403 |
| `bob` | Realm roles `report-reader` and `report-publisher` | 200 | 200 |
| `lab-service` | OAuth scope `reports.read` | 200 | 403 |
| No bearer token | No verified credential | 401 | — |

### OIDC

OpenID Connect adds identity to an OAuth 2.0 flow. The portal requests a one-time authorization code with a PKCE challenge. After sign-in, it exchanges the code using the matching verifier. Compare the ID token audience `lab-oidc` with the access token audience `reports-api`. The ID token tells the portal who signed in. The API independently validates the access token and checks its roles.

Follow `LOGIN` and `CODE_TO_TOKEN` in the Keycloak events, then `IDENTITY_VERIFIED` and the two `ACCESS_CHECK` records in the demo app. **Try one incorrect demo password** before the correct one. A `LOGIN_ERROR` records a failed authentication. Compare it with Alice's 403 after a successful login.

### SSO

Single sign-on describes reusing a browser session across applications. This exercise uses two distinct OIDC clients. Sign in to App A, then open App B **in the same browser** from the result page. App B requests a code with `prompt=none`. Keycloak issues tokens for that client without another password prompt.

Compare the two `LOGIN` events and token exchanges. The clients are `lab-app-a` and `lab-app-b`, the ID token audiences differ, and the session fingerprints match. The demo records `SESSION_REUSED`. Sign out, confirm the logout and choose **Try App B**. With no active session the silent request returns `login_required`. Use **Recent history** to see both attempts.

### SAML 2.0

Open **SAML** and launch the service provider. Its `AuthnRequest` redirects the browser to Keycloak. After sign-in, the browser posts the signed response to the assertion consumer service at `/saml/acs`. The service provider verifies the response and assertion signatures, issuer, destination, audience, request ID and time conditions. It applies the role checks to the attributes in that assertion.

Look for `AUTHN_REQUEST`, Keycloak's `LOGIN` and the demo's `ASSERTION_VERIFIED`. Compare the NameID and the `lab-saml` audience with OIDC. This flow has no `CODE_TO_TOKEN` event. The status codes here describe the service provider's local decisions.

### OAuth 2.0

Choose **Run service client**. The client authenticates to Keycloak with its client ID and secret using the client credentials grant. This exercise has no user sign-in. Keycloak records `CLIENT_LOGIN`. The client verifies the service token and sends three requests to the reports API.

Compare **401** for a request without a token, **200** for a read with `reports.read`, and **403** for a publish request with a valid token but no `reports.publish` scope. Expand each `ACCESS_CHECK` to see the required permission. See [Keycloak's explanation of the available flows](https://www.keycloak.org/securing-apps/oidc-layers) for more detail.

### Change one permission

1. Run OIDC as Alice and confirm that publishing returns 403. Sign out.
2. On **Overview**, select **Copy admin password** and **Open Keycloak**. Sign in as `admin`. Switch from `master` to the realm named at the top of **Workflows**, for example `lab-8080`.
3. In **Users**, open `alice` and her **Role mapping** tab. Assign the realm role `report-publisher`.
4. Sign in as Alice again, then repeat with SAML. The same identity can now publish. Compare the new role and 200 result with the previous run.
5. Remove the role from Alice, sign out and run the exercise again to restore the initial 403 result.

The role labels on the exercise page describe the initial realm. The result page shows the claims and decisions from the actual run. Existing tokens and saved results still reflect the permissions at the time of sign-in.

## Read and export events

- **Workflows** refreshes while visible. Use **Latest run** with **All sources** for the authentication and authorization summaries. Select **Keycloak** to isolate the identity provider or **Demo app** for the client's verification and access results. Expand a row to inspect selected fields.
- **Latest run** starts at the most recent request for the chosen workflow. App B normally belongs to the same run as App A. Concurrent attempts in different tabs can interleave. Use **Recent history**, timestamps, client IDs and session fingerprints to compare attempts.
- **Export NDJSON** downloads only the visible selection, one JSON object per event. Display times are local and exported timestamps are UTC. The dashboard includes known demo subjects, client IDs, selected protocol fields, decisions and short session fingerprints. It excludes passwords, bearer tokens, raw session IDs, authorization codes and XML assertions. You can import the file into a separate log analysis lab.
- The timeline reads the last 400 Docker log lines from each of the selected deployment's Keycloak and demo containers and keeps up to 300 matching events across all workflows. It uses Keycloak's JSON event logs and the demo client's observations of API responses. The private reports API makes the HTTP access decisions. **Activity** is the separate deployment log.
- The training realm also saves selected user events for one day. View them in **Events** in the Keycloak admin console. The admin view and raw container logs can contain more identifying details. They have separate retention from the filtered timeline. See [Keycloak's server administration guide](https://www.keycloak.org/docs/latest/server_admin/) for event settings and role mappings.

## Local deployment and cleanup

This lab uses [Keycloak development mode](https://www.keycloak.org/server/containers), HTTP on loopback and an H2 database in a Docker volume. Use only disposable local identities. Keep the dashboard, containers, deployment files and clipboard private. Each deployment generates random passwords and a service secret in its own `.env` file. The dashboard's copy buttons use the original generated passwords. If you change a password in Keycloak, sign in with the updated one.

**Port assignments** lists the actual host ports. The defaults are 8080 for Keycloak and 8100 for the demo apps, with the same offset added to each. The reports API stays on the private Docker network. Use the dashboard's `127.0.0.1` links so the issuer and exact callback addresses match. The realm name includes the Keycloak port. [Realm import](https://www.keycloak.org/server/importExport) runs at startup and skips an existing realm, preserving your changes across restarts.

The default deployment directory for 26.8.2 is `~/keycloak-lab_2682`. Set `KEYCLOAK_WORKDIR` when launching the shared dashboard to select a different path. The catalog is `~/.config/keycloak-deployment-lab/deployments.sqlite3`. Use the same OS account and Docker engine for the UI and CLI.

The CLI accepts `identity` (default), `minimal`, `oidc`, `sso`, `saml` and `oauth2`. Run from the repository root.

```sh
bash deployment_labs/keycloak/script.sh stack 26.8.2 identity
```

For a separate minimal deployment, `WORKDIR` gives the exact directory. Run the second command when you want to add the exercises.

```sh
WORKDIR="$HOME/identity-demo" bash deployment_labs/keycloak/script.sh stack 26.8.2 minimal
WORKDIR="$HOME/identity-demo" bash deployment_labs/keycloak/script.sh apps 26.8.2
```

Use **Stop** to keep the data, credentials and ports. **Start** or **Restart** may take a little while before all health checks pass. If a browser sign-in expires or the demo restarts, launch a new exercise. If setup is interrupted, review **Activity** before removing the incomplete deployment.

**Stop and delete** permanently removes the selected lab, realm data and deployment directory after confirmation. The equivalent CLI command `WORKDIR="$HOME/identity-demo" bash deployment_labs/keycloak/script.sh cleanup 26.8.2` deletes the example minimal deployment immediately. Add `--images` to request removal of unused deployment images. Export any events you need before deleting a lab.

## Live browser test

The [optional Playwright test](../../tests/keycloak/live_workflows.js) runs the four workflows against an already selected, healthy lab with the initial roles. It uses fresh browser contexts, copies demo passwords, creates real sign-in and failure events, verifies the API decisions and checks the filtered downloads. It leaves the lab running.

With Node.js and npm installed, run the following in a second terminal from the repository root. Replace 8765 if you chose a different dashboard port. To use an existing Chrome installation, skip the browser installation and set `CHROME_BIN` to the executable path.

```sh
test_dir=$(mktemp -d)
npm install --prefix "$test_dir" playwright
"$test_dir/node_modules/.bin/playwright" install chromium
NODE_PATH="$test_dir/node_modules" node tests/keycloak/live_workflows.js 8765
```
