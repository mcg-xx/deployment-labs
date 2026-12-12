"""Parse real log shapes without forwarding arbitrary fields or credentials."""

import hashlib
import json
import subprocess
import unittest
from unittest.mock import patch

from deployment_labs.keycloak.ui import events


REALM = "lab-8180"
SID = "62af6928-253a-5e8e-964e-d8a87974b897"
CONTAINERS = [{"service": service, "id": digit * 12} for service, digit in (("demo", "a"), ("keycloak", "b"), ("reports", "c"))]


def line(index, **payload):
    return f"2026-12-12T18:09:54.{index:09d}Z " + json.dumps(payload) + "\n"


def keycloak(index, type="LOGIN", client="lab-oidc", realm=REALM, **details):
    fields = {"type": type, "realmName": realm, "clientId": client, **details}
    return line(index, loggerName="org.keycloak.events", message=", ".join(f'{key}="{value}"' for key, value in fields.items()))


def demo(index, event="IDENTITY_VERIFIED", client="lab-oidc", **fields):
    return line(index, client=client, event=event, **fields)


def parsed(value, service="keycloak"):
    return list(events.parse_events(value, service, REALM))


class EventTests(unittest.TestCase):
    def test_selects_own_realm_and_clients_and_only_allowlisted_fields(self):
        output = (keycloak(0, realm="master") + keycloak(1, realm="lab-8080") + keycloak(2, client="security-admin-console")
                  + keycloak(3, type="REGISTER") + keycloak(4, username="alice", sessionId=SID, ipAddress="127.0.0.1",
                      auth_method="openid-connect", auth_type="code", token_id="private-token", redirect_uri="private-redirect",
                      code_id="private-code", scope="private-scope", access_token="private-value", userId="private-id")
                  + keycloak(5, type="CODE_TO_TOKEN", sessionId=SID, grant_type="authorization_code"))
        first, second = parsed(output)
        self.assertEqual(first["subject"], "alice")
        self.assertEqual(first["details"], {"auth_method": "openid-connect", "auth_type": "code"})
        self.assertEqual(first["session"], hashlib.sha256(SID.encode()).hexdigest()[:10])
        self.assertEqual(first["session"], second["session"])
        self.assertEqual(second["details"], {"grant_type": "authorization_code"})
        self.assertEqual(second["stage"], "Token exchange")
        for raw in ("private-", "127.0.0.1", SID, "access_token", "userId", "redirect_uri"):
            self.assertNotIn(raw, json.dumps([first, second]))

    def test_login_errors_and_security_sensitive_fields_are_filtered(self):
        failure, other = parsed(keycloak(1, type="LOGIN_ERROR", error="invalid_user_credentials", username="alice")
                                + keycloak(2, type="CLIENT_LOGIN_ERROR", client="lab-service", username="private-name",
                                           error="private-reason", sessionId="null", auth_method="private-method"))
        self.assertEqual(failure["outcome"], "Failed")
        self.assertEqual(failure["details"]["error"], "invalid_user_credentials")
        self.assertIn("rejected", failure["text"])
        self.assertEqual(other["outcome"], "Failed")
        self.assertEqual(other["session"], "")
        self.assertNotIn("private-", json.dumps(other))

    def test_timeline_correlates_saml_signout_and_orders_mixed_log_streams(self):
        key = keycloak(2, client="lab-saml", sessionId=SID, auth_method="saml") + keycloak(5, type="LOGOUT", sessionId=SID)
        app = demo(1, "AUTHN_REQUEST", "lab-saml") + demo(3, "ASSERTION_VERIFIED", "lab-saml", subject="bob")
        check = demo(4, "ACCESS_CHECK", "lab-saml", subject="bob", action="publish", requires="report-publisher", status=200)
        results = [subprocess.CompletedProcess([], 0, app, check), subprocess.CompletedProcess([], 0, key, "")]
        with patch.object(subprocess, "run", side_effect=results) as run:
            items = events.timeline(CONTAINERS, REALM)
        self.assertEqual([e["event"] for e in items], ["AUTHN_REQUEST", "LOGIN", "ASSERTION_VERIFIED", "ACCESS_CHECK", "LOGOUT"])
        self.assertEqual({e["workflow"] for e in items}, {"saml"})
        self.assertEqual(items[3]["outcome"], "Allowed")
        self.assertEqual(items[-1]["client"], "lab-oidc")
        self.assertEqual([call.args[0][-1] for call in run.call_args_list], ["a" * 12, "b" * 12])
        self.assertTrue(all(call.args[0][:5] == ["docker", "logs", "--timestamps", "--tail", "400"] for call in run.call_args_list))

    def test_all_protocols_and_decisions_are_distinct(self):
        items = parsed("".join(keycloak(i, client=c) for i, c in enumerate(events.CLIENTS)))
        self.assertEqual({item["workflow"] for item in items}, {"saml", "oidc", "oauth2", "sso"})
        grant, = parsed(keycloak(1, type="CLIENT_LOGIN", client="lab-service", grant_type="client_credentials",
                                 scope="reports.read unrelated", username="service-account-lab-service"))
        self.assertEqual(grant["details"], {"grant_type": "client_credentials", "scope": "reports.read"})
        self.assertEqual(grant["stage"], "Service grant")
        for status, required, expected in ((401, "Valid access token", "Unauthorized"), (403, "reports.publish", "Denied"),
                                           (200, "reports.read", "Allowed")):
            record, = parsed(demo(1, "ACCESS_CHECK", "lab-service", subject="private-subject", status=status,
                                  requires=required, action="read", session="private-session", token="private-token"), "demo")
            self.assertEqual(record["outcome"], expected)
            self.assertEqual(record["details"]["status"], status)
            self.assertNotIn("private-", json.dumps(record))

    def test_unrelated_or_malformed_logs_and_spoofed_fields_are_ignored(self):
        content = ("not a timestamp {}\n" + line(1, message="not an event") + line(2, message="!" * 35000)
                   + '2026-12-12T18:09:54.000000003Z {\n' + line(4, message={}, loggerName="org.keycloak.events")
                   + demo(5, event="PRIVATE_SECRET") + demo(6, client=[]) + demo(7, "ACCESS_CHECK", status="200")
                   + demo(8, "ACCESS_CHECK", action="publish", status=403, requires="private-secret"))
        for service in ("demo", "keycloak"):
            self.assertEqual(parsed(content, service), [])
        with patch.object(subprocess, "run") as run:
            with self.assertRaises(ValueError):
                events.timeline([{"service": "demo", "id": "--all"}], REALM)
            run.assert_not_called()

    def test_docker_failure_never_exposes_unfiltered_stderr_and_recent_results_are_bounded(self):
        with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["docker"], stderr="private")):
            with self.assertRaisesRegex(ValueError, "container logs") as problem:
                events.timeline(CONTAINERS, REALM)
            self.assertNotIn("private", str(problem.exception))
        result = subprocess.CompletedProcess([], 0, "".join(demo(i) for i in range(400)), "")
        with patch.object(subprocess, "run", return_value=result):
            items = events.timeline(CONTAINERS[:1], REALM)
        self.assertEqual(len(items), 300)
        self.assertTrue(items[0]["time"].endswith("000000100Z"))
