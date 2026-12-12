# Deployment Labs

Run Cribl, Elastic and Keycloak labs from one local web server. The server uses the Python standard library. Clone or copy this repository once for all three products.

## Start

From this directory, run the following command with Python 3.10 or later.

```sh
python3 server.py
```

Open **[http://127.0.0.1:8765/](http://127.0.0.1:8765/)** and choose a product. **Switch product** takes you back to the chooser without interrupting jobs or stopping containers. You can also keep dashboards open in separate tabs.

| Dashboard | Direct link | Deployment guide |
| --- | --- | --- |
| Cribl Stream and Edge | [Open Cribl](http://127.0.0.1:8765/cribl/) | [Cribl prerequisites, scenarios, and CLI](docs/cribl/guide.md) |
| Elasticsearch and Kibana | [Open Elastic](http://127.0.0.1:8765/elastic/) | [Elastic prerequisites, scenarios, and CLI](docs/elastic/guide.md) |
| Keycloak and demo apps | [Open Keycloak](http://127.0.0.1:8765/keycloak/) | [Keycloak setup, identity workflows and event analysis](docs/keycloak/guide.md) |

Use `python3 server.py --port 8766` to choose another port for the whole UI. The server binds to loopback and refuses a port already occupied or reserved by a saved deployment. Each product's `ui/server.py` command starts this same chooser. Start it only once.

To deploy, run Docker with Compose V2, Bash, and the prerequisites in the relevant guide. Elastic also uses `jq`, `curl`, and OpenSSL. The release pickers and image downloads need internet access. Opening the chooser does not create containers or fetch release catalogs.

## Repository layout

The [shared application](deployment_labs/) contains the server, dashboard and port allocator. The [Cribl](deployment_labs/cribl/), [Elastic](deployment_labs/elastic/) and [Keycloak](deployment_labs/keycloak/) packages contain each product’s deployment script, presets, scenarios and artwork. The original `cribl-lab/` and `elastic-lab/` paths are relative symlinks for existing commands. The server also works on checkouts with symlinks disabled.

For command-line deployments, use the product script from the repository root. Each example creates a separate lab.

```sh
bash deployment_labs/cribl/script.sh stack 4.19.2 minimal
bash deployment_labs/elastic/script.sh stack 9.1.2 minimal
bash deployment_labs/keycloak/script.sh stack 26.8.2 identity
```

## Using the dashboards

Cribl and Elastic each have six architecture presets, eight guided scenarios and an optional **Sample data** component. The [Cribl exercises](docs/cribl/scenarios.md) use Stream and Edge. The [Elastic exercises](docs/elastic/scenarios.md) use Elasticsearch and Kibana. Choose a scenario to see its steps and expected result in **Overview**.

For Keycloak, create an **Identity lab** and open [Workflows](http://127.0.0.1:8765/keycloak/workflows). Try OIDC, single sign-on, SAML and OAuth 2.0 in the same realm. Compare the permissions of two users and a service account, then inspect or export the filtered events. **Minimal lab** starts just Keycloak. You can add **Demo apps** later.

- Use **Preview** to inspect a vector diagram. Zoom from 50% to 300%, scroll to explore, or choose **Fit** to reset. **Retry** reloads a failed diagram. **Close** or Escape returns to the preset picker.
- Use **×** on the activity banner or in **Monitor** to dismiss that update. A new job or a change in outcome appears again. A failure opens the log once. You can collapse it and keep reading other information while status refreshes. **Close** on **Activity** returns to **Overview** without interrupting the job.
- Use a running container’s link to open its local interface, API or health endpoint. Disabled components explain incompatible presets, versions or installed components.
- The dashboard and CLI mark interrupted setup in the deployment directory. Cleanup checks container ownership and uses immutable Docker image IDs. It keeps shared images and leaves the cleanup record available if image removal fails.

On first use with no saved deployments, starting directory or explicit selection, each dashboard can recover a matching lab from running or stopped Compose containers. The project label must match the identity in the deployment files. If multiple directories match, set the relevant product variable as shown below.

## How reservations work

Choose a preset, version, and base directory. **Review new deployment** shows the final directory and host ports. Review leaves the selection and reservations unchanged. **Create deployment** checks those same ports again. If another deployment took one, review again to see the next available set.

- Each deployment reserves all its host ports, including optional components. If Elastic reserves 9201, Cribl cannot assign 9201 to its second Stream instance, even when Elastic is stopped.
- The UI and each command-line launcher check all catalogs, published ports on running and stopped Docker containers, and host TCP listeners. They compare individual port numbers after applying the offset. Container ports can repeat on separate Docker networks.
- Stopping a lab retains its reservations. Confirmed cleanup releases them. Other applications can still bind an unused host port outside the lab manager.
- Existing labs keep their paths and port numbers. If two older reservations already overlap, you can inspect, stop, and clean up those labs. Starting, restarting, or extending a conflicting lab is blocked until the conflict is resolved. No existing deployment is renumbered automatically.

Each product keeps its selection, version catalog, jobs, credentials, and controls separate. The allocator locks the SQLite catalogs in a fixed order so simultaneous browser and CLI requests cannot double-book a port. Each catalog lives at `~/.config/<product>-deployment-lab/deployments.sqlite3`, where `<product>` is `cribl`, `elastic` or `keycloak`. Use the same OS account for the UI and CLI so they see the same reservations.

## Directories and shutdown

The default base directories are `~/cribl-lab`, `~/elasticstack` and `~/keycloak-lab`. The UI appends a version suffix to new deployments. Use a separate variable for each starting directory you want to override.

```sh
CRIBL_WORKDIR="$HOME/stream" ELASTIC_WORKDIR="$HOME/search" KEYCLOAK_WORKDIR="$HOME/identity" python3 server.py
```

Each product's `script.sh` still takes `WORKDIR` as an exact directory. When using an original product's `ui/server.py` launcher, `WORKDIR` applies only to that product. The shared launcher ignores an unqualified `WORKDIR`.

Closing a browser tab leaves the server running. **Exit dashboard** closes the shared server, applies the displayed exit choice to the current deployment, and keeps the other products' containers as they are. Wait for active jobs in other products to finish before exiting. **Ctrl+C** applies each loaded product's exit choice. All products default to keeping containers running. Deletion requires typing `DELETE` and removes the selected deployment's data.

## Tests

Run `bash tests/run.sh` from the repository root to check all products, the shared dashboard and cross-product reservations. For Python only, use `python3 -m unittest discover -s tests -t .`. The full suite uses Node.js, Docker Compose, and the product prerequisites. It uses a temporary home directory and does not start live lab deployments. The Keycloak guide includes an optional [live browser test](docs/keycloak/guide.md#live-browser-test).
