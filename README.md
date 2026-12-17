# data-centre-observability

Python collectors that turn a data centre's hardware, network, OS and GPU
telemetry into clean, alert-ready time series. Scheduled by **n8n**, scraped
by a **Prometheus agent**, and shipped to **OpenObserve** for dashboards in
**Grafana**.

![python](https://img.shields.io/badge/python-3.10%2B-blue)
![tests](https://img.shields.io/badge/tests-unittest-green)

> A clean-room reference implementation of patterns I built and run in
> production. All hosts are fictitious and every IP is deliberately invalid (e.g. 300.0.0.11).

## What it collects

| Collector | Protocol | Devices | Example signals |
|---|---|---|---|
| `redfish` | Redfish (HTTPS/JSON) | Server BMCs: Supermicro, Gigabyte, Quanta, Dell, HPE, blade enclosures | power state, health rollup, PSU watts, fans, temperatures, voltage rails, NIC link |
| `snmp` | SNMPv3 (net-snmp, SHA-256 / AES) | Switches, firewalls | uptime, CPU, per-port octets/errors, "expected-up" port loss |
| `exporters` | Prometheus text format | node_exporter (OS), NVIDIA DCGM (GPU), Ceph MGR | exporter health, failover to a healthy endpoint, metric summaries |
| `http-probe` | HTTP | APIs, portals | up/down, latency, typed error (timeout, 5xx, rate-limited, TLS) |
| Prometheus agent | remote_write | node_exporter, DCGM | OS and GPU metrics with keep-lists to control cardinality |

## Architecture

```mermaid
flowchart LR
  subgraph Estate
    BMC["Server BMCs (Redfish)"]
    NET["Switches / firewalls (SNMPv3)"]
    NODE["node_exporter (OS)"]
    GPU["DCGM exporter (GPU)"]
    API["HTTP services"]
  end
  subgraph Collector host
    N8N["n8n schedules"] --> PY["Python collectors (dco)"]
    PROM["Prometheus agent"]
  end
  BMC --> PY
  NET --> PY
  API --> PY
  NODE --> PY
  NODE --> PROM
  GPU --> PROM
  PY -->|JSON ingest| OO[(OpenObserve)]
  PROM -->|remote_write| OO
  OO --> GRAF[Grafana dashboards and alerts]
  PY -->|summary + exit code| N8N
  N8N -->|webhook on failure| ALERT[Chat / on-call]
```

## Design choices

- **One collector per function, adapters per vendor.** Vendor quirks live in
  small adapter functions picked by the device's `vendor` field. A vendor that
  ships the same Redfish tree is a one-line alias that keeps its own label.
- **Silence is a failure.** A device that returns zero records is `no_records`
  (failed), not a success. Exporters must contain a sentinel metric; an empty
  `200 OK` from a standby manager does not count as healthy.
- **Every run is accountable.** Non-blocking file lock (no overlapping runs),
  per-device isolation in a bounded thread pool, a `device_poll` row per
  device, one JSON summary on stdout, and exit codes `0` ok / `1` partial /
  `2` failed. A skipped run says `skipped`, so it is never mistaken for a clean one.
- **Numeric encodings.** Health `OK=0 / Warning=1 / Critical=2 / Fatal=3`,
  link `Up=1 / Down=0`, `-1` = no signal. Dashboards and alert rules threshold
  numbers instead of parsing strings.
- **Secrets stay out of code and inventory.** The inventory references
  credentials by environment-variable name; Prometheus uses `password_file`.
- **Cardinality is a budget.** Prometheus keep-lists and `labeldrop` ship
  what dashboards use and drop the long tail.

More detail: [docs/design-decisions.md](docs/design-decisions.md).

## Quickstart

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
cp inventory/inventory.example.yaml inventory/inventory.yaml   # edit

python -m dco redfish --dry-run        # print records instead of pushing
python -m dco snmp
python -m unittest discover -s tests -t .
```

Full stack (n8n + Prometheus agent):

```bash
mkdir -p prometheus/secrets && printf '%s' 'change-me' > prometheus/secrets/remote_write_password
docker compose up -d --build
# import n8n/workflows/redfish_metrics.json in the n8n editor
```

## Repository layout

```
dco/                  Python package
  runner.py           lock, parallel polling, failure accounting, exit codes
  sink.py             OpenObserve JSON sink (batched) + stdout sink
  encoding.py         numeric health/link encodings, worst-of rollup
  collectors/
    redfish.py        BMC telemetry with per-vendor adapters
    snmp.py           SNMPv3 via net-snmp, standard MIBs
    exporters.py      node_exporter / DCGM / Ceph health with failover
    http_probe.py     synthetic uptime probe
n8n/workflows/        schedule -> run -> summarize -> alert
prometheus/agent.yml  agent-mode scrape + remote_write with keep-lists
inventory/            example inventory (fictitious)
tests/                unittest suite (no network needed)
```

## Tech stack

Python · Redfish · SNMPv3 / net-snmp · Prometheus (agent mode, remote_write) ·
node_exporter · NVIDIA DCGM exporter · n8n · OpenObserve · Grafana · Docker Compose

## License

MIT
