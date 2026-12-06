# 0003 — SLA definition, failures as misses, and three-valued verdicts with intervals

**Status:** Accepted

## Context

ISPs advertise "up to" speeds. A useful, defensible SLA is "at least *T*% of tests
reach *f* × advertised" (defaults: *T* = 90%, *f* = 80%, both configurable).
The real history is about 115 tests, one a day at roughly the same time, so a
bare percentage would overstate certainty.

## Decision

* **Failed tests count as misses.** A line that is down is not delivering its
  advertised speed. (The pass rate over completed tests only is easy to derive
  from the marts if wanted.)
* Each pass rate is reported with the **wider** of two 95% intervals:
  * the **Wilson score interval**, which behaves well at small *n* and near 0/1
    (unlike the Wald interval). Its coverage is checked by simulation in the tests;
  * a **day-block bootstrap**, which resamples whole days. Tests on the same
    evening are correlated, so an i.i.d. bootstrap would be too narrow. The tests
    show a block bootstrap more than 2× wider on day-correlated data.
* Medians and p5 get day-block bootstrap percentile intervals.
* Verdicts are **three-valued**: `breach` if the upper bound is below target,
  `compliant` if the lower bound is at or above it, otherwise `inconclusive`,
  together with an approximate number of tests needed to decide.

## Consequences

* The report can say "77% (95% CI 68–84%), a breach", and that holds up under
  scrutiny. A borderline line gets "we cannot tell yet" instead of a false
  verdict.
* The interval is conservative by construction (max of two methods).
* The sample-size hint assumes independence, so it is a lower bound when tests
  are clustered.
