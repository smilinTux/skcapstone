# Lean WSL workstation: onboarding a Windows box to the fleet

How to bring a Windows workstation with Ubuntu in WSL2 into the fleet without
copying the sovereign tree onto it. Proven on chiwk12 (rebuilt 2026-12-01
after an SSD RMA) and modeled on chiwk13, which already ran this way.

The short version: the workstation holds **no sovereign state**. It joins two
small Syncthing folders, its fleet status moves over SSH, and its user's own
work runs in WSL under that user's account.

| | full tree (old chiwk12) | lean (this runbook) |
|---|---|---|
| Syncthing data on the box | ~51 GB × 2 instances, ~1.3M files | ~1 GB, ~80k files, one instance |
| Full rescans | hourly, both instances | daily (the watcher handles changes) |
| Fleet status | Syncthing | `skfleet-pull-<host>` timer on the control node |

## 1. Accounts

| Account | Purpose | Notes |
|---|---|---|
| `skuser01` (UID 1001) | fleet operator, inbound only | key login from the control node, NOPASSWD sudo, holds only the fleet stack |
| `<user>` (e.g. `mrarch`, UID 1002) | the person's daily account and agent | WSL default user (`/etc/wsl.conf` `[user] default=`), their Claude/Codex/T3 |
| `skpatch-ro` (UID 5201) | skpatch-hosts reporting | created by the SKStacks `provision_skpatch_hosts_nodes.yml` playbook |

A fresh WSL install gives its first user UID 1000. If the person built
everything under `skuser01`, rename it (`usermod -l <user> -d /home/<user> -m`,
`groupmod -n`, `usermod -u <uid>`), then create a clean `skuser01`.

## 2. Access

- **Tailscale SSH off** in WSL: `sudo tailscale set --ssh=false`. The control
  node is `tag:server` and the workstation is user-owned; Tailscale SSH never
  admits a tagged source to a user-owned node, so no policy edit can fix it.
  Use plain OpenSSH: `PasswordAuthentication no`, `PermitRootLogin no`,
  `AllowUsers skuser01 <user> skpatch-ro`.
- **Boot WSL at Windows login** so systemd services run without a terminal: a
  `start-ubuntu-wsl.cmd` in the user's Startup folder containing
  `%SystemRoot%\System32\wsl.exe -d Ubuntu --exec /bin/true` (as on ziowk01),
  plus `vmIdleTimeout=-1` in `%USERPROFILE%\.wslconfig`.
- **Tailscale on both sides is fine** when declared: put both peers in the node
  object (`tailscale-windows` + `tailscale-wsl2` addresses, `aliases`) so the
  endpoint audit reports `declared_multi_runtime`, not a mismatch.

## 3. Fleet stack (skuser01)

1. **Python.** `qualify_env` pins Ubuntu 24.04's `/usr/bin/python3.12` by
   sha256. On Ubuntu 26.04 install noble's packages from the control node
   (`apt-get download python3.12 python3.12-minimal libpython3.12-minimal
   libpython3.12-stdlib python3.12-venv`, copy, `sudo apt install ./*.deb`,
   `sudo apt-mark hold ...`). They install cleanly next to 3.14.
2. **skenv on the system interpreter**, not uv's standalone Python: uv's
   build has no default CA file, which breaks TLS (skcounter's edge tests fail
   on it). `scripts/install.sh` picks `python3.12` from PATH, so make sure
   `~/.local/bin/python3.12` is not a uv symlink.
3. **Shell environment.** Copy `~/.sk-agent-env` and the `.bashrc` preamble
   from an existing node so non-interactive SSH resolves `python3` to skenv.
   Write `~/.config/environment.d/skfleet-node.conf` with the node object
   name **including the prefix**: `SKFLEET_NODE=node-<host>`. Without the
   prefix, sknoded writes heartbeats into `status/<host>/` and the node shows
   Dead.
4. **Roll out from the deploy checkout:**
   `skcapstone fleet rollout --node <host> --repo-root ~/deploy/skcapstone --apply`.
   A stale `~/work/skcapstone` fails the drift gate (`changed:package:git_sha`).
5. Enable `sknoded`, `skmeter`, `skfleet-live-publisher.timer`,
   `skfleet-readiness.timer`, `skcapstone-conflict-guard.timer`. Leave seat
   timers (`skfleet-link`, `skfleet-mero`) off unless `seat-placement.json`
   places a seat there.
6. **Do not run `skcapstone coord bootstrap`** on a box whose tree is still
   syncing: it creates missing seat files and can elect the workstation.

## 4. Sync: scoped folders, not the tree

Share only `skcoord-<estate>` (`~/.skcapstone/coordination`) and
`skcards-<estate>` (`~/.skcapstone/cards`) with the person's Syncthing
instance. `skuser01` runs no Syncthing at all.

1. **Ignore rules first.** Before adding a folder, install the shim plus the
   shared ruleset at the folder root:
   `skcapstone sync stignore --home ~/.skcapstone/coordination` (and `cards`).
   Without it, `coordination/` replicates thousands of kernel-local `flock`
   files (12,509 on 2026-12-01) and conflict copies.
2. Add the folders with `fsWatcherEnabled: true` and `rescanIntervalS: 86400`.
3. Declare the folders so `skfleet node stignore` checks them:
   `syncfolder/<id>` objects with `spec.root`, `requiredIgnores`
   (`*.key`, `*.pem`, `**/private.*`, `(?d)**/*.lock`) and
   `recommendedIgnores` (`**/*.sync-conflict-*`, `(?d)**/*.tmp`).
4. If the box ever held the full tree: unshare it on **both** ends first, then
   delete the local copy. Deleting while still shared propagates the deletes.

## 5. Fleet status over SSH

On the control node, copy `skfleet-pull-<existing-host>` (script, service,
timer) to the new host, changing the name and address. It pushes
`production.json`, the node object, `_freeze.json` and `dispatch/node-<host>/`
to the workstation, and pulls `status/node-<host>/` back every minute. It uses
`StrictHostKeyChecking=yes`, so add the host key to `~/.ssh/known_hosts`
first. The workstation then needs only `~/.skcapstone/fleet/{production.json,
objects/_freeze.json, objects/node/node-<host>.json, status/node-<host>,
dispatch/node-<host>}`.

## 5a. Route order: LAN, then NetBird, then Tailscale

- **The person's T3 window** (Settings → Environments → the remote machine →
  routes): home LAN address first, NetBird (the mesh `10.251.x` address, which
  T3 may find automatically and label "LAN") second, Tailscale third. T3 uses
  the highest route that answers. Every added route needs its own pairing code
  (`t3 auth pairing create --base-url http://<route-address>:3773`).
- **Control node to the workstation** (SSH and the status pull): the WSL side is
  behind Windows NAT, so it is not reachable on the LAN. Use NetBird first,
  Tailscale second, through one SSH host entry and a pinned `HostKeyAlias`:

  ```
  Host <host>-wsl
      HostName <host>-wsl
      HostKeyAlias <host>-wsl
      ProxyCommand sh -c 'for ip in <netbird-ip> <tailscale-ip>; do nc -z -w 3 $ip %p 2>/dev/null && exec nc $ip %p; done; exit 1'
  ```

  Point `skfleet-pull-<host>` at the alias, not an IP. Do not put `-w` on the
  final `nc`: OpenBSD netcat also applies it to idle time and drops quiet sessions.

## 6. The person's tools (in WSL, as their user)

- **T3 Code** as a WSL service: `t3 service install`, plus the skt3ctl
  `keep-retrying.conf` drop-in. Do not also run the Windows desktop app: it
  starts its own server and thread store, and its agents run in Windows
  without the WSL toolchain. On Windows, use a Chrome `--app=http://localhost:3773`
  shortcut, or the desktop app with **Local environment** off as a remote client.
- **Windows interop for agents:** systemd-started services get no
  `WSL_INTEROP`. Add a `t3code.service` drop-in with
  `Environment=WSL_INTEROP=/run/WSL/1_interop`; then `cmd.exe`/`powershell.exe`
  work from agents (an occasional vsock timeout is a known WSL flake).
- **CDP to Windows Chrome:** in WSL's default NAT mode, WSL cannot reach
  Windows `localhost`, and mirrored mode conflicts with Tailscale inside WSL.
  Instead, once as admin: `netsh interface portproxy add v4tov4
  listenport=9222 listenaddress=0.0.0.0 connectport=9222 connectaddress=127.0.0.1`,
  a firewall rule allowing 9222 only on `vEthernet (WSL*)`, and a separate
  Chrome profile started with `--remote-debugging-port=9222 --user-data-dir=...`
  (Chrome refuses CDP on the default profile). Agents connect to
  `http://<default-gateway>:9222`.
- **T3 Connect** (free accounts: 3 linked hosts). A machine is deregistered
  only from itself (`t3 connect unlink`, which revokes the relay record) or
  its own app; deleting an entry in the phone app does not free a slot.
  Unlink a host before reinstalling or retiring it.
- **skcounter edge** as the person: `install-user.sh`, `install-runtime.sh edge`,
  `provision-edge-identity.sh ... <host> <user>`, then add the new fingerprint
  to the collector's `trusted_issuers` and disable the old one. Run the user
  systemd steps with `XDG_RUNTIME_DIR=/run/user/<uid>` when using `sudo -u`.

## 7. Retiring the old install

- Disable every key the old install held, in `authorized_keys` on each host
  (search the comments for the hostname), and issue new ones.
- Remove the old Syncthing device IDs on every peer.
- Disable the old skcounter issuer on the collector.
- Delete the old Tailscale nodes before renaming the new ones to the old names.
- Update the skpatch-hosts target address and delete the old dashboard system
  by hand (registration never edits or deletes).
