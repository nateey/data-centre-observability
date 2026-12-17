# Design decisions

Short notes on why the code looks the way it does. Each one comes from a
failure mode I have seen in real monitoring systems.

## 1. A collector that reports success while collecting nothing

**Failure mode:** a BMC times out on every endpoint inside the adapter
without raising, returns an empty list, and the run reports `0 failed`.
Dashboards quietly lose a host.

**Decision:** the runner treats an empty result as `no_records`, which is
in `FAILED_STATUSES`. Every device also gets a `device_poll` row, so "missing
host" is queryable data, not an absence.

## 2. HTTP 200 is not "healthy"

**Failure mode:** after an HA failover, the standby manager still answers
`/metrics` with an empty `200 OK`. A scraper pinned to it logs success while
cluster metrics disappear.

**Decision:** `exporters.first_healthy()` tries each endpoint in order and
accepts the first one that contains a sentinel metric (`ceph_health_status`,
`DCGM_FI_DEV_GPU_UTIL`, `node_cpu_seconds_total`). The record carries
`scrape_ok_num` and which endpoint won, so you can alert on `scrape_ok_num=0`.

## 3. Skipped is not clean

**Failure mode:** a scheduler fires while the previous run still holds the
lock. The collector prints nothing, the scheduler parses `{}`, and the run
looks like "zero failures".

**Decision:** a held lock prints `{"status": "skipped"}`. The n8n Summarize
node treats `skipped` as "no data", not "all ok".

## 4. Exit codes the scheduler can use

`0` ok, `1` partial (some devices failed), `2` failed (all devices failed or
the sink rejected the push). The n8n workflow uses `continueOnFail` so the
Summarize node sees the exit code instead of n8n hiding it.

## 5. Vendor adapters, not vendor scripts

One script per *function* (metrics vs inventory, different cadences and
sinks), adapters per *vendor*. A vendor with an identical Redfish tree is an
alias in `ADAPTERS`, so the `vendor` label stays truthful without duplicated
code.

## 6. SNMP via the net-snmp CLI

The exact command a collector runs can be pasted into a shell to reproduce a
failure, which is how network teams debug anyway. Only standard MIBs are used
so the collector is vendor-neutral. Authentication failures are raised;
per-OID errors are tolerated, and reachability is checked explicitly via
`sysName`.

## 7. Ports that *should* be up

Polling every interface is noisy; polling only oper-up ports hides a lost
link. The SNMP collector keeps oper-up ports **plus** admin-up ports that have
a description, marked `expected_up_num=1`. A lost uplink then shows as
`oper_up_num=0` on a port that is expected to be up.

## 8. Cardinality budget for Prometheus

Exporters expose thousands of series; dashboards use dozens. The agent config
uses `metric_relabel_configs` keep-lists and `labeldrop` (UUIDs, hostnames,
PCI IDs) to ship only what is used, and keeps CPU `idle` + `iowait` only
(utilisation = 1 − idle).

## 9. Secrets

Inventory files reference credentials by environment-variable *name*.
Prometheus reads the remote_write password from `password_file`. Nothing
secret is committed; `.env`, `inventory.yaml` and `prometheus/secrets/` are
gitignored.
