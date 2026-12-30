# TOFOS Updater V1.29 — degraded restart reconciliation

Parent V1.28 `fc518749dc50478b9384012db2e183e9b8c15ec7`. Observed live mobile `RESTART_NOT_VERIFIED` after successful new Canary runtime and synthetic test. A supervisor request may have an uncertain acknowledgement even while the target code actually loaded. Do not rewrite that uncertainty into a successful restart acknowledgement.

## Contract
- Existing accepted-restart recovery stays unchanged. New explicit review is confined to a single journalled restart request with ambiguous/missing acknowledgement, completed configuration check, no rollback activity and no unconfigured/first-install owners. No restart or file change on review or keep. No inference from disk alone.
- Verify exact target folder identities and exact retained backups; require current normal running HA version and no recorder migration; current trusted release/dependency graph must still agree with the original reviewed transaction. Every configured owner must report its distinct target runtime version, fresh since the request, with the existing allowlisted healthy runtime probe. Original version must be positively ruled out by VERSION_MISMATCH. Nonready status, stale/version mismatch, unverifiable old runtime, ambiguous ownership, changed release/dependency or config-check failure leave the transaction locked. The original accepted-restart path may still keep separately identified nonready versions.
- Review displays `TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN`, preserves the original journal and records activation evidence separately on explicit confirmation. Revalidate before and after the existing configuration check; confirmation hash binds evidence and exact versions/files. No automatic retry, rollback, forced restart or physical writes. Keep remains reversible using original verified backups.
- UI clearly explains recovery refusal near the top; no apparent silent flicker. The App version heading matches config.

## Acceptance
Unit/transaction tests for exact healthy target following an ambiguous request, old version still live, stale/nonready target, unconfigured/first-install, changed backup/files and dependency graph, rollback history, invalid request boundary, failed config check, and the actual HTTP review/confirm path. All existing tests run. Live confirmation still required.

## Evidence and results
- A live operator report showed a normal restart request, a three-minute acknowledgement timeout, then DEGRADED. The Canary test subsequently passed; target runtime and exact files must still pass live recovery. This is not a claim that acknowledgement was received.
- 173 offline tests passed, including paired dependency transaction, ambiguity rejection with old/stale/not-ready or unproven original runtime, actual HTTP review, config failure, changed release and drift. No live service or physical command exercised.
