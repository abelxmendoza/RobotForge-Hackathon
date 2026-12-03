# RF-Q450 gate runs (2026-12-03, adopted limits)

One folder per gate flight: `run.json` (metrics, checks, verdict, provenance)
and `airframe_flown` (the exact PX4 airframe file that flight used; identical
to `../px4/22100_rf_q450_sih`).

The ULog flight logs (about 30 MB each) are not in git. They are in the
RobotForge Hackathon project files under `air-quad/ulogs/<run_id>.ulg`, and
each `run.json` records the log's sha256 under `ulog.sha256`, so a copy can be
checked before it is trusted:

```
sha256sum <run_id>.ulg    # must equal run.json -> ulog.sha256
```

Flown in a cloud container: PX4-Autopilot v1.15.4, `make px4_sitl_default`,
SIH, with `tools/px4/sih-motor-failure.patch` applied, real-time (speed 1).

These runs replaced the 2026-12-02 runs (judged against the proposed
limits, 2 of 5 failed) after Abel adopted the limits on 2026-12-03. The
earlier run records stay in git history and their ULogs stay in project files.
