#!/usr/bin/env python3
"""Apply lab topologies to Docker Compose's normalized stack configuration."""

import argparse
import copy
import json
import os
from pathlib import Path
import tempfile


ALL_ROLES = "master,data_content,data_hot,ingest,remote_cluster_client,ml,transform"
PRESETS = {
    "minimal": {"es01": ALL_ROLES},
    "ingestion": {"es01": ALL_ROLES},
    "lifecycle": {"es01": ALL_ROLES, "es02": "master,data_warm,remote_cluster_client"},
    "multi-cluster": {"es01": ALL_ROLES, "es02": ALL_ROLES},
    "dedicated": {
        "es01": "data_content,data_hot,remote_cluster_client,ml,transform",
        "es02": "master", "es03": "master", "es04": "master",
        "es05": "ingest,remote_cluster_client",
    },
}


def apply_topology(config, setup):
    if setup not in PRESETS and setup != "cluster":
        raise ValueError("Choose a supported deployment setup.")
    if not isinstance(config, dict):
        raise ValueError("The stack configuration must be a JSON object.")
    config = copy.deepcopy(config)
    if setup == "cluster":
        return config
    services = config.get("services", {})
    if not all(name in services for name in ("setup", "es01", "es02", "es03", "kibana")):
        raise ValueError("The stack configuration is missing required services.")
    template = services["es01"]
    if not isinstance(template.get("environment"), dict):
        raise ValueError("Normalize the stack with docker compose config --format json first.")
    nodes = PRESETS[setup]
    masters = [name for name, roles in nodes.items() if "master" in roles.split(",")]
    volumes = config["volumes"]
    data_volume = copy.deepcopy(volumes["data01"])
    for name in ("es01", "es02", "es03"):
        del services[name]
    for name, roles in nodes.items():
        node = copy.deepcopy(template)
        if "container_name" in template:
            node["container_name"] = template["container_name"].replace("es01", name, 1)
        node["depends_on"] = {"setup": {"condition": "service_healthy"}}
        node.pop("ports", None)
        if name == "es01":
            node["ports"] = copy.deepcopy(template["ports"])
        elif setup == "multi-cluster":
            offset = int(template["ports"][0]["published"]) - 9200
            node["ports"] = [
                {"target": 9200, "published": str(9201 + offset), "protocol": "tcp", "host_ip": "127.0.0.1"},
                {"target": 9300, "published": str(9301 + offset), "protocol": "tcp", "host_ip": "127.0.0.1"},
            ]
        environment = node["environment"]
        for key in list(environment):
            if key.startswith("node.attr.") or key in {"cluster.initial_master_nodes", "discovery.seed_hosts", "xpack.searchable.snapshot.shared_cache.size"}:
                del environment[key]
            elif isinstance(environment[key], str):
                environment[key] = environment[key].replace("es01/es01", f"{name}/{name}")
        environment.update({"node.name": name, "node.roles": roles})
        if setup in {"minimal", "ingestion", "multi-cluster"}:
            environment["discovery.type"] = "single-node"
            if setup == "multi-cluster":
                environment["cluster.name"] = "lab-primary" if name == "es01" else "lab-secondary"
        else:
            environment["discovery.seed_hosts"] = ",".join(masters)
            if name in masters:
                environment["cluster.initial_master_nodes"] = ",".join(masters)
        volume_name = f"data{name[2:]}"
        for mount in node["volumes"]:
            if mount.get("source") == "data01":
                mount["source"] = volume_name
        volumes[volume_name] = copy.deepcopy(data_volume)
        if "name" in volumes[volume_name]:
            volumes[volume_name]["name"] = data_volume["name"].replace("data01", volume_name)
        services[name] = node
    services["kibana"]["depends_on"] = {name: {"condition": "service_healthy"} for name in nodes}
    services["kibana"]["environment"]["ELASTICSEARCH_HOSTS"] = "https://es01:9200"
    used_volumes = {mount["source"] for service in services.values() for mount in service.get("volumes", []) if mount.get("type") == "volume"}
    for name in ("data01", "data02", "data03"):
        if name not in used_volumes:
            volumes.pop(name, None)
    if setup == "dedicated":
        command = services["setup"]["command"]
        anchor = '"  - name: kibana\\n"'
        if not isinstance(command, list) or not command or anchor not in command[-1]:
            raise ValueError("The certificate setup command is not recognized.")
        lines = [line for name in ("es04", "es05") for line in (f"  - name: {name}", "    dns:", f"      - {name}", "      - localhost", "    ip:", "      - 127.0.0.1")]
        extra = " ".join(f'"{line}\\n"' for line in lines)
        command[-1] = command[-1].replace(anchor, extra + " " + anchor, 1)
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("setup", choices=["cluster", *PRESETS])
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    temporary = None
    try:
        config = apply_topology(json.loads(args.source.read_text()), args.setup)
        descriptor, temporary = tempfile.mkstemp(prefix=".stack-compose-", dir=args.destination.parent)
        with os.fdopen(descriptor, "w") as output:
            json.dump(config, output, indent=2)
            output.write("\n")
        os.replace(temporary, args.destination)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Could not configure the deployment setup: {error}\n")
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


if __name__ == "__main__":
    main()
