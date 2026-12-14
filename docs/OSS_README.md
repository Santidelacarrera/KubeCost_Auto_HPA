# The Python CLI `kubecost-auto-hpa`

The repository root holds a small Python package, `kubecost_auto_hpa` (`src/kubecost_auto_hpa`, tests in `tests/`), with the
command `kubecost-auto-hpa`. It is **not** the operator, the engine or the `rightsize` CLI, and it does not talk to a cluster:

| Command | What it does today |
|---|---|
| `validate-config` | Reads the environment variables below, prints the main values, exits 1 with the reason if any is invalid |
| `run` | **Skeleton.** Loads and validates the same configuration and prints the mode and guardrails it would use. It makes no Kubernetes, Prometheus or cost API call, evaluates nothing and changes nothing |
| `pilot-report` | Renders a pilot ROI report (Markdown or JSON) from a JSON file of measured metrics (`--metrics-file`). Without that file it renders a report clearly labelled SAMPLE DATA, with illustrative figures |
| `--version` | Prints the package version |

To install the product on a cluster (operator, engine, chart) and to get rightsizing recommendations from your own Prometheus
history, see [INSTALL.md](INSTALL.md) and the quickstart in the [README](../README.md).

## Install

Python 3.10 or later. From a checkout:

```bash
git clone https://github.com/Santidelacarrera/KubeCost_Auto_HPA.git
cd KubeCost_Auto_HPA
python -m pip install -e ".[dev]"     # or: python -m pip install .
kubecost-auto-hpa --version
```

The package is not published on PyPI. A container image can be built with
`docker build -t kubecost-auto-hpa-cli:dev -f docker/Dockerfile .`
(then `docker run --rm kubecost-auto-hpa-cli:dev validate-config`); no image of the CLI is published.

## Use

```bash
kubecost-auto-hpa validate-config

# dry-run is the default (DRY_RUN=true); --dry-run forces it on whatever DRY_RUN says
kubecost-auto-hpa run                          # JSON (default)
kubecost-auto-hpa run --output-format table    # or yaml

# There is no --dry-run=false. To see the configuration with dry-run off:
DRY_RUN=false kubecost-auto-hpa run --output-format table

kubecost-auto-hpa pilot-report --metrics-file pilot-metrics.json --format markdown --output report.md
kubecost-auto-hpa pilot-report --anonymize      # SAMPLE report, names and URLs redacted
```

`kubecost-auto-hpa <command> --help` lists every option. A bad value exits 1 with `Configuration error: Invalid
configuration: ...` on stderr; an unknown command or option exits 2.

## Configuration (environment variables)

| Variable | Type | Default | Notes |
|---|---|---|---|
| `DRY_RUN` | bool | `true` | Reported as the mode by `run` |
| `MIN_REPLICAS` | int | `1` | Must be >= 0 |
| `MAX_REPLICAS` | int | `100` | Must be >= `MIN_REPLICAS` |
| `MAX_SCALE_STEP` | int | `4` | Must be >= 1 |
| `COOLDOWN_SECONDS` | int | `300` | Must be >= 0 |
| `WINDOW_MINUTES` | int | `60` | Must be >= 1 |
| `KP`, `KI`, `KD` | float | `0.5`, `0.01`, `0.1` | Ranges [0, 10], [0, 1], [0, 5] |
| `DEADBAND_PERCENT` | float | `5.0` | Range [0, 50] |
| `EWMA_ALPHA` | float | `0.3` | Range [0, 1] |
| `HTTP_TIMEOUT` | float | `10.0` | Range [0.1, 300] |
| `CB_FAILURES` | int | `5` | Must be >= 1 |
| `LICENSE_MODE` | string | `community` | `community`, `pilot` or `enterprise` |
| `OBSERVE_ONLY`, `ENABLE_SPOT_DRAIN` | bool | `true`, `false` | Validated only; no command acts on them |
| `NAMESPACES`, `DEPLOYMENTS` | string | empty | Comma-separated; read but not used by any command |

Booleans accept `true`/`false`, `1`/`0`, `yes`/`no` and `on`/`off` (any case). Any other value is an error, so a typo such as
`DRY_RUN=ture` cannot turn dry-run off.

## Pilot metrics file

`--metrics-file` takes a JSON object with the fields of `PilotMetrics` (`src/kubecost_auto_hpa/roi_reporter.py`):
`start_date`, `end_date`, `total_evaluations`, `scale_up_count`, `scale_down_count`, `scale_up_savings_hourly`,
`scale_down_savings_hourly`, `estimated_monthly_savings_usd`, and optionally `dry_run_only` (default `true`),
`namespaces_observed`, `workloads_evaluated`. An unknown or missing field is an error.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest tests -q          # or: make test-cli
python -m ruff check src tests
```

CI runs these in the `cli` job of `.github/workflows/ci.yml`, and builds and runs the image in
`.github/workflows/docker-publish.yml` (build only, nothing is pushed).

## License

Apache-2.0: [LICENSE](../LICENSE). Security reports: [SECURITY.md](../SECURITY.md). Contributing:
[CONTRIBUTING.md](../CONTRIBUTING.md).
