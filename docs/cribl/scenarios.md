# Scenario deployment guide and validation report

The dashboard now offers eight named exercises alongside the six architecture presets. Each exercise creates a separate lab and prepares its synthetic samples, Sources, routes and pipelines. Existing deployments keep their configuration. The two outage exercises enable the existing **Sample data** option automatically.

## Start an exercise

Run `python3 server.py` from the [Deployment Labs root](../../README.md) and choose **Cribl**. Select a scenario in **Deployment preset**, choose a version and a fresh deployment directory, review the assigned ports, and create the lab. The selected scenario's instructions and success criteria appear in the dashboard. Log in as `admin` using **Copy admin password**. Complete any registration or licensing required by your Cribl release.

The CLI supports the same deployment types. Run this command from `deployment_labs/cribl/`.

```bash
WORKDIR=/absolute/fresh/security-lab bash script.sh stack 4.19.2 security-onboarding
```

Replace the directory and final scenario ID for each lab. CLI `WORKDIR` is the exact directory; the dashboard adds its version suffix. Always use the dashboard's assigned UI/intake ports. Each lab has its own Docker network, volumes and credentials, plus a `SCENARIO.json` instruction receipt.

Use synthetic data only. Finished events go to DevNull and are discarded. Inspect output with pipeline **Preview** or **Live capture** before it reaches DevNull. Custom Datagen Sources have **Send to Routes** enabled; leave the project-managed `lab_datagen` unchanged. For output Live capture, select **Before Destination** (level 3). The direct `lab_datagen` connection bypasses Routes, so a route-stage capture can be empty. Allow reloads to finish after restarting a node.

## Exercises

| Deployment type | Prepared resources and what to do | Verified outcome |
| --- | --- | --- |
| **Security log onboarding** — `security-onboarding` (`minimal`) | Pipeline and Datagen Source `scenario_security_onboarding`; sample `scenario_security_onboarding.log`; TCP Syslog Source `scenario_syslog` on container port 9514. Preview the fixed authentication/firewall records, then send the generated `sample-syslog.txt` from the host using the command below. Compare Preview with Live capture. | Consistent `username`, `src_ip`, `action`, `timestamp` fields; the incomplete record has `tags: ["needs_review"]`. |
| **Sensitive-data removal** — `sensitive-data` (`minimal`) | Pipeline and Datagen Source `scenario_sensitive_data`; sample `scenario_sensitive_data.log`. Compare input/output through Parser, Eval and Mask. Search every output field and `_raw` for the original fake email addresses, passwords and API tokens. | None of the original sensitive values remains. Credentials are removed and email identifiers are masked. |
| **Noise reduction without losing security events** — `noise-reduction` (`minimal`) | Pipeline and Datagen Source `scenario_noise_reduction`; sample `scenario_noise_reduction.log`. Compare fixed `event_id` values before/after processing. Inspect the failed-login tags. | Only health check `n1` disappears; `n2`–`n5` remain. Failed logins have `authentication_failure`; the server error survives. |
| **Compare two processing approaches** — `processing-comparison` (`multi-instance`) | Both independent UIs have pipeline/Datagen Source `scenario_processing_comparison` and identical sample `scenario_processing_comparison.log`. Preview the sample in both. Approach A keeps all events and identifiers; B drops health checks and masks email addresses. Edit either pipeline independently. | A produces five sample events, B four. The `approach` field identifies A/B; compare preserved fields and verify edits leave the other instance unchanged. |
| **Deploy consistent configuration** — `configuration-rollout` (`scaled`) | Worker Group `default` has pipeline/Datagen Source `scenario_configuration_rollout` and sample `scenario_configuration_rollout.log`. Capture `pipeline_revision: "v1"` on all four Workers. Change the Eval value to `"v2"`, **Commit and Deploy** through the Leader, then restart one Worker with its dashboard control. | All four Workers show `v2`, including the restarted Worker. |
| **Worker interruption and recovery** — `worker-recovery` (`cluster`) | `lab_datagen` is already enabled on both Workers and sends directly to DevNull. Confirm activity through each Worker's own UI. Stop **Worker 2 only**, capture Worker 1 activity, then start Worker 2 and inspect reconnection. | Worker 1 keeps generating its own events; Worker 2 reconnects and resumes processing. This demonstrates Worker independence; there is no automatic traffic redistribution. |
| **Processing during a Leader outage** — `leader-outage` (`cluster`) | `lab_datagen` is already enabled. Open both Workers' own UI ports before stopping **the Leader only**. Capture Worker events during the outage, restart the Leader, then inspect management connectivity. | Existing processing continues on both Workers and management returns afterward. This lab has one Leader and no standby Leader. |
| **Edge-to-Stream collection** — `edge-to-stream` (`hybrid`) | Fleet `default_fleet` has Datagen Source/pipeline `scenario_edge_to_stream`, sample `scenario_edge_to_stream.log`, and TCP JSON Destination `scenario_stream` pointing to `worker1:10080`. Stream Worker Group `default` has Source `scenario_edge_tcp` and pipeline `scenario_edge_to_stream`. Capture Stream output. | Events contain origins `edge1` and `edge2`, plus `collection_stage: "stream"`, before DevNull. Collection stays inside the Docker network. |

## Send the security sample from the host

Replace `/absolute/security-lab` with the exact created deployment directory. This reads its actual assigned intake port from the generated Compose file:

```bash
python3 - /absolute/security-lab <<'PY'
import json
from pathlib import Path
import socket
import sys

lab = Path(sys.argv[1])
config = json.loads((lab / "stack-compose.yml").read_text())
ports = config["services"]["stream"]["ports"]
port = next(int(item["published"]) for item in ports if item["target"] == 9514)
with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
    connection.sendall((lab / "sample-syslog.txt").read_bytes())
print(f"Sent synthetic Syslog to 127.0.0.1:{port}")
PY
```

Open Live capture for the Syslog Source before sending. The Datagen Source also emits the fixed sample, so filter on `scenario_syslog` when checking host intake specifically.

## Architecture images

The dashboard uses [SVG diagrams](../../deployment_labs/cribl/ui/architectures) for all six presets and eight exercises. Choose **Preview** beside the preset picker, zoom from 50% to 300%, and use **Fit** to reset. Choose **Retry** if a diagram fails to load.

The original 1536 × 1024 PNG illustrations remain available below. Dashed lavender links show management and solid teal arrows show event data. Small text-only boxes represent processing inside a container. Outage illustrations show the exercise state.

| Scenario | PNG |
| --- | --- |
| Security log onboarding | [security-onboarding.png](assets/imagegen/architectures/security-onboarding.png) |
| Sensitive-data removal | [sensitive-data.png](assets/imagegen/architectures/sensitive-data.png) |
| Noise reduction | [noise-reduction.png](assets/imagegen/architectures/noise-reduction.png) |
| Compare two processing approaches | [processing-comparison.png](assets/imagegen/architectures/processing-comparison.png) |
| Deploy consistent configuration | [configuration-rollout.png](assets/imagegen/architectures/configuration-rollout.png) |
| Worker interruption and recovery | [worker-recovery.png](assets/imagegen/architectures/worker-recovery.png) |
| Processing during a Leader outage | [leader-outage.png](assets/imagegen/architectures/leader-outage.png) |
| Edge-to-Stream collection | [edge-to-stream.png](assets/imagegen/architectures/edge-to-stream.png) |

See the generation prompts for the [eight scenarios](assets/imagegen/architectures/scenario-prompts.json) and [six deployment presets](assets/imagegen/architectures/prompts.json).

### Diagram archives

Each diagram is stored once. To package the original PNGs with their prompts, run these commands from the repository root. Git ignores the two generated ZIP files.

```bash
cd docs/cribl/assets/imagegen/architectures
python3 -m zipfile -c cribl-deployment-architectures.zip \
  cluster.png edge.png hybrid.png minimal.png multi-instance.png prompts.json scaled.png
python3 -m zipfile -c cribl-scenario-architectures.zip \
  configuration-rollout.png edge-to-stream.png leader-outage.png noise-reduction.png \
  processing-comparison.png scenario-prompts.json security-onboarding.png \
  sensitive-data.png worker-recovery.png
```

## Validation results

**All eight scenarios passed on December 12, 2026 using the local Cribl 4.19.2 image and Docker Desktop on Linux.** The checks exercised API Preview, Before Destination Live capture, host TCP intake, configuration deployment and container restarts. All four Workers produced both revisions, both Workers processed events during the Leader outage, and Stream received events from both Edge nodes. Cleanup removed all temporary test labs.

The [combined regression suite](../../README.md#tests) also passed, including 207 Cribl Python tests, 105 Cribl JavaScript tests and the Bash launcher checks. The [November 1 run](assets/scenario-validation-2026-11-01.json) led to fixes for pipeline API startup timing, premature Fleet readiness and an empty commit on repeated Sample data setup.

See [the recorded results](assets/scenario-validation.json). Run the following command from the repository root to create and remove eight temporary labs and replace the recorded results.

```bash
python3 tests/cribl/live_scenarios.py
```

Append one or more scenario IDs to run a subset. The runner honors the normal deployment/port catalog and leaves deployment files in place if Docker cleanup fails.

Other Cribl versions and rendered browser inspection were not checked. The redaction exercise targets the supplied top-level `password`/`api_token` fields and email identifiers; adjust it for other schemas.

These are local processing and operations exercises. DevNull provides no retained evidence, and the labs do not implement SIEM detections. Stop keeps lab data; dashboard delete removes that selected lab's containers, volumes, network and directory.

Cribl references: [Datagen Source](https://docs.cribl.io/stream/sources-datagens/), [Mask Function](https://docs.cribl.io/stream/mask-function/), [Worker autonomy](https://docs.cribl.io/stream/deploy-distributed/), [Edge TCP JSON Destination](https://docs.cribl.io/edge/destinations-tcp-json/).
