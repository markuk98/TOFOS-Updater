# TOFOS Updater V1.39 — visible precheck, reliable planned coverage
31 December 2026. Parent V1.38.

## Operator contract
- Restore compatibility and current runtime warnings to every eligible update card even when nothing is checked. Prominent Update available indicator with readiness colour; a warning is not a selection veto.
- For each declared forward dependency, show required/current installed version. For reverse dependencies show the currently installed consumer expectation. Exact compatible selected target versions satisfy the projected requirement. The original warning stays visible and the separate green Covered by selection badge reflects the plan only. Deselect or choose a conflicting version and the warning returns. An unrelated runtime warning, unverified current identity or local-file difference remains orange; red denotes an actual failure. Never auto-select a companion while changing colour.
- Optional catalogue group preview lists exact releases; the operator can choose it or select releases individually. Post-install and restart decision logic remains the V1.38 implementation.
- Sync removes repeated full inventory comparisons, uses one read-only services-registration snapshot for card health checks, and displays the check phase separately. Cache card checks for at most 60 seconds, keyed to inventory/catalogue/selection epoch; exact install still verifies files and configuration independently.

## Verification
235 offline tests pass, including browser JavaScript selection, deselection, incompatible version and unrelated health warning; exact selection preserved and no automatic selection, optional group and stale identity tests, sync one-scan test, and prior installer regression suite. The actual Core .17 / Canary .15 / Shed .14 catalogue was checked against reviewed installed versions: no selection yields two current version issues per component; selecting all three covers all six. With Shed reporting NOT_READY, Core and Canary are green planned, Shed remains orange with the separate unresolved health warning. No changes to physical authority or post-install decision behavior. Live iPhone acceptance and HA install remain operator review.
