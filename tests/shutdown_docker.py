"""Fake docker executable for the shutdown tests. No Docker daemon is contacted."""

import json
import os
import sys
import time

args = sys.argv[1:]
with open(os.environ["DASHBOARD_TEST_DOCKER_CALLS"], "a") as output:
    output.write(json.dumps(args) + "\n")

project = os.environ["DASHBOARD_TEST_PROJECT"]
worker = os.environ["DASHBOARD_TEST_SERVICE"]
suffix = os.environ["DASHBOARD_TEST_VERSION"].replace(".", "")
workdir = os.environ["DASHBOARD_TEST_WORKDIR"]
project_filter = "label=com.docker.compose.project=" + project
directory_filter = "label=com.docker.compose.project.working_dir=" + workdir
running, stopped = "a" * 12, "b" * 12
image = "sha256:" + "c" * 64
rows = [
    {"ID": running, "Names": f"{worker}_{suffix}", "State": "running", "Status": "Up 3 minutes",
     "Labels": f"com.docker.compose.project={project},com.docker.compose.service={worker}"},
    {"ID": stopped, "Names": f"setup_{suffix}", "State": "exited", "Status": "Exited (0) 3 minutes ago",
     "Labels": f"com.docker.compose.project={project},com.docker.compose.service=setup"},
]

if args == ["ps", "-a", "--filter", project_filter, "--filter", directory_filter, "--format", "{{json .}}"]:
    for row in rows:
        print(json.dumps(row))
elif len(args) == 6 and args[:5] == ["ps", "-a", "--filter", "label=com.docker.compose.project", "--format"]:
    for row, service in zip(rows, [worker, "setup"]):
        print(json.dumps({"container": row, "project": project, "workdir": workdir, "service": service}))
elif args == ["ps", "-aq", "--filter", project_filter]:
    print(running, stopped, sep="\n")
elif args == ["network", "ls", "-q", "--filter", project_filter]:
    print("owned-network")
elif args == ["volume", "ls", "-q", "--filter", project_filter]:
    print("owned-volume")
elif args == ["stop", "--time", "10", running]:
    while os.path.exists(os.environ.get("DASHBOARD_TEST_STOP_GATE", "")):
        time.sleep(0.02)
elif args == ["inspect", "--format", "{{.Image}}", running, stopped]:
    print(image, image, sep="\n")
elif args == ["inspect", "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', running, stopped]:
    print(workdir, workdir, sep="\n")
elif args == ["image", "ls", "-a", "-q", "--no-trunc"]:
    print(image)
elif args == ["ps", "-aq", "--filter", "ancestor=" + image]:
    pass
elif args not in [
    ["stop", "--time", "30", running, stopped],
    ["rm", running, stopped],
    ["network", "rm", "owned-network"],
    ["volume", "rm", "owned-volume"],
    ["image", "rm", image],
]:
    print("Unexpected fake Docker operation: " + repr(args), file=sys.stderr)
    sys.exit(91)
