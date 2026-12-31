# TOFOS Updater V1.36 — functional warnings, not locks
31 Dec 2026. Parent V1.35.

## Contract
- Separate installation identity from operational readiness. An exact, registered loaded version reporting a functional warning can be patched in the standard selected batch. Review shows the amber warning. Re-evaluation at apply records the current warning independently of the exact file/version/selection fingerprint; changing health does not change the selected file plan.
- Match dependencies against selected target versions before checking unchanged installed consumers. Keep true unresolved dependency constraints and dependency/file configuration integrity gates. No source trust, configuration check, backup or rollback relaxation.
- After restart, a running Core and exact fresh target runtime identity, even with NOT_READY health, complete with warnings, not a lock. A lost restart response is nonblocking only when all distinct fresh target versions are verified and original versions ruled out; no claimed successful acknowledgement. Automatic recheck follows the same rule. Actual unknown/mismatched runtime, unverified file identity, failed configuration and legacy service-only safety checks remain subject to review.
- No trial start/stop, actuator operation or Core restart triggered merely by refreshing or previewing. No change to physical control authority.

## Verification
212 offline regression tests pass, including real Supervisor HTTP mock of a Shed status that is NOT_READY while its exact version and diagnostics registration are present, both automatic/manual restart, matched companion update from two nonready versions, and lost acknowledgement with distinct fresh targets. Wrong versions, missing registration, stale runtime, failed config, backup drift and incomplete dependency plans still rejected. The current reviewed three-component catalogue selection also resolves in the required order against the reviewed installed consumer versions. Actual live Home Assistant App Store/functional acceptance remains to be verified by operator.
