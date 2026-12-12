<p align="center">
  <img src="docs/assets/logo-readme.png" alt="Elastic deployment lab" width="720">
</p>

# Idea / Shout out

Shout out to jlim0930 [Link to the repo](https://github.com/jlim0930/scripts/blob/master/deploy-elastic.sh). The script is the basis for this repo :)

# Elastic deployment lab

A local dashboard and command-line toolkit for creating and managing Docker-based Elastic labs. Choose an architecture with Kibana, select compatible add-ons and available releases, and run multiple isolated deployments side by side.

## Current capabilities

| Capability | What you can do |
| --- | --- |
| Six base architectures | Choose Minimal, Cluster, Data lifecycle, Ingestion, Multi-cluster or Dedicated-role labs. All include Elasticsearch and Kibana. Ingestion also includes Fleet/Elastic Agent. |
| Eight [guided exercises](docs/scenarios.md) | The lab sets up the topology, synthetic data and exercise resources for you. Follow the Console requests and check the expected results on Overview. |
| Optional components | Add Fleet Server, Stack monitoring, Snapshots with MinIO, Enterprise Search, Standalone APM, LDAP and Sample data where the selected version supports them. Add components to an existing lab without rebuilding its base stack. |
| Compatible release discovery | Load stable Elastic 6.x–9.x releases from Elastic's Docker catalog, filtered by the preset and selected component images. Refresh releases on demand; failed lookups and cached results are shown explicitly. Presets other than Cluster require 8.x–9.x. |
| Parallel deployments | Create labs with different versions, or the same version in different base directories. Each new lab gets its own versioned directory, Compose project, networks, volumes, and host ports. Switch between saved labs, including stopped ones. |
| Deployment review and port reservation | Review the exact version, directory, and host-to-container mappings before creation. Check saved reservations, Docker forwarding, and host listeners; recheck the reviewed ports before reserving them. Optional component ports stay reserved while the lab is stopped. |
| Live container overview | See names, images, state, health, and published ports with automatic three-second refresh. Filter containers by name or image, inspect saved port assignments, and open the selected lab's running Kibana. |
| Downloaded Docker images | Browse locally stored Elastic lab and add-on images, including MinIO and OpenLDAP, grouped by repository with product logos and downloaded versions. Each version keeps its image ID and size. Unrelated images are hidden. |
| Container and stack controls | Start, stop, or restart one container or the selected stack. One-time setup services are excluded from start/restart, and controls are locked while an action runs. |
| Deployment progress | Follow image downloads, setup, and startup in the activity log. See command failures and incomplete setup markers; credential-related output is hidden. |
| Cleanup and exit choices | Keep containers running, stop and retain the lab, delete the deployment while keeping images, or also remove its unused images. Apply cleanup immediately or on dashboard exit; data deletion requires typing `DELETE`. |
| Persistent local catalog | Remember deployment directories, selection, Compose identities, and port reservations in SQLite. Discover CLI-created labs and retain support for legacy deployments. Configuration and credentials stay in each deployment directory. |
| Dashboard and CLI access | Use a browser dashboard with no package dependencies or build step, or run `script.sh` directly. The dashboard binds to loopback and requires same-origin requests and a per-product token for changes. |

Use a base architecture for your own experiments, or choose a guided scenario for a prepared exercise. Creating another version makes a separate lab. The dashboard restores saved deployments and live container status after a restart. In-place upgrades, mixed versions in the dashboard and resuming interrupted setup are unsupported.

## Open the dashboard

From the [Deployment Labs root](../README.md), start the shared web server once with Python 3.10 or later.

```sh
python3 server.py
```

Open **http://127.0.0.1:8765/** and choose **Elastic**, or go directly to **http://127.0.0.1:8765/elastic/**. Use **Switch product** to return to the chooser. Use `--port 8766` to change the shared port. The original `python3 ui/server.py` command from `elastic-lab/` starts the same service. This dashboard has no package dependencies or build step.

The sidebar opens four pages: **Overview** (`/elastic/`) contains deployment setup, selection, summaries, and container controls; **Port assignments** (`/elastic/ports`) has its own **View deployment** dropdown for browsing any lab’s saved port mappings, including stopped deployments; **Docker images** (`/elastic/images`) groups downloaded images for the supported Elastic labs and their add-ons by repository, with the product logo and name on the left and each version’s tag, image ID, and size alongside; **Activity** (`/elastic/activity`) shows only its progress and logs. The image list includes all downloaded versions of Elasticsearch, Kibana, Metricbeat, Filebeat, Elastic Agent, Enterprise Search, APM Server, MinIO, and OpenLDAP, even when unused by a deployment. It matches their known repositories, hiding unrelated images, custom registry copies, and unnamed images. The list refreshes every three seconds while open, or with **Refresh**, and labels recognized images without tags as **Untagged**. Switching pages preserves your setup draft and keeps status updates running. Choose the deployment for container controls and exit behavior on Overview; browsing ports is read-only and preserves that selection.

The server runs on the same machine and under the same user account as Docker and `script.sh`. Choose the deployment directory in the setup panel. New deployments append the version without dots: the default base `~/elasticstack` becomes `~/elasticstack_912` for version `9.1.2`. Multiple deployments can run together, including different Elastic versions. Use **New deployment version** to create another lab and the **Deployment** selector to return to an existing one. To run the same version twice, choose different base directories.

New labs have a unique Compose project derived from the version and resolved directory, such as `es_912_<directory-hash>`. Compose generates container names within that project; networks and volumes are isolated too. Internal service names stay unchanged. Existing labs keep their saved project (including legacy `es`), container names, and ports. Cleanup checks the selected project and directory before removing resources.

Before deploying, install Python 3.10+, Docker with Compose, Bash, `jq`, `curl`, and OpenSSL. Docker must be running and accessible to your account. The script also requires Linux `vm.max_map_count` to be at least `1048576`; on macOS it skips that check. Configure this on the Docker host as needed:

```sh
sudo sysctl -w vm.max_map_count=1048576
```

## Windows 11 with WSL 2

Run the dashboard and CLI inside **Ubuntu on WSL 2**, with Docker Desktop providing Linux containers. WSL 1 and native PowerShell execution of `script.sh` are not supported. This workflow has automated compatibility checks, but an actual Windows 11 deployment smoke test is still pending; the WSL-specific tests use simulated system commands.

1. In **PowerShell as administrator**, install Ubuntu if needed:

   ```powershell
   wsl --install -d Ubuntu
   ```

   Restart Windows if requested, open Ubuntu, and create your Linux user. Then run these commands in PowerShell:

   ```powershell
   wsl --update
   wsl --version
   wsl --list --verbose
   ```

   Ubuntu must show `VERSION 2`. For an existing WSL 1 installation, back up its files before running `wsl --set-version Ubuntu 2`. See [Microsoft's installation guide](https://learn.microsoft.com/en-us/windows/wsl/install) and [WSL commands](https://learn.microsoft.com/en-us/windows/wsl/basic-commands).

2. Install and start [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/), meeting its Windows and hardware requirements. Enable **Use WSL 2 based engine** and **Settings → Resources → WSL Integration → Ubuntu**, then apply the changes. Use **Linux containers**; if WSL Integration is missing, switch out of Windows container mode. Follow [Docker's WSL setup](https://docs.docker.com/desktop/features/wsl/) to remove any separately installed Docker Engine/CLI in Ubuntu before using Desktop integration; running both can conflict.

3. In the **Ubuntu terminal**, install the script's Linux dependencies and verify Docker access as your ordinary Linux user:

   ```sh
   sudo apt-get update
   sudo apt-get install -y python3 jq curl openssl procps iproute2
   docker info
   docker compose version
   ```

   Both Docker commands must succeed without `sudo`. Keep the repository, deployment directories (`WORKDIR`), and catalog in the WSL Linux filesystem, for example `~/deployment-labs`, `~/elasticstack_912`, and the default `~/.config/elastic-deployment-lab/deployments.sqlite3`. Avoid `/mnt/c`, Windows network shares, and synchronized folders for these files: Linux permissions, bind mounts, and SQLite locking matter here. [Microsoft recommends Linux storage for Linux workloads](https://learn.microsoft.com/en-us/windows/wsl/filesystems). Use Linux paths and LF line endings when copying an existing Windows checkout.

4. With Docker Desktop running, set the Elasticsearch kernel limit from **PowerShell**:

   ```powershell
   wsl -d docker-desktop -u root -- sysctl -w vm.max_map_count=1048576
   ```

   WSL 2 distributions share a kernel. In Ubuntu, `sysctl -n vm.max_map_count` must report `1048576` or higher. Reapply the setting after restarting WSL/Docker unless you make it persistent. One persistence option is to merge this into `%USERPROFILE%\.wslconfig`:

   ```ini
   [wsl2]
   kernelCommandLine = "sysctl.vm.max_map_count=1048576"
   ```

   Preserve existing sections and settings. If `kernelCommandLine` already exists, append the argument to its existing value, replacing an older `sysctl.vm.max_map_count` argument; do not create a second key or overwrite unrelated arguments. Save work and stop labs before quitting Docker Desktop and running `wsl --shutdown` in PowerShell: this stops **all** WSL distributions. Restart Docker Desktop and Ubuntu, then verify the value again. Alternatively, Elastic documents persisting `vm.max_map_count = 1048576` in `/etc/sysctl.conf` inside `docker-desktop` on Windows 11. See [Elastic's Docker requirements](https://www.elastic.co/docs/deploy-manage/deploy/self-managed/install-elasticsearch-docker-prod) and [Microsoft's WSL configuration reference](https://learn.microsoft.com/en-us/windows/wsl/wsl-config).

5. Copy the full Deployment Labs directory to your Ubuntu home directory and launch the shared server as your regular user.

   ```sh
   cd ~/deployment-labs
   python3 server.py
   ```

   Open **http://127.0.0.1:8765** in your Windows browser, choose **Elastic**, and start with **Minimal lab**. You can also use the CLI from the same directory with `bash elastic-lab/script.sh stack 9.1.0 minimal`, subject to image availability. Do not use `sudo` to launch either interface, because it changes the home directory, catalog, and ownership of generated files.

Allow room for Windows and Docker as well as the lab. As starting estimates, budget about 4 GB of WSL memory for Minimal, 8 GB for Cluster, and more for Dedicated-role labs, add-ons, or parallel deployments; these are not measured guarantees. A Windows machine with 16 GB RAM is a practical starting point for one small lab. WSL defaults to a memory ceiling of 50% of host RAM; adjust its `memory` setting if needed without replacing existing `.wslconfig` settings. Monitor usage as the dataset grows.

[Windows normally reaches WSL services through localhost](https://learn.microsoft.com/en-us/windows/wsl/networking). Keep localhost forwarding enabled when using WSL's default NAT networking. The port review sees Docker mappings and Linux listeners, but cannot guarantee that Windows applications, excluded port ranges, VPNs, or firewall settings will permit the same ports. If the Windows browser cannot connect, first check the URL inside Ubuntu with `curl`; resolve the Windows conflict or forwarding problem, and use `--port 8766` if only the dashboard port is occupied. Container host-monitoring integrations observe the Linux Docker/WSL environment; collecting Windows host events requires a separately installed Windows agent.

Fleet advertises the detected WSL IP for its server and Elasticsearch output. Agents on Windows or another LAN machine need URLs they can actually reach, matching certificates, and appropriate port forwarding/firewall configuration. Configure those in Kibana's Fleet settings for remote enrollment; replacing the URLs with `localhost` would point a containerized agent at itself. Filebeat's container-log collection assumes the Docker daemon's standard `/var/lib/docker/containers` location; a custom Docker data root needs a matching volume configuration.

Choose a recent compatible Elastic release for the first test. Image availability does not guarantee that every legacy release runs on a modern WSL/Docker kernel: for example, Elasticsearch 8.0.0–8.4.3 and 7.15.1–7.17.6 have documented startup failures on cgroup v2 with their bundled JDK. This is a local lab workflow, not a claim of Elastic vendor support for WSL. See [Elastic's support matrix](https://www.elastic.co/support/matrix).

An alternative is Docker Engine plus the Compose plugin installed directly in Ubuntu WSL 2 using [Docker's Ubuntu instructions](https://docs.docker.com/engine/install/ubuntu/). In that setup, manage the daemon inside Ubuntu, make it accessible to your user, and apply/persist the kernel limit there. Use one Docker installation for this distro; do not also enable Docker Desktop integration for it. No Windows, WSL, or Docker configuration is installed or changed automatically by this project.

## Use the interface

Use **×** to dismiss the activity banner or the update in Monitor. A change in the outcome or a new job brings the update back. A failed action opens the log once. Collapsing it sticks through status refreshes. **Close** on the Activity page returns to Overview.

For supported services, Monitor shows **Open UI**, **Open API**, **View status** or **View health** beside the container controls. Each link uses the actual published port of the running service. The MinIO link checks the health endpoint on its S3 port.

1. Choose a **Deployment preset**, then optional components. The version list updates to show stable releases available for the selected architecture and Elastic images. Cluster lab supports 6.x–9.x; the other presets require 8.x–9.x, Python 3, and Docker Compose V2. Versions come from Elastic's public Docker catalog, not a hardcoded list. **Refresh releases** checks those components again and selects the newest compatible release for a new deployment. For an existing stack, it shows the newest compatible release while keeping the installed version selected. Automatic list updates preserve a manually selected version if it is still compatible. A failed lookup is shown explicitly; any cached result is labeled as such and does not claim to be the latest release.
2. Select a version, adjust **Deployment directory** if needed, and click **Review new Elastic … deployment**. The review names the new version, shows its exact directory and host-to-container port mappings, and identifies the existing lab that continues separately. Click **Create Elastic … deployment** to confirm; canceling leaves your draft without reserving ports or creating a lab. Use an absolute path or `~/`; spaces are supported, and an already matching suffix is not added twice. The dashboard calls `script.sh` for the base stack, then the selected add-ons. Each existing stack keeps its directory, version and preset; choose more components and click **Add components**. Use **New deployment version** to unlock a separate setup form while keeping the current lab. Container controls and exit behavior continue to target the selected lab until the new deployment starts. Switching is disabled during an action.
3. Watch image downloads and setup in **Deployment progress**. If an add-on command fails, the dashboard logs the error and continues with the remaining selected components. The final result lists every failed component and keeps the deployment marked incomplete, even if later components succeed. A failed base stack stops deployment because all add-ons depend on it. The container table refreshes every three seconds and shows names, image tags, state, health, and port mappings. A completed command is separate from a container becoming healthy.
4. Use **Start**, **Stop**, and **Restart** beneath a container's name to control just that container, including starting or restarting a crashed service. Buttons reflect its current state and are disabled while another action is running or Docker is unavailable. **Stack controls** applies these actions to the entire stack. One-time setup services are excluded from start/restart. **Open Kibana** appears when Kibana is running with a published port. In the **Monitor** pane, **Copy elastic password** copies the selected deployment's password for the `elastic` user; allow clipboard access if your browser requests it.
5. In **Monitor**, **Stack controls** combines **Start**, **Restart**, **Stop**, **Stop and delete (w/o images)**, and **Stop and delete (with images)**. These apply immediately and keep the dashboard open without changing your saved exit behavior. Both delete actions require typing `DELETE` and permanently remove the deployment and its stored data. Follow cleanup in **Deployment progress**. Cleanup remains available for partial deployments with no containers. To try a different version while retaining this lab, use **New deployment version**; creating another lab never upgrades or deletes the selected one.

Every entry under **Selected deployment** shows its live container summary: **UP**, **STARTING**, **STOPPED**, **DEGRADED**, or **UNKNOWN**. Successful completed setup tasks do not prevent UP; unfinished setup tasks keep the deployment STARTING. When all containers are exited or dead, the deployment shows STOPPED regardless of exit codes; individual container failures remain visible in the table. Otherwise, failures, unhealthy/restarting/paused containers, or a mix of stopped and active services show DEGRADED. Existing deployments with no containers show STOPPED; uncreated deployments retain Not deployed. UNKNOWN means status could not be determined. These summaries refresh with the container table using one Docker snapshot for all listed deployments. UP describes observed containers, does not detect removed service containers, and does not guarantee readiness for services without health checks.

| Setup | Components | Best for |
| --- | --- | --- |
| Minimal lab | 1 Elasticsearch node + Kibana | Learning, demos, lower resource use |
| Cluster lab | 3 Elasticsearch nodes + Kibana | Shards, replicas, node failures and recovery |
| Data lifecycle lab | Hot/content node + warm node + Kibana | Practicing how older data moves between storage tiers |
| Ingestion lab | Elasticsearch + Kibana + Fleet/Elastic Agent | Collecting and processing logs, metrics and traces |
| Multi-cluster lab | Two separate Elasticsearch clusters + Kibana | Cross-cluster search and replication experiments |
| Dedicated-role lab | 3 master nodes + separate data and ingest nodes + Kibana | Learning larger deployment architectures |

Use **Preview** to open the [SVG diagram](ui/architectures) for any architecture or guided scenario above Monitor. Zoom from 50% to 300%, scroll to explore and choose **Fit** to reset. **Retry** reloads a failed diagram. **Close**, Escape or a second click on **Preview** closes it. Status refreshes preserve zoom. Choosing another preset or reopening resets it to 100%.

Choose one of the [eight guided scenarios](docs/scenarios.md) to prepare a lab with sample data, instructions and an expected result. The Console requests in Overview can be selected as a block. Guided scenarios require Elastic 8 or 9. Their Elasticsearch and Kibana ports are bound to loopback.

Cluster lab is the default, including for deployments created before presets were added. The setup in `$WORKDIR/SETUP` stays fixed for that deployment. Choose **New deployment version** and a different base directory to try another setup while keeping this one.

Ingestion lab includes Fleet Server and Elastic Agent; add integrations in Kibana to collect your data. Data lifecycle lab configures the node tiers; create lifecycle policies and ingest data in Kibana to practice moving it. Multi-cluster lab gives each cluster an independent data volume and bootstrap configuration. With port offset zero, the primary endpoint is `https://localhost:9200`, the secondary is `https://localhost:9201` (transport port `9301`), and both use the generated CA and initial elastic credentials. Kibana connects to the primary cluster; configure remote connections and replication exercises yourself. Dedicated-role lab uses five Elasticsearch containers plus Kibana, so allow substantially more memory than Minimal lab. Small topologies can be yellow when replica shards have no second eligible data node; startup still requires an authenticated, non-red primary cluster.

| Component | Provides | Supported releases |
| --- | --- | --- |
| Elasticsearch + Kibana | Search and analytics stack in the selected lab architecture | Stable 6.x–9.x images available in Elastic's catalog; subject to the preset's version limits |
| Stack monitoring | Metricbeat and Filebeat for stack metrics and logs | 6.5+ |
| Snapshots | Local MinIO snapshot repository | 6.x–9.x; uses `cgr.dev/chainguard/minio:latest` for the server and bucket setup |
| Fleet Server | Fleet Server and Elastic Agent for agent management and modern APM integrations | 7.13+ |
| Enterprise Search | Enterprise Search service connected to the lab | 7.7 through 8.x |
| Standalone APM | Legacy APM Server | 6.x through 7.15.x |
| LDAP | Example OpenLDAP server, realm, test users, and role mappings | 7.x–9.x |
| Sample data | 24 synthetic web requests in `lab-events`, with no extra container | 6.x–9.x on supported base presets, included in all 8.x–9.x exercises |

Fleet and standalone APM cannot run together in this setup because they both publish port 8200. For APM on 7.16+, select Fleet and add the APM integration in Kibana. Add-ons use the selected stack version; the interface does not offer mixed versions or an in-place stack upgrade.

Run the following CLI examples from `elastic-lab/`, including `bash script.sh stack 9.1.0` or `bash script.sh fleet 9.1.0`, subject to image availability. To select a base topology, pass its ID as the third argument: `bash script.sh stack 9.1.0 minimal`. IDs are `minimal`, `cluster`, `lifecycle`, `ingestion`, `multi-cluster`, and `dedicated`. For Ingestion lab from the CLI, run `bash script.sh fleet 9.1.0` after deploying its base; the dashboard does both steps automatically. Existing labs retain their settings. New labs reserve available host ports automatically.

New CLI deployments also use versioned directories. For example, `bash script.sh cleanup 9.1.2` deletes `~/elasticstack_912`; append `--images` to remove its unused images too. An explicit environment value is an exact path: `WORKDIR="/srv/my lab_912" bash script.sh stack 9.1.2`, followed by the same `WORKDIR` for add-ons and cleanup. New CLI-created labs enter the same SQLite catalog and appear in the dashboard selector, even while stopped. Older CLI deployments can still be discovered through their Compose containers. You can also select it explicitly: `WORKDIR="/srv/my lab_912" python3 ui/server.py`. Matching legacy deployments in `~/elasticstack` remain supported without being renamed; plain `cleanup [--images]` still targets that legacy path unless `WORKDIR` is supplied.

For example, the first command below creates a guided exercise with data already loaded. The second adds sample data to an existing base lab. Replace the version with the one you selected.

```bash
bash script.sh stack 9.4.0 log-search
bash script.sh datagen 9.4.0
```

## Ports and directory storage

New labs reserve an available offset for their published ports and save it as `PORT_OFFSET` in `$WORKDIR/.env`. The first lab can use the usual ports if they are free; later labs use other offsets. Reservations cover the base stack and optional components, so adding Fleet or snapshots later does not take another lab’s ports. Stopped labs keep their reservations until explicitly cleaned up. **Port assignments** lets you browse each lab’s saved host-to-container mappings even while stopped or Docker is unavailable; the container table shows actual published mappings. The ports dropdown also works during an active job. If the dashboard connection is lost, the open page can still browse its last loaded assignments, labeled as a disconnected view; reload requires the dashboard server. These saved reservations are not a live availability check. **Open Kibana** uses the selected lab’s published port. Host-side setup calls use those same saved ports, while container-to-container addresses retain their standard ports on isolated networks.

Before creating a deployment, the review checks saved reservations in both the Elastic and Cribl catalogs, configured port forwarding for running and stopped Docker containers, and ports in use on the host. Creation checks the exact reviewed ports again and saves the reservation before launching setup. If those ports have become unavailable, creation stops and asks for a fresh review instead of silently changing the mappings. The CLI uses the same allocator and conflict checks without the dashboard review step.

Both launchers lock the [two local SQLite catalogs](../README.md#how-reservations-work) in the same order during allocation. The catalog stores paths, project identity, offset, selection, and initialization state. Configuration, credentials, and live status remain in the deployment directory and Docker. Keep both catalogs on a local filesystem.

Deployment directories must be separate: a lab cannot contain another registered lab or the catalog itself. Cleanup checks this again before deleting anything. A failed setup can also be removed from the selector through the confirmed cleanup controls, even if no directory was created.

Port reservations coordinate this tool’s deployments. An unrelated application can still occupy a reserved port while a lab is stopped; Docker will then report a bind failure when that lab starts. Stop that application before retrying. Two versions whose dotless suffixes coincide (for example `9.1.12` and `9.11.2`) need different base directories; existing version checks prevent reusing one lab for the other.

## Exiting and reconnecting

In **Exit behavior** at the top of **Stack overview**, choose what happens to the selected Elastic deployment. **Exit dashboard** closes the shared server and leaves Cribl containers in their current state. Ctrl+C and terminal closure apply each loaded product’s exit mode. Switching products leaves those settings intact.

| Mode | What happens on exit |
| --- | --- |
| **Exit 1: Keep containers running** (default) | Containers and their ports stay active. Restarting the dashboard detects their current names, images, states, health, and ports from Docker. |
| **Exit 2: Stop containers, keep everything** | Stop this stack's containers and retain their saved port reservations. Keep containers, networks, volumes, configuration, data, and images for reuse. |
| **Exit 3: Delete containers, networks and volumes** | Stop and remove this stack's containers, networks, volumes, and the entire active `$WORKDIR` directory (for example `~/elasticstack_912`), including all configuration and stored data. Keep images. |
| **Exit 4: Delete everything, including images** | Perform Exit 3 and remove this deployment's images. Images still used by other containers, including stopped containers, are kept and reported in the terminal. Unrelated images are unaffected. |

In **Exit behavior**, Exit 3 and Exit 4 require typing `DELETE` before saving the mode. This arms deletion for the current session, including Ctrl+C and terminal closure; it does not delete anything immediately. The **Stop and delete** buttons in **Monitor** run the same cleanup immediately after confirmation and keep the dashboard open. Data deletion cannot be undone. Confirmation shows the active directory, including its version suffix. Cleanup targets the selected lab’s saved Compose project and exactly that directory, preserving sibling deployments; it never uses a global Docker prune.

Exit 3 and Exit 4 stop the selected containers and remove their networks and volumes. Exit 4 and `cleanup --images` use the exact image IDs from verified containers and the private `$WORKDIR/.deployment-images` receipt. Older records containing only tags cannot identify an image after its containers are gone, so cleanup leaves those images in place. Shared images are also kept. If Docker refuses an image removal, the directory, receipt and reservation stay available for a retry. The directory is deleted after all requested removals succeed.

All modes release the dashboard's listening port (`8765` by default). Wait for the terminal's completion message before starting a new dashboard while cleanup is in progress. The choice resets to Exit 1 on every new launch, when switching labs, and when creating a different lab. Exit behavior affects only the selected deployment; other labs retain their running or stopped state. Closing the browser tab does not exit Python. Normal termination signals, including SIGTERM and terminal hangup, follow the saved choice. Force-killing Python or powering off the host cannot run graceful cleanup. Open dashboard tabs synchronize the choice; an exit request from a stale tab is rejected if its displayed mode no longer matches.

An active deployment command is interrupted when the dashboard exits; already-created containers follow the selected mode. Interrupted setup remains marked incomplete in Exit 1 and Exit 2. Let deployment finish before exiting if you want the entire setup to complete. If the deployment command cannot be terminated, destructive cleanup is skipped. Cleanup failures are reported in the terminal with a nonzero exit status, while the dashboard socket is still released.

If startup reports that the address is already in use, another process is still listening. Exit the existing dashboard through its own **Exit dashboard** button or its terminal, or choose a different port. The dashboard will not kill an unrelated listener to take the port.

## Local access and activity

The dashboard binds only to `127.0.0.1`. Mutations require a per-product token and same-origin requests, and Docker commands target the selected deployment’s project and directory. Do not expose this administrative interface through a public proxy. Deployment output is bounded in memory and credential-related lines are hidden; generated credentials stay in the owner-readable `$WORKDIR/.env`. New deployments do not create a `notes` file. Existing 6/7 deployments retain support for final passwords stored in legacy `notes`. The server does not serve deployment files; the copy button requests only the `elastic` password through a same-origin, token-protected endpoint with caching disabled. Passwords are never included in status responses or displayed in the page.

The directory catalog, selected lab, Compose identities, and reserved port offsets are stored in `~/.config/elastic-deployment-lab/deployments.sqlite3`. The previous `workdir.json` selection is imported on first launch and kept as `workdir.json.migrated`. With no saved selection, catalog entries or default directory, the dashboard checks running and stopped containers against the identity in the deployment files. Set `ELASTIC_WORKDIR` when more than one lab matches.

Activity logs last for the current server session and clear when you switch deployments. A failed or interrupted CLI or dashboard setup leaves `.dashboard-incomplete` in the deployment directory. Inspect the files and logs before deliberately rebuilding. Earlier CLI versions may have left partial deployments without a marker. The CLI keeps generated passwords out of its console output. Use **Copy elastic password** or read the private `.env` file locally.

## Checks

Run the [combined suite](../README.md#tests) to include cross-product checks. For Elastic alone, run the following commands from `elastic-lab/`.

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
node --check ui/app.js
node --check ../deployment_labs/dashboard.js
node tests/test_ui_versions.js
node tests/test_ui_exit_modes.js
node tests/test_ui_setups.js
node tests/test_ui_containers.js
node tests/test_ui_password.js
node tests/test_ui_deployment_status.js
node tests/test_ui_navigation.js
for test in tests/test_*.sh; do bash "$test" || exit; done
```

The default suite uses mocks and Compose configuration checks. For an opt-in test with temporary Docker deployments, see [live scenario checks](docs/scenarios.md#live-checks).
