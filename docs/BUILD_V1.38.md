# TOFOS Updater V1.38 — operator decides
31 December 2026. Parent V1.37.

## User contract
- Nothing selected: no dependency or runtime warnings and no preselection planning. Unselected component cards stay neutral.
- Exactly selected releases: no automatic companions, no implicit choices. Select all checks the visible latest selectable updates; the operator can uncheck any. Older versions are explicit choices, new first/files-only releases separately selectable.
- Preview current missing, mismatched or unverified dependencies, current consumer version expectations, target incompatibility and runtime health. Current warnings are retained even if the selected updates appear to cover them. The operator can confirm or cancel unchanged. Green = good to go, orange = advisory issue, red = actual failure; colours are labelled.
- Dependency metadata and runtime health/identity checks are advisory in an explicit operator plan. Installation verifies source approval, exact files, backups and configuration independently. Operator decides restart timing; a successful Core return with verified files/backup is sufficient to complete the file transaction, preserving explicit warnings if runtime or restart acknowledgement remains unverified. No repeat restart or actuation.
- Actual unsuccessful source/file operations, invalid exact file plans, failed HA configuration check, unavailable Core, migration or corrupt backup are technical failure conditions. No invented success.
- Legacy transactions remain reviewable; no new destructive operation is introduced.

## Verification
230 offline regression checks including exact single and multiple selections, no warnings before selection, preserved current dependency warnings when covered by selected updates, unknown runtime preflight and uncertain restart as warnings, actual configuration and hash failure as red technical failures, restart choice, neutral/green/orange UI, and backup preservation. The reviewed current three-component catalogue was exercised: no selection = zero warnings, individual targets remain one each, complete batch remains exactly three with six current dependency warnings, select all latest selects those same three. Live HA deployment remains operator-controlled.
