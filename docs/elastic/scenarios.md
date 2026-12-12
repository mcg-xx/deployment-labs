# Guided Elastic labs

Choose a scenario under **Deployment preset** in [Elastic Overview](http://127.0.0.1:8765/elastic/). Select an available Elastic 8.x or 9.x release, review the ports and create the lab. Each scenario selects its own architecture and includes **Sample data**. The Elasticsearch and Kibana endpoints for these exercises use loopback.

Open Kibana from Monitor. Sign in as `elastic` using **Copy elastic password**. In **Dev Tools → Console**, run the requests shown in **Scenario instructions** one at a time. Click a request block to select it for copying. The guide remains available when you return to that deployment.

## Exercises

| Preset and CLI ID | What the lab prepares | What to check |
| --- | --- | --- |
| Investigate web errors (`log-search`) | A single Elasticsearch node with a `lab-events` index | `GET lab-events/_search?q=status:503` finds four errors, all from checkout. |
| Compare service latency (`service-latency`) | Eight requests per service | Run the aggregation from Overview. Checkout averages 335 ms, search 135 ms and catalog 75 ms. |
| Enrich events at ingest (`ingest-enrichment`) | A default pipeline named `lab-severity` | Simulate a 503 response. The pipeline assigns the severity `error` to four stored requests. |
| Remove contact details (`sensitive-data`) | A pipeline that removes the synthetic `contact` field before indexing | The simulated record retains its status. `GET lab-events/_count?q=_exists_:contact` returns zero. |
| Filter requests with an alias (`filtered-alias`) | A filtered alias named `lab-errors` over the sample index | Compare `GET lab-errors/_count` with `GET lab-events/_count`. The alias returns four requests and the index retains 24. |
| Follow a lifecycle policy (`lifecycle-policy`) | Hot and warm nodes and a managed index | `GET lab-events/_ilm/explain` identifies `lab-hot-warm`. Inspect the seven-day warm phase and its read-only action in the policy. There is no delete phase. |
| Recover a replica (`replica-recovery`) | Three primary shards with one replica each, placed on the two hot nodes | In Monitor stop only `es02`. All 24 requests remain available on `es01`. Start `es02` and check for six active shard copies and green health. |
| Compare independent clusters (`cluster-comparison`) | Separate primary and secondary clusters with identically named indices | Kibana queries `lab-primary` with 24 events. Open the `es02` API from Monitor and append `/lab-events/_count` to check the 12 events on `lab-secondary`. |

## Sample data and the CLI

From `deployment_labs/elastic/`, use the exercise ID as the third argument. A new lab gets a versioned directory. Choose another directory for a second lab at the same version.

```bash
bash script.sh stack 9.4.0 log-search
WORKDIR="$HOME/elastic-latency" bash script.sh stack 9.4.0 service-latency
```

For an existing base lab, choose **Sample data** and **Add components**, or run `bash script.sh datagen 9.4.0` with its exact installed version and directory. Base labs support sample data on their usual versions, including 6.x and 7.x for Cluster. This loads a single batch of 24 synthetic requests. The importer uses the local certificate authority and [bulk create operations](https://www.elastic.co/docs/api/doc/elasticsearch/operation/operation-bulk). It needs no separate container, download or external dataset.

The importer checks for existing index, alias, pipeline and policy names before writing. It checks both clusters first for the comparison exercise. A successful run saves `datagen-compose.yml` as a component marker and a guided deployment also saves `SCENARIO.json`. Repeating the sample command then leaves the data unchanged. If setup is interrupted, inspect the activity log and the affected resources before rebuilding. Cleanup permanently deletes the selected lab's data.

## Live checks

All eight exercises passed with Elastic 9.4.0 on December 12, 2026. The [recorded results](assets/scenario-validation.json) include the observed counts, averages, policy name and recovery checks. The lifecycle check confirms the assigned policy at setup time. It does not wait seven days for the transition.

Run these checks from the repository root. The opt-in runner creates a separate Docker deployment for each named exercise, repeats the sample command, checks the results over HTTPS and removes the test deployment while keeping downloaded images. It stops and restarts the temporary `es02` container for replica recovery. If cleanup fails, the runner stops and reports the retained path.

```bash
python3 tests/elastic/live_scenarios.py log-search filtered-alias
python3 tests/elastic/live_scenarios.py --version 9.4.0 --report /tmp/elastic-scenarios.json
```

Omit the IDs to run all eight. The [standard test suite](../../README.md#tests) uses mocked services and does not start these labs.
