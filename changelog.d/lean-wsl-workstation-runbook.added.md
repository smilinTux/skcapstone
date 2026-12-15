New runbook `docs/runbooks/lean-wsl-workstation.md`: onboard a Windows/WSL
workstation that holds no sovereign state. It joins only the scoped
`coordination` and `cards` folders, each with the shim plus `.stignore-shared`
(installed with `skcapstone sync stignore --home <folder>`), and reports fleet
status through a control-node SSH pull timer. It also records the traps hit on
chiwk12: the Ubuntu 26.04 `python3.12` pin, the `node-` prefix in
`SKFLEET_NODE`, `--repo-root ~/deploy/skcapstone`, WSL interop for systemd
services, CDP from WSL to Windows Chrome, and T3 Connect host slots.
