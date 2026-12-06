# 0006 — Hard separation of real and synthetic data; privacy at the collector boundary

**Status:** Accepted

## Context

The real history is small (~115 tests), so scale and rich behaviour (diurnal
congestion, outages, a degradation) have to be demonstrated on generated data.
Presenting synthetic results as real would be dishonest. Separately, speed-test
tools emit personal data: public IP, ISP name, approximate coordinates, and the
ID and location of a nearby test server.

## Decision

* Datasets are a closed enum, `real | synthetic`, each with its own lake,
  warehouse, analysis, alert state and report file. There is no code path that
  writes synthetic rows to the real lake, and synthetic rows carry
  `source = 'synthetic'`.
* The synthetic report and every synthetic chart are labelled **SYNTHETIC** in
  the banner, title and file name. The synthetic lake is rebuilt from its seed on
  each generation instead of accreting rows.
* The canonical schema has **no column** for IP, ISP, coordinates or server
  identity. Collectors map native payloads into that schema and drop everything
  else. Error messages pass through a sanitiser that strips IPs and URLs.
* The committed config names a generic ISP ("Example ISP"); a test enforces
  this. Private overrides go in a gitignored `config/settings.local.yaml`.
* `data/`, `*.db`, `*.duckdb` and `*.parquet` are gitignored, and a pre-commit
  hook refuses them.

## Consequences

* The README and report can show real findings and at-scale behaviour side by
  side without ambiguity.
* Losing the server ID means results cannot be split by test server. That is
  accepted for privacy; an opaque salted hash could be added later if needed.
