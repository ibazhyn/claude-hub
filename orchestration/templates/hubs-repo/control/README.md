# control/

`control/INBOX/` holds letters: a detailed, ready-to-paste spec for one hub or for all hubs. File name =
its id: `IN-YYYYMMDD-HHMM-<hub|all>-<slug>.md` (`hub.py net next-id IN --to <hub|all> --slug <words>`).
Shape: `INBOX/_TEMPLATE.md`. A receiving hub copies the letter verbatim into its own INBOX (tagged
`net: <task-id>`) and runs its normal pipeline. No secrets in letters.
