# Changelog

## Unreleased

- **The next tool apply would have dropped hermes-gateway's managed drop-in.**
  Hermes regenerates its own unit at boot from its resolved path, so the base
  unit names `sk-tools/hermes-agent/<sha12>` instead of the checkout. The
  rewrite found no checkout path, would remove the drop-in, and the unit would
  keep starting the old export after `current` moved. A tool's own versioned
  exports (`<root>/<tool>/<sha12>`) now map to `current` like its checkouts.

- **A deploy smoke could pass on the previous start of a unit.** `try-restart`
  timed out while hermes-gateway was still stopping, deploy went on, and the
  smoke matched log lines of the old start, so a gateway with 0 MCP servers
  passed (noroc2027, 2026-11-15). A restart now counts only when the unit is
  active under a new `InvocationID` (300 s budget, a restart timeout is no
  longer fatal by itself), and unit smokes get `SK_DEPLOY_INVOCATION_ID` and
  `SK_DEPLOY_SINCE` to judge only that start.

- **A tool export left a unit's stop running the checkout.** The managed
  drop-in re-stated only `ExecStart*` and `WorkingDirectory`, so
  hermes-gateway's `ExecStop`/`ExecStopPost` still ran the checkout's
  launcher, which finished a source update there and timed the stop out. It
  now re-states `ExecStop`, `ExecStopPost`, `ExecReload` and `ExecCondition`
  too, and drift checks see them.

- **A tool that provisions itself could not ship as a `tools:` export.**
  Hermes runs a launcher and a dependency environment that its own installer
  generates from the tree, keyed to the tree's path; neither is in `git
  archive`, so the export was refused. Tools gain `setup` (argv),
  `setup_env` and `setup_timeout`: setup runs inside the export at its final
  `<name>/<sha12>` path before it is marked complete or published. A failed
  setup removes the export and publishes nothing.

- **A fleet pin outside `.[fleet-qualify]` could never roll out.** The rollout
  install step used the pins file only as `-c` constraints, so a bump of a
  package the extra does not pull in (skwhisper 0.6.4 to 0.6.5) was never
  installed and `verify_dependency_parity` halted the canary every time. The
  deploy and rollback install steps now also pass it as `-r`, so every pinned
  package lands at its exact pin.

- **skfleet could not install anything that is not a Python package or a
  systemd unit.** Install profiles gain `spec.binaries {required, allowed,
  mustNot}`, backed by a catalog pinned in code (`fleet/binaries.py`: exact
  version and sha256 per arch). `skfleet node doctor` reports
  missing_required/forbidden/unexpected binaries; a required binary counts as
  present only at its pinned version, so bumping the pin is the upgrade.
  `skfleet install --apply` lays it down through the new `binaries` backend
  (tier 0, hash-verified, atomic). First entry: worktrunk `wt` 0.81.0,
  required on control, builder-standby and worker-gpu, with an sk-managed
  config (worktrees under `~/skworld-worktrees`, `wt merge` refused so merges
  stay PR + CI). `scripts/fleet/wt-gc.sh` is a squash-aware worktree GC,
  dry run by default.

- **`cmdb reconcile --apply` refused every run from 2026-10-22 to 2026-11-06.**
  Discovery emitted an `activates` edge for `.socket` units, which skcoord's
  validator rejects, failing the whole run. It now emits `depends_on` in the same
  direction; `unit_role` keeps the socket precision. Local artifacts also carry a
  `drift` summary (`count`, `by_kind`, `by_severity`) for SKBrain's
  `CmdbDriftBounded`.

- **`skcapstone doctor` could not see a laptop sitting on 23,525 undetected
  memory orphans for six months.** Card: skmemory sqlite-only-orphans,
  2026-10-16. skmemory's `health()` has carried a drift signal
  (`sqlite_only`/`flat_only`/`pg_only` counts) since v0.9.8, and the
  `skmemory-sync@<agent>.timer` that keeps that signal moving has shipped
  in-repo, with an installer, since the same release; neither was wired
  into anything this repo's own `doctor` gates on, and nothing in
  `scripts/install.sh` ever called that installer. Two new fleet-wide
  checks in `doctor.py`: `memory:drift:<agent>` (runs `skmemory health` per
  agent with a memory home on this node, fails on any drift or
  degraded/red status) and `memory:sync_timer:<agent>` (fails when that
  agent has no enabled `skmemory-sync@<agent>.timer`). Both degrade
  gracefully (reported `unknown`, not failed) when the `skmemory` CLI or
  `systemctl --user` is unavailable. See
  `skmemory` repo's `docs/postmortems/2026-10-16-sqlite-only-orphans.md`.

- **`scripts/install.sh` now installs AND enables the
  `skmemory-sync@<agent>.timer`** for whichever agent it is setting up, the
  install step the `memory:sync_timer` doctor check above expects to have
  already run. Copies the template units from the skmemory sibling repo's
  `systemd/` dir and runs
  `systemctl --user enable --now skmemory-sync@<agent>.timer` alongside the
  existing core-service enable step. Card: skmemory sqlite-only-orphans,
  2026-10-16.

- **A worker brief could lose its mandatory filesystem-search policy with no
  test noticing.** `tests/test_skfleet_worker_search_policy.py` asserted only
  the OUTPUT of `_worker_search_instructions()` (the fail-closed policy added
  after reviewer `c2d84daf` ran `find /home` then `find /`, 27+ minutes each),
  never that anything actually called it. Deleting the one splice site at
  `_worker_search_instructions() +` inside the `_RAILS` assembly (line ~7340)
  left every existing assertion passing while every worker brief silently
  stopped carrying the policy. Added
  `test_worker_search_instructions_are_actually_spliced_into_a_brief`, which
  AST-walks the script for a call to `_worker_search_instructions` and fails
  if none exists; verified it fails when the splice line is removed and
  passes once restored.

- **A channel with right of first refusal had become the owner of an entire card
  class.** PR #635 (2026-09-11) removed every `builder_dispatch.eligible()` card
  from every regular host's lanes *unconditionally*, so a path built to feed one
  idle standby box its first four cards withheld the whole class from the rest of
  the fleet, including cards it had already permanently failed and cards it could
  never write a request for at all. Measured on the chi estate 2026-09-19, one
  chiap08 rotation tick: 14-16 of a 19-20 card pool parked on `node-ziowk01`'s
  four slots (`builders-at-capacity: node-ziowk01=4/4` logged 13 times in that
  single tick), `026a08d9` withheld while terminal-`failed` at the attempt
  ceiling, `23554ec7` withheld while its binding makes `offer()` raise before it
  writes anything, and then `SELECTION_EMPTY|chiap08|reason=builder-path-withheld
  pool=19 owned=0` while `owner_free` advertised 54 free local seats across five
  hosts. `node-ziowk01`'s lifetime record at that point was 2 completed out of 41
  dispatched. The local lanes were never incapable of this work:
  `_source_workspace_spec` and `_materialize_worker_workspace` produce the same
  pinned exact checkout (and verify ancestry, which the remote materializer does
  not), and source-only card `9968f114` was running in chiap01's codex lane
  throughout. A card is now withheld from the local lanes only while the builder
  path *actively holds* it, which `builder_dispatch.held_card_ids()` reads from
  the dispatch tree as exactly two situations: a non-terminal status for the
  current request generation, or an offer still inside its lease with no answer
  yet. Terminal, unplaceable, or at-capacity means the card goes to a local lane;
  capacity is data, not a veto. This opens no double-claim window, because it adds
  no claim path: the CardStore fence remains the sole authority, a card the
  builder has claimed is no longer READY and so is never in the pool, and the only
  window a release could widen (offer to remote claim) is precisely what
  `held_card_ids()` reports as held. Holding is keyed on the dispatch tree rather
  than on `_ready_builders()`, so a node demoted or cordoned mid-flight still
  holds the card its worker is running. Every failure is towards withholding: an
  unreadable record holds its card, and an unreadable tree raises so the rotation
  falls back to the full PR #635 withhold for that tick. The split is logged as
  `BUILDER_WITHHOLD|<host>|withheld=N|returned=M`, one
  `BUILDER_RELEASED_TO_LANE` line per released card, and `builder_returned=` on
  the `SELECTION_EMPTY` diagnostic.

- **Rollout deploys and grades every per-host artifact, and the checkout
  surface is finally visible.** A chi host carries three version surfaces that
  can each go stale alone: the git checkout, the installed package, and the
  artifacts explicitly copied to `~/.local/bin`. Nothing compared them, which
  is how the 2026-09-19 dispatch outage ran for an hour with every check
  green. `staged_rollout`'s copy steps and `rollout_drift.detect_drift` now
  both derive from one declared `deployment_manifest.PER_HOST_ARTIFACTS`
  tuple, so `skfleet-worker-wrapper.py` (which the dispatcher loads from its
  own directory, never from the installed package) is deployed and graded
  instead of being correct by accident. `fleet node drift --expect-git-sha`
  adds the `checkout:git_sha` finding, which is the only check that can catch
  a uniformly stale node: every other expected value is read FROM the
  checkout being graded. The rollout gate passes the manifest's sha to each
  remote, so cross-host agreement falls out of the existing gate rather than
  a second fleet-wide report. The installed-package finding is renamed
  `git_sha` -> `package:git_sha` so a report names which surface is stale.
  `skwork-sweep.py`, which was declared in no package at all yet runs from
  a live unit on all five hosts, is now a declared per-host artifact.

- **The readiness gate grades the rotate script that actually runs.**
  `skfleet-readiness.service` graded `~/.skenv/bin/skfleet-rotate.py`, but the
  live drop-in on chiap01/02/03/04/08 runs `~/.local/bin/skfleet-rotate.py`.
  The tracked `seat-runtime-python.conf` template had drifted from the
  hand-patched copy deployed on every host. Both are corrected, and the
  packaged unit tree under `src/skcapstone/data/systemd/` is re-synced with
  the canonical one so a cold PyPI install does not reintroduce the wrong
  path.

- **`docs/fleet/2026-09-19-learnings.md`**: the 2026-09-18/19 session written as
  three recurring failure shapes rather than thirty incidents, contracts 20-37
  continuing the numbering of the 2026-09-18 document (which is cited by number
  from `tests/test_worker_progress_report.py`, `scripts/fleet/skfleet-rotate.py`
  and `src/skcapstone/coord_slice_preflight.py`, so renumbering was not an
  option). Shape 1, the mechanism that runs and processes nothing: a producer
  that structurally cannot emit what its consumer requires, a named check with
  no dispatch arm, a gate whose qualification has zero producers across 7,214
  folded cards, and three silent-discard paths where a reader and its own health
  check disagree about what "valid" means. Shape 2, the signal that lies: a
  worker heartbeat that is a shell `while` loop with `disposition":"RUNNING"` as
  a string literal (card `139ec63d` beat RUNNING for 6h19m43s against 0
  workspace files ever and a 0-byte log), a version check comparing PEP 440
  strings for equality, a claim counter charging worker deaths to the card, a
  twelve-line log that is an alphabetical prefix rather than a sample, and
  `coord gates` reporting a claimed card eligible because
  `governed_review_gate_reasons` returns `()` above its own arguments. Shape 3,
  the change that silently reverts: a systemd drop-in disabled by rename on
  three hosts, a `default('6.2.2')` over a vault key nothing defines while
  production hand-patches 11.1.2 into the render, an `app.ini.j2` rendering 30
  keys against a live 52 (including two generated secrets), and five hosts
  running three different wrapper builds for eight days. Four session claims are
  corrected in place rather than repeated: the canonical "0 across 14 days and
  1,660 rotations" is a `head -6` artifact of a journal retaining 9.8 days and
  the lane last opened reviews on 2026-09-05; card `0339dc47` carries 22 link
  rows at 22 timestamps, not six; the glm lane's 20-second death storm dates to
  2026-09-03/04 and 09-09, before the rename, and its 503 cause is asserted
  only by the prose in the drop-in that fixed it; and the sklegal hash gate's
  "three weeks red" was the badge, not the check. Documentation only; no code,
  no card, and no fleet configuration is touched.
- **A wedged worker held a card for 6h18m and every liveness signal said it was
  healthy.**
  Measured on chi 2026-09-19, card `139ec63d`: zero workspace files written in
  four hours, `pi` alive at 0.0% CPU in state `Sl`, a 0-byte worker stdout log,
  and a wrapper beat reporting `disposition=RUNNING` at an age of 39 seconds
  continuously for the entire 6h18m. All three existing release paths behaved
  exactly as designed and none could see it: `reap_dead_claims` acts only when
  every host reports the worker ABSENT and the unit was active, `_expire_idle_claims`
  reads card events which a long task legitimately does not emit, and the liveness
  reaper trusts beat freshness.

  `classify_progress` has measured the one signal that separates working from
  wedged (the newest write under the worker's own workspace) since 2026-09-18 and
  was deliberately report-only pending a measurement day. That window is now
  closed. 158 `WORKER_PROGRESS` records across 12 owners and 5 hosts show the two
  populations are **bimodal**: `progress-fresh` tops out at 225s and the lowest
  `progress-stale` observation ever seen is 53,545s, with nothing at all in
  between. `DEFAULT_WEDGE_TIMEOUT_S` is 14400s, chosen from that gap: 23x above
  the worst gap measured on a worker known to be working (628s) and 3.7x below the
  lowest stale observation. Replaying all 158 records, exactly two of twelve owners
  actuate and both were independently proven to be producing nothing; **zero
  genuinely-working workers would have been killed**.

  `_reap_wedged_workers` is a third release path, the inverse of the absence path
  because it acts only on workers that are PRESENT. It stops the unit, records
  `WORKER_WEDGED` on the card with the progress age, last write time and elapsed
  hold, releases under a CAS on the exact claim revision, and confirms against a
  fold re-read. `SKFLEET_WEDGE_MODE` gates it off by default, then `report`, then
  `enforce`, exactly like the claim TTL rollout; `DRY` still gates the mutation.

  A stale workspace and an absent workspace are NOT treated as the same evidence.
  A stale mtime is a fact wherever the path came from. An absent workspace is a
  fact only when the path came from the exact generation's admission receipt,
  because otherwise the reporter inferred it from the owner name and a miss is a
  measurement failure. This matters: the measurement caught a real worker
  (`pi-glm-chiap03-ea911b09`) that reported `progress-missing` three times and then
  `progress-fresh` nine times under the same claim revision, having taken about
  fifteen minutes to populate its workspace. An empty workspace is a normal startup
  state, so the absent case is deadlined rather than acted on when first seen.

  What it will not catch is stated explicitly in
  `docs/fleet/wedged-worker-actuation.md`, most importantly a **crashlooping**
  worker: each relaunch touches the workspace, so it reads fresh forever.
  `progress-fresh` is not proof of progress.
- **The field named "child activity" was the supervisor's own timer.**
  `worker_liveness_runtime.collect_observations` set
  `child_activity_at=heartbeat_at`, so the CHILD's activity was defined as the
  wrapper beat's stamp, and no independent measurement of the child existed
  anywhere in the observation. It also made one signal look like two:
  `_latest_activity` takes `max(heartbeat_at, child_activity_at)`, which reads
  as corroboration and was a single source counted twice. Card `139ec63d` is
  the cost: 6h19m43s held, 77 consecutive `worker_liveness=active` rows, and
  zero files ever written to its workspace. The value is now `None`, which is
  the fail-closed answer until a real measurement of the child exists.
  `_latest_activity` still reads exactly the beat it always did, so nothing
  downstream changes; what changes is that the field stops claiming to be
  something it is not. Contract 24 of `docs/fleet/2026-09-19-learnings.md`: a
  status field computed by the supervisor describes the supervisor.
- **A wrapper beat is now `SHELL_ALIVE`, never `LIVE`.**
  The deeper defect behind the hold above is a liveness signal that reports
  RUNNING for a process doing nothing. The wrapper beat is a
  `while :; do ...; sleep N; done` loop that is a SIBLING of `pi` rather than a
  signal from it, and `"disposition":"RUNNING"` is a hardcoded literal, so it stays
  fresh on a wedged worker by construction.

  The beat was not made "honest" because it cannot be. Coupling it to `pi`'s
  liveness would NOT have caught this incident, since `pi` was alive at 0.0% CPU
  throughout, and having a 60-second shell loop scan the workspace is the expensive
  thing `_workspace_progress_at` is bounded and early-exiting to avoid. A timer's
  ceiling is that the shell has not exited. So the consumer stops lying instead:
  `fleet_beat.classify()` returned `state=LIVE` for a fresh wrapper beat, which is
  the incident in code form, and now returns `SHELL_ALIVE` with a note saying what
  it proves. `LIVE` is reserved for agent beats, which carry a `progress_token`.
  The beat record also gains a `proves` field so anything reading the files
  directly is not misled either. Progress is read from what a worker WRITES.

- **The Pi gateway sync filled the picker with models that cannot answer.**
  `/v1/models` is a catalog, not a liveness list. Probed against a live gateway
  on 2026-09-18: of the 108 ids advertised, 19 answered a one-token completion —
  the rest were unknown upstream (404), uncredentialed (401), or had no live
  backend (502/503). Neither of the cheap filters works: the gateway's own
  `stale` flag missed badly (10 of the 19 working models carry it, 25 non-stale
  ones fail) and `/health` backend status does not predict it either (the
  `nvidia` backend reported `up` while 28 of its 37 models 404'd). `skpisync
  --probe` now tries each advertised model once, concurrently, keeps only those
  that answer, and caches the verdicts in `~/.pi/agent/.skgateway-live.json`;
  later launch-path syncs intersect the catalog with that allowlist while it is
  fresh (`SK_PI_SYNC_PROBE_TTL`, default 24h, keyed to the gateway URL). The
  launch path never probes — it costs one request per model — and a run where
  nothing answers leaves the catalog alone rather than emptying the picker. The
  sync line now reports `models=<kept>|advertised=<total>|filter=<how>`.
- **The claim ceiling now counts only claims a live worker actually worked; the
  churn breaker deliberately still counts them all.**
  107 cards on the chi fleet were frozen by `max_claims=5`, and almost none had
  failed: the measured cause was seat churn. Card `0aec5a64` shows seat
  `pi-glm-chiap01-0aec5a64` claiming and releasing its own card 120 times, median
  hold 21.4 seconds, with nothing written between any claim and its release. The
  seat's own wrapper released each time, and the deterministic ownership hash handed
  the same card back on the next five-minute tick. Because `_claim_ceiling_hit` is
  monotonic and never self-clears, a transient fleet-side defect became a permanent
  card freeze.

  A claim whose hold closed with no work recorded under it is no longer charged at
  `_countable_claims`, and work is read from the union of both event stores, since a
  worker's PASS lands only in the overlay. Fails closed: an open claim is always
  charged, unparseable timestamps are charged, any write under the hold charges it,
  and each claim is forgiven at most once.

  `churn_breaker.count_claim_attempts` is deliberately NOT changed. An earlier
  revision of this work moved both gates together, on the reasoning that otherwise
  the breaker would refuse what the ceiling had just re-permitted. That reasoning
  treated the two refusals as equivalent, and they are not. The ceiling is monotonic
  and clears only by an operator-written `claim_amnesty` link; the breaker is
  default-off and a refusal clears the moment anyone records one blocker sentence.
  More importantly, an unworked hold is not a degenerate stand-in for the breaker's
  signal, it IS the signal: cards reach the breaker precisely because no agent CAN
  work them, so nothing is ever written under the hold. Measured on `83e498b6`, the
  breaker's own motivating card: 57 attempts under the breaker's rule, 11 under the
  ceiling's, and a pure claim/release loop scores 0 and could never trip the breaker
  at all. Moving the breaker disabled it for exactly the cards it exists to catch,
  and broke 8 of the 25 tests in `tests/test_churn_breaker.py`, including
  `test_claim_release_cycles_by_one_owner_do_count`.

  Measured over 7,212 live cards: frozen cards 16 to 9, and claims charged across
  the 181 cards with five or more claims in 14 days 2201 to 1044, while genuinely
  worked cards barely move (`82a101a1` 124 to 123). This does not stop the churn
  loop itself; it stops the loop from permanently freezing cards. Needs deployment:
  `~/.local/bin/skfleet-rotate.py` is a per-host artifact a git pull does not update.

- **HTTP 503 was not recognised as a gateway failure, so a nine-hour outage was
  charged to the cards as failed work.** The launcher's `_GATEWAY_ERROR_RE`
  spelled out 400/404/408/429/502/504 and the worker wrapper kept a separate
  substring table; neither included 503, which is the most common status the
  gateway emits. Measured 2026-09-18 over all 2,980 worker-exit records on the
  chi fleet: 2,202 carried a gateway status+JSON body and only 133 (6.0%) were
  classified, leaving 2,901 records stamped `transport_failure: null`. 1,793 of
  them were a 503. Seat `pi-glm-chiap01-0aec5a64` produced 120 of those against
  bucket `sk-glm-s` between 06:17 and 15:22 UTC on 2026-09-09, each hold about
  21 seconds with nothing written under it, re-dispatched every five minutes.

  Both call sites now classify through one table in
  `skcapstone.fleet.gateway_failure`, so a status the gateway starts emitting
  cannot be recognised by one and missed by the other. Every 503 is treated as
  pre-agent: no eligible bucket member, a full or timed-out capacity queue, a
  quarantined model claim, or a declaring backend that is down. Named 502
  upstream codes (`empty_upstream_response`, `invalid_upstream_completion`,
  `upstream_unreachable`) join them, and a worker-CLI advisory ahead of the body
  no longer hides it (86 records). Recognition of gateway bodies goes 133 to
  2,137 of 2,202 (6.0% to 97.0%) with no record that used to classify losing its
  class.

  The deliberate fences hold: a generic 400 can be the agent's own bad request
  and still charges the card (61 records), an unnamed 502 code still charges,
  and a gateway error arriving after agent output is still substantive.

- **The quarantine pattern never matched anything.** The wrapper looked for
  `backend-claims-quarantined`; skgateway emits
  `"type":"model_claim_quarantined"` with the prose "all backend claims for
  model X are quarantined" (`src/proxy/router.mjs`, `claimQuarantinedResponse`).
  474 chi exit records carried a quarantine 503 and none were classified. Both
  spellings match now.

- **Pi's `skgateway` model list drifted from the gateway the moment either
  changed.** `~/.pi/agent/models.json` was hand-maintained, so on the dev node
  Pi's picker offered 7 entries while the gateway advertised 108, and none of
  the logical `sk-*` buckets or roles were selectable at all. The `pi` shell
  wrapper in `sk-agent-picker.sh` now runs `skpisync` before launch, which
  refreshes that one provider block from `GET $SK_GATEWAY_URL/v1/models` via
  the new `sk-pi-gateway-sync.py`. The gateway is the source of truth for
  everything it reports; where it is silent — the `sk-*` routes carry no model
  card — the catalog's existing values are kept, so hand-tuned metadata such as
  `sk-default`'s 32K `maxTokens` survives the refresh instead of collapsing to
  a default. Writes are atomic and mode-preserving, the previous catalog is
  snapshotted into `~/.pi/agent/backups/` (last 10 kept), and the same
  symlink/owner/permission contract `skfleet-pi-model-catalog.py` enforces
  applies here. Every other provider is untouched. An unreachable gateway warns
  and launches Pi anyway rather than blocking it; `SK_PI_SYNC=0` skips the
  refresh entirely.

- **`source-only` meant two unrelated things at once, and a card could not say
  which.** To the dispatcher it was a routing flag: `_source_workspace_spec`
  returned `None` unless a card carried it, so the label was the only thing that
  made a repository/base_ref/base_revision binding get demanded, verified and
  materialized, and a binding on any other card was inert and never checked. To
  a worker it was a safety constraint, written verbatim into acceptance
  criteria: "Source-only. No live database write, provider, Inbox, mailing,
  deployment, push, or external action." Triage therefore could not fix a card's
  routing without stripping its safety constraint. Five read-only chiap08
  host-ops cards (`ed3ad3c7`, `9912e905`, `e26fc5ac`, `760240ca`, `7a4d9c11`)
  hit exactly that and had to be bound to a repository they do not use. Measured
  by folding all 7,212 chi cards in a fresh process: 2,612 carry the label, 631
  of those are live, and 265 of the live ones rely on BOTH senses at once.
  Separately, 79 live cards carry a complete binding and no label, so the
  dispatcher never looked at it; all 79 validate cleanly through the existing
  validator. Routing now fires on the legacy label OR a complete binding on its
  own, so those 79 get their binding checked and their pinned workspace. The
  511 live cards with a PARTIAL binding and no label stay inert rather than
  raising, because jamming them would trade a checking win for a fleet-wide
  liveness regression. The labelled path is untouched, including its hard
  failure on an absent or partial binding, so all 2,612 existing cards behave
  byte-for-byte as before and no relabelling pass is needed to land this. Safety
  gets its own routing-inert label, `no-external-action`, and the first home the
  constraint has ever had in code: a worker brief rail, which `source-only` also
  triggers as the deprecated spelling. Nothing in the routing path reads a label
  to decide whether to check a binding any more, so a card cannot lose its
  workspace by losing a label nor its safety constraint by a routing fix. See
  `docs/fleet/source-only-split.md` for the census, the relabelling pass, and
  the unresolved push/no-push tension the rail deliberately leaves open.
  A third usage, `fleet.builder_dispatch.eligible()`, still requires the
  literal label on purpose: it is an admission gate, and widening one admits
  more work than anyone marked eligible. A relabelling pass must therefore
  check `logical_route` before removing the label from any card.
  NOTE: `~/.local/bin/skfleet-rotate.py` is a separately deployed per-host
  artifact; this is inert on the fleet until it is redeployed to each chi host.

- **A worker can now record a provisional PASS that the review opener will
  actually admit.** `OPENED_REVIEW` was 0 across 14 days and 1,660 rotations on
  the chi fleet while 214 cards logged `OPEN_REVIEW_EVIDENCE_BLOCKED` every
  cycle, accruing 4 to 13 new cards a day. Measured on chiap01 across the
  rotation actions logs: of 354 cards ever reported blocked that way, 305
  carried their `PASS_FOR_REVIEW` ONLY as a kanban overlay `link` row and 346
  carried no hash-bound candidate evidence anywhere, in either store. That
  overlay row is byte-for-byte what `skcapstone coord link <card> verdict
  PASS_FOR_REVIEW` writes, and it was not worker sloppiness: `coord link` builds
  a `CardEvent`, whose fixed pydantic field set holds no `candidate_path` and no
  `candidate_sha256`, so a verdict written through it structurally cannot carry
  the binding a governed review requires. It was also the ONLY verdict command
  the fleet had, named by the worker brief, `AGENTS.md`, `coord briefing` and
  `coord --help` alike, so every worker followed the instruction and the
  instruction could not produce an admissible verdict. New
  `skcapstone coord verdict <card> <outcome> --candidate --commit --tree --ref
  --agent` writes ONE native CardStore event carrying the verdict, the candidate
  path, the sha256 it computes from that file (never a digest the caller typed),
  and the typed commit/tree/ref the opener needs to bind a review card to a real
  revision. `coord link` now refuses a provisional PASS and names the new verb,
  the way the BLOCKED contract is already refused at the write path; the refusal
  is scoped to `PASS_FOR_*`/`PASS_READY_*`, so a terminal plain `PASS` is
  untouched. The review admission gate is NOT relaxed: handing a reviewer a
  binding that never existed is exactly what it refuses to do. `~/.local/bin/
  skfleet-rotate.py` is a per-host deployed artifact, so the updated worker
  brief needs a deploy to reach live workers.
- **A card voided mid-flight now skips with a logged reason instead of killing
  the node worker.** ziowk01-wsl, 2026-09-18: card 59553966 was voided and
  replaced by 59550966 during a source-binding repair while sknoded still held
  it in its dispatch queue. `Board.claim_task` raised
  `ValueError: Task 59553966 not found`, nothing between that raise and
  `main_loop`'s `while True` caught it, and `sknoded.service` exited 1 losing
  18h 15m of process state over one unusable card. `consume_one` now catches
  skcoord's typed `TaskUnclaimable`: a terminal refusal
  (absent/voided/archived/done) writes a `blocked` status for that exact
  request generation, which is what makes `offer()` decline it, frees the
  builder slot in `_node_load`, and gives `decline_reason` a real line to log
  (nothing deletes the request file when a card is voided, so without that
  status the node re-reads the same dead request every pass forever). A
  non-terminal refusal (another owner, an unmet dependency) is logged and
  retried, costing no attempt, because parking it would strand a recoverable
  card permanently. `main_loop` catches exactly `TaskUnclaimable` and
  `BuilderDispatchError` and continues; a corrupt store, a missing
  coordination home, a permissions failure or any other error still terminates
  the unit so systemd restarts it and the failure stays visible.
- **`BUILDER_DISPATCH_IDLE` no longer logs an empty parenthesis.** An empty
  candidate list left `excluded` empty, rendering as
  `reason=unschedulable: unschedulable ()`. `scheduler.select` now says
  `no candidate nodes were offered`, and `decline_reason` answers the common
  real cause up front as `builders-at-capacity: node-ziowk01=4/4`.

- **Claim ceiling: bounded per-card amnesty for defect-burned claims.** Claim
  counts are monotonic over the append-only ledger, so the 5-claim ceiling
  permanently excludes cards that churned because of an estate defect the
  fleet has since fixed (the Sep 4-6 worker-death storm, the Sep 9
  claim-release loop that took 7 SKLEGAL cards to 109-126 claims each, the
  ownership repartition churn), and the only global escape, raising
  `SKFLEET_MAX_CLAIMS` past 126, would also free the one genuine runaway
  (06a95c23, 402 claims, zero worker logs). An operator can now grant one
  card a `claim_amnesty` link naming the fixed defect
  (`coord link <cid> claim_amnesty "PR-778|ownership-repartition-churn"`);
  `_claim_ceiling_hit` and the claim-time churn breaker then charge only
  claims NEWER than the latest well-formed amnesty. Everything fails closed:
  no amnesty, a causeless amnesty (no `ref|why` shape), or a timestampless
  or unparseable one leaves the card exactly as locked as before, nothing in
  the ledger is rewritten, and a wrongly amnestied card burns at most
  `_MAX_CLAIMS` more claims and re-locks. `CLAIM_CEILING_EXCLUDED` now also
  logs WHY: total vs counted claims, the card's WORKER_DIED verdict count,
  and whether an amnesty is in effect. Ships the mechanism only; no amnesty
  event is written to any live board.
- **A reused source workspace now resets itself onto the card's exact
  base_revision instead of blocking forever.** Fleet workspaces live at
  `~/.skcapstone/fleet/workspaces/<worker>` and are reused across claims, but
  nothing ever moved HEAD back after a worker committed work and exited, while
  `_verify_source_workspace` demanded `HEAD == base_revision` on reuse. Any
  interrupted source card whose worker had committed was therefore permanently
  `WORKSPACE_BLOCKED: workspace HEAD does not match exact base_revision` on
  every later claim (measured 2026-09-18 on chi: 18 live source-only cards
  across 21 workspaces, including 3f642f75 on chiap08, parked one commit past
  its own base on its own feature branch). The reuse path in
  `_materialize_worker_workspace` now verifies the tree is clean, fetches and
  checks reachability exactly as before, then detaches back onto the exact
  base_revision, but only when the current HEAD commit is anchored by at least
  one ref, so committed custody is never orphaned; an unanchored HEAD still
  fails closed with `workspace HEAD is not anchored by any ref; refusing
  reset`. Configured `SKFLEET_WORKSPACE` checkouts keep the strict behavior
  and are never reset.

- **Fleet review opener: new review cards are admissible again.** Since the
  governed review gate began requiring a seat label, typed producer evidence,
  and a source binding, every card `fleet-review-opener` created was born
  permanently inadmissible (`wrong-seat` plus `absent-source-binding`; 357
  cards awaiting review, `eligible=0` every cycle), and since PR 567 its
  `coord create` calls failed outright. The opener now creates cards the way
  the one admitted producer (`link_review_work.py`) does: exactly one
  `seat-seraph` label, typed `--producer-identity` and
  `--candidate-evidence-sha256`, and a source binding of `--source-card`
  (the parent) plus `--head-revision` (the producer's own 40-hex
  `candidate_commit`). A verdict event that carries no typed
  `candidate_commit` has no honest source binding, so the opener skips it
  with a per-hour `OPEN_REVIEW_SOURCE_UNBOUND` diagnostic instead of
  inventing a revision, and the post-create readback now refuses (and
  fences) any card that folds back without the seat, the binding, or gate
  admissibility. The gate itself is unchanged. Backfilling the existing
  inadmissible cards is a separate operator decision.
- **Builder dispatch: a declined card now logs why.** `builder_dispatch.offer`
  returns None for reasons the operator could not see: a frozen plane, no
  Ready `builder-standby` node, an invalid source binding, and, most commonly
  on the chi fleet, a request whose retries are already spent (MAX_ATTEMPTS
  reached), which parks the card forever under its current source binding.
  Measured 2026-09-18: 17 of the 19 builder-eligible source-only cards in the
  chi ready pool sat in exactly that state (terminal `failed attempt=2` on
  node-ziowk01) with nothing in any log naming the reason. New read-only
  `builder_dispatch.decline_reason()` mirrors offer()'s decline branches, and
  the rotation loop on the Niobe host logs one
  `BUILDER_DISPATCH_IDLE|host|card|reason=...` line per declined candidate
  per cycle.

- **Route preflight stopped being rejected for how it identifies itself.** The
  gateway forwards the CALLER's `User-Agent` upstream, and the kimi upstream's
  edge refuses python-urllib's default with HTTP 403. Measured on chiap01
  2026-09-18: the identical request body returns 403 with the default agent and
  does not with a conventional one. Every kimi preflight therefore failed, the
  dispatcher logged `ROUTE_PREFLIGHT_BLOCKED ... reason=gateway rejected
  preflight with HTTP 403`, and hosts whose owned card routed to kimi reported
  `attempted=1 launched=0` cycle after cycle. The probe now sends
  `PREFLIGHT_USER_AGENT`. The same request also stopped sending
  `temperature: 0`, which the kimi backends reject outright, so the probe was
  failing on exactly the backends most likely to need probing;
  `scripts/gateway/skgw-warm` already omitted it for that reason. And the probe
  asked for `max_tokens: 1`, which a reasoning model spends entirely on
  reasoning, emitting no visible content and drawing an empty-upstream 502.
  Measured on the live gateway, identical body varying only that value: 1 and 8
  return 502, while 32, 64 and 128 return 200 with content. The budget is now
  `PREFLIGHT_MAX_TOKENS = 64`. Three defects in one request, each of which alone
  made a healthy route report as unhealthy.

- **Fleet live publisher: an unmeasured host no longer advertises zero
  capacity.** `skcapstone.fleet_live_publisher` hardcoded `"lanes": {}` in
  every snapshot it wrote, and running 41 seconds after the dispatcher on the
  packaged timers it clobbered the dispatcher's truthful lane table each
  cycle, so `reporting_capacity` read capacity 0 for healthy hosts (chiap03
  advertised 0 in the same cycle its own `SLOTS` line said `total_free=9`;
  this fed the 2026-09-16 capacity-partition outage and still poisoned the
  `owner_free=` selection diagnostic after PR #778). The publisher cannot
  measure lanes itself (targets are estate configuration in the dispatcher's
  unit environment, codex `free` is gateway-bounded), so it now carries the
  dispatcher's most recent lane table forward unchanged with a `lanes_ts`
  provenance stamp, drops it after the same 30-minute freshness fence the
  readers apply, and otherwise publishes the explicit non-dict marker
  `"lanes": "unknown"`, which capacity readers skip instead of summing to
  zero. "Could not measure" and "measured zero free slots" are now
  distinguishable in every snapshot.
- **Fleet rotation: card ownership is a pure stable hash again; live capacity
  no longer moves it.** The 2026-09-16 "place neutral cards on hosts with
  capacity" change hashed neutral cards over "hosts whose latest fleet-live
  snapshot advertises free lanes". That set differs per host and per cycle
  (snapshots race over Syncthing, and the standalone fleet-live publisher
  writes `lanes: {}`, advertising zero capacity for healthy hosts), so on
  2026-09-18 the chi fleet partitioned the same ready pool over a different
  roster every cycle (three consecutive chiap03 cycles used chiap01 alone,
  then chiap01-04, then chiap01/02/04), hosts were excluded from their own
  partition, and every host reported `owned=0` with free slots while ready
  work existed. `_pool_v2_owner_map` now ignores the capacity snapshot for
  ownership; a zero-capacity host's slice simply waits, which is the
  documented cost of stable one-card-one-owner partitioning.
- **Fleet rotation: `SELECTION_EMPTY` no longer misreports a builder-withheld
  slice as `foreign-hash-partition`.** A host whose entire hash slice is
  source-only builder work (the bulk of the current sklegal pool) logged the
  self-contradicting `owned=0 ... owners=<this host>:N`. The diagnostic now
  receives the withheld ids, reports `reason=builder-path-withheld` with
  those ids, and always appends a `builder_withheld=<n>` field.

- **The stalled-worker progress watchdog is now wired, REPORT ONLY.**
  `classify_progress` in `skcapstone.fleet.worker_watchdog` existed, was
  tested, and was called by nothing (contract 1,
  `docs/fleet/2026-09-18-learnings.md`). The dispatcher's worker-health pass
  in `scripts/fleet/skfleet-rotate.py` now classifies every live local worker
  (enumerated from BOTH migration-era tmux sessions and systemd
  `skfleet-worker-*.service` units; on 2026-09-18 all live chi workers were
  units only) and logs one greppable `WORKER_PROGRESS|` line per worker, with
  `actuation=report-only`; it kills, releases, and reaps nothing, so the
  classification can be measured for a day before anyone considers acting on
  it. `progress_at` is fed by the newest write under the worker's own
  workspace (bounded, early-exiting scan), because measured on the two live
  chi long-runners the wrapper beat is always fresh (a shell timer, 10s and
  26s old on workers 4.9h and 4.2h in), the worker stdout log stays zero
  bytes for the whole run, and the last card event was 2.2h and 4.0h stale
  while both workers were writing files minutes before the measurement
  (workspace ages 269s and 191s). Card events would have flagged both
  genuinely working workers as stalled; workspace output does not. Tests
  assert the call site, the report-only property, and the classification
  behaviour against the lifted shipped source.
- **The card decomposition preflight is now reachable:
  `skcapstone coord slice-preflight <id>`.** `skcapstone.fleet.card_slicing`
  had zero call sites. The new read-only subcommand folds one card through
  CardStore, runs `recommend_decomposition`, and prints the scope signals,
  the bounded/advisory/reject decision, any recommended leaves, and the
  `CompositionVerificationContract` the parent retains after leaves complete
  (`src/skcapstone/coord_slice_preflight.py`). It never creates or splits
  cards; the report always carries `actuation=recommendation-only`.

- **Two more contracts in `docs/fleet/2026-09-18-learnings.md`.** A worker can be
  fully productive and completely invisible: two workers with card events 2.2 and
  4.0 hours stale had written 216 and 2,351 files in the previous hour, so
  liveness must be measured by workspace output rather than by CPU (an agent
  waiting on a model is idle by every process metric) or by board events alone
  (emitted at task boundaries, so a long task looks exactly like a dead one).
  And capacity is not throughput: 48 slots running 2 workers looked like broken
  dispatch and was starvation, 27 ready cards against a 5-host hash partition,
  with the real constraint 357 cards behind a review gate reporting
  `capacity=2 eligible=0` every cycle.
- **Every coord mutation entrypoint now consults one per-seat capability
  table, and an unknown identity is refused.** PR 766 fixed one seat by name;
  the structural defect was that the gate was a deny-list with one entry, so
  link, seraph, niobe, tank, atlas, and any future seat mutated the board
  unchecked, and eleven mutating verbs (`void`, `describe`, `label`, `link`,
  `reprioritize`, `amend-criteria`, `add/remove-dependency`, `satisfy-gate`,
  `rehome`, `score`, and the archive/migrate/reconcile maintenance sweeps)
  carried no authorization call at all. `seat_boundaries` now holds the single
  decision function `require_coord_authority` over `COORD_SEAT_CAPABILITIES`
  (base seat authority plus the named `SEAT_CARD_LIFECYCLE_ALLOWANCES`), and
  `authorize_coord_mutation` (the generalized `authorize_jarvis_entrypoint`,
  which remains as an alias) is called by every mutating coord CLI verb, MCP
  handler, and the SDK. Identities are classified explicitly: exact seat names
  are bound by their table row, known operators (chef, casey, lumina, ...) and
  fleet workers / automation (`pi-codex-chiap04-<cardid>`, `cursor-*`,
  `archive-done`, ...) pass as their own classes, the identityless CLI default
  passes as the tool class, and a bare name the table does not know fails
  closed. The card-lifecycle allowance for link, seraph, niobe, atlas, and
  tank is deliberate and documented in place: measured on chi over 14 days,
  those seats claim, move, and complete their own seat-labeled cards
  (seraph 282 claims, link 118 moves) even though the charters read as if
  they never touch card lifecycle, and refusing that silently would stop the
  review and verification lanes. Mero gets no allowance. A coverage test
  parses the entrypoint modules and fails when a mutating verb exists without
  an authorization call, which is exactly how `release-claim` shipped without
  one.


- **Docs: the Mero (Overseer) seat boundary is now a verb list backed by
  measurement, not the word "read-only".** The old prose boundary was violated
  for eleven days undetected: writer `mero` produced 531 board mutations on chi
  between 2026-08-31 and 2026-09-16 (327 `move`, 149 `release_claim`, 29
  `complete`, 9 `void`, 9 `archive`, 8 `claim`), 90 percent in one controller
  burst 2026-09-07 22:00 to 2026-09-08 02:59 UTC, against 10,637 in-charter
  read-side events (95.1 percent of its output). The rewritten section in
  `docs/fleet/seat-charters.md` states the seat's purpose in one sentence,
  lists permitted verbs (`observe`, `recommend`, `create_card`, plus the
  ungated verdict/evidence link family) and prohibited verbs with the measured
  count and reason for each, rules the burst's live-claim releases (49 with an
  owner active in the prior hour, 47 on claims under 2 hours old)
  overstepping, assigns the genuinely needed stale-claim reaping (40 releases
  after more than 24h of owner silence) to Niobe via the existing typed
  recommendation contract rather than expanding mero's authority, and adds a
  three-layer detection contract (PR 766 runtime refusal, negative tests, and
  a shard-store audit query that provably flags the 2026-09-07 burst, to run
  in Seraph's cycle, never mero's own).
- **Seat charters: every running seat now has an explicit verb boundary.**
  `docs/fleet/seat-charters.md` gains boundary sections for Seraph, Atlas, and
  Jarvis (previously only Mero, Link, and Niobe had them), a dissolution
  record for Tank naming the owner of each folded duty, and a runnable
  event-store detection query keyed on prohibited verbs per writer identity.
  Grounded in a 30-day card-event census on chi (2026-08-19 to 2026-09-18):
  the census also recorded the drift each boundary flags at adoption,
  including 11 post-charter Mero mutations, Atlas void/archive on seat-seraph
  review cards, and 4,487 scheduled `jarvis` dispatch events written after
  ADR-0006 removed Jarvis from recurring scheduling (the rotate script's
  writer identity still defaults to `jarvis`, named in the Jarvis boundary as
  the highest-value enforcement fix).
- **`docs/fleet/2026-09-18-learnings.md`**: eleven failures from one day on chi,
  each written as an SKRSI boundary contract (producer, consumer, recovery
  owner, machine evidence, fail-closed condition) rather than as advice. They
  share one shape, which is the shape SKRSI already names: something asserted a
  state and nothing independently verified it. Covers the correct-but-unreachable
  function, the valid route to the wrong backend, a fail-closed gate that could
  not observe its own recovery, a distributed fence reading host-local state,
  seat identity assumed by a tool flag, merged-is-not-running and why version
  strings lie, services importing from trees agents work in, CI that ran twice
  and starved the only complete gate, verifying through the path that wrote,
  when a test fighting a change three times means the change is wrong, and the
  unowned job. Extended with four more from the seat-authorization work:
  coverage is the property (22 of 32 coord mutation entrypoints had no gate
  at all, so the fix is an enumeration test where a new verb is mutating
  until classified otherwise), an identity must be a resolved subject and
  not a free string (the literal unexpanded `SKAGENT` wrote 12 events), a
  seat retired on paper keeps writing until something checks (Tank wrote 18
  events the day before its retirement), and name the boundary you cannot
  reach yet (the coord CLI cannot reach the one PDP because `--agent` is
  unauthenticated, so the gap is stated with its unblocking condition).
- **The fleet dispatcher now writes the coordination board as `niobe`, the seat
  ADR-0006 gave the job, instead of `jarvis`.** Measured on chi, 30 days to
  2026-09-18: `jarvis` was the estate's most active writer at 12,230 events,
  4,487 of them after ADR-0006 declared Jarvis outside recurring scheduling,
  while the exact `niobe` identity showed 11. The cause was
  `scripts/fleet/skfleet-rotate.py` hardcoding `--agent jarvis` at its three
  reaper release sites (failed startups, absence-quorum reap, claim TTL). All
  dispatcher-side board writes now resolve through one `_dispatch_writer()`
  helper: default `niobe`, overridable ONLY by the explicit
  `SKFLEET_DISPATCH_AGENT` variable. The ambient `SKAGENT` is deliberately not
  consulted, because the chi hosts export `SKAGENT=jarvis` in `.bashrc`, and
  the liveness cycle's `SKAGENT` fallback was the second, unnoticed spelling
  through which any interactive run kept writing the board as jarvis. History
  is untouched: events already written as `jarvis` stay exactly as recorded.
  Pre-existing claims HELD by `jarvis` remain releasable and cannot be stolen:
  the released owner travels separately in `--owner` and every release keeps
  its `--expected-claim-revision` CAS fence, so only the audit identity on the
  release event changes. Pinned by
  `tests/fleet/test_dispatch_writer_identity.py` (verified red against the
  unfixed script first).
- **New check: merged versus running (`scripts/fleet/skfleet_merged_vs_running.py`).**
  Answers the estate's most expensive unanswered question: is what we merged
  actually what the fleet runs? Compares a git ref (default `origin/main`)
  against every fleet host over read-only ssh, by CONTENT DIGEST, never a
  version string (the skcoord incident: pip said 0.1.56, the module said 0.1.0,
  on the same host). Per host it resolves the dispatcher unit's EFFECTIVE
  ExecStart via `systemctl show` (drop-ins override the unit file's interpreter
  on every chi host), hashes the script that ExecStart actually names, and
  hashes every module of the skcapstone package that the unit's own interpreter
  resolves via `find_spec` (no package code executed). A split fleet (hosts
  disagreeing with EACH OTHER) is reported as a distinct, worse finding than a
  uniformly-behind fleet, naming the hosts in each content group; an
  unreachable host is UNKNOWN, never OK, and exit codes keep the three states
  apart (0 in sync, 1 drift, 2 could-not-measure). Report only: it never
  deploys, restarts, or repairs. Optional `--gtd-capture` upserts findings into
  the unified GTD store deduped on a stable `(source, source_ref)`;
  `--verdict-path` writes an atomic JSON verdict in the readiness-gate shape;
  the hand-installed timer units live in `scripts/fleet/systemd/`. First live
  run found a real split fleet: chiap01/02/03/08 running library content from
  `d448c2fa` (three merged commits behind main) while chiap04's interpreter
  resolved an uncommitted feature-branch checkout that matches no merged ref.
- **CI stops running twice on every PR, and a hung suite can no longer hold a
  merge for six hours.** `secret-scan.yml` used a bare `push:` and
  `docs-check.yml` used `on: [push, pull_request]`. Neither filtered branches,
  so a PR from a branch in this repo triggered both workflows TWICE, once for
  the push and once for the pull_request: the same commit, the same result, and
  double the runners. That showed up as duplicate `docs / docs-check` and
  `gitleaks` rows in every PR's check list. Both are now scoped to `main`,
  matching `ci.yml` and `providers.yml`, which already did this correctly.

    - The wasted concurrency was not free. It starved the one job that needs
      the time: measured 2026-09-18, `unit tests (py3.11)` completes in 153-185s
      and `unit tests (py3.12)`, which runs the full deterministic suite rather
      than the focused compatibility lane, needs 268-292s.
    - `pytest.yml`'s `unit` job had NO `timeout-minutes`, so GitHub's default of
      360 applied and a hung suite would hold a required check, and the merge
      behind it, for six hours. Now 30 minutes: about six times the slowest
      observed run, so a cold cache or a slow runner still passes while a real
      hang fails in minutes.
    - Note for anyone reading a cancelled py3.12 in the history: `pytest.yml`
      sets `cancel-in-progress` for pull requests, so every force-push kills the
      in-flight run. py3.11 finishes inside the usual gap between pushes and
      py3.12 does not, which is why only py3.12 appeared to be failing. Rebasing
      a PR repeatedly cancels the very check being waited on.

- **Claim TTL counts the dispatcher's `worker_liveness` link as the owner being
  alive.** That link is the strongest liveness signal the estate produces:
  `skfleet-rotate` emits one every 2 to 3 minutes for each worker it observes
  alive, its `writer` is the dispatcher, and the OWNER's name sits inside
  `link_value` as `<owner>|<claim_revision>`. Matching only on `writer`
  therefore ignored it entirely. Measured on chi: 133 of 133 evidence events
  across a sample of live cards were exactly this kind, with the workers
  themselves writing nothing at all, so a worker running past the TTL would
  have had its card reclaimed while the dispatcher was actively recording it
  alive. Found by phase 2 of the rollout, which is what report mode is for.
  A liveness link naming a different owner still does not count.
- **The dispatcher sends each lane's own model, not the bare size bucket.**
  `_lane_model` resolves a card to the model its lane actually uses (a glm
  level, the `SKFLEET_CODEX_MODEL_` override, `kimi-for-coding` or `k3`). It
  existed and was called by NOTHING, so every lane shipped the bare bucket
  `sk-s`/`sk-m`/`sk-l`/`sk-xl` as its model.

    - This never errored, which is why it survived: the bare bucket IS a valid
      gateway route, and it resolves to the LOCAL QWEN38 FALLBACK. A card sent
      to the codex lane asked for `sk-m`, was answered by qwen38, and came back
      with good work. The subscription backends were simply never asked.
    - Measured on chi 2026-09-18 from 03:58 at the gateway: qwen38 served 467
      requests from 5 local slots, while codex (32 slots) served 6, zai 1 and
      kimi 2. A codex target of 30 could never be met.
    - The size bucket stays the card's ROUTE IDENTITY. `logical_route` keeps the
      bucket; only the model actually sent becomes the lane's resolution. The
      unsized-card skip is unchanged, because a silent downgrade would hide lost
      capability behind work that quietly got weaker.
    - The guard in `tests/test_skfleet_logical_routes.py` now asserts at the
      source level that both the launch site and the post-race recheck resolve a
      lane model, and that the identity is never assigned the sent model. A test
      of `_lane_model` alone passed for the entire time the fleet was misrouting.
- **Worker startup ownership fence: a worker that does not own the folded claim
  refuses to run.** Measured on chi 2026-09-18: two duplicate pairs across
  chiap01/chiap02/chiap04, where a worker whose identity did not match the
  card's folded `claim_owner` was doing live work anyway (and three hosts
  claimed one card within 51 seconds). Root cause: every pre-launch recheck in
  `skfleet-rotate.py` (the `fresh_claimability` refold, the post-claim identity
  read, and the under-lock claim-displaced check) reads the host-local
  Syncthing-replicated store, so another host's claim still in flight is
  invisible to all of them, and `acquire_card_admission` is a host-local lock
  that cannot see cross-host holders. The wrapper
  (`skfleet-worker-wrapper.py`) now folds the card first thing at startup and,
  when the folded owner is not itself, exits with a distinct
  `ABORTED_NOT_CLAIM_OWNER|card=..|worker=..|observed_owner=..` line and a
  `startup-aborted-not-claim-owner` startup report, before any work and
  without appending any card event: the loser does not own the claim, so it
  never releases, voids, or otherwise writes to the card. The fold is the
  single arbiter; a fold that cannot be read never authorizes an abort. The
  existing `fresh_claimability` recheck is unchanged, this is a second fence
  behind it.
- **Lane admission no longer refuses a healthy lane whose binding is stated
  twice.** The rotator's health-lane list carried `(kimi, kimi-for-coding)`
  both from `LANES` and from the unconditional kimi alias append (the glm and
  codex expansions were guarded, kimi was not), so every sealed snapshot held
  two identical healthy rows for that binding and `lane_health()`'s exact-match
  check read them as ambiguity, refusing the lane as `unknown` on every cycle
  with no path to recovery: no gateway state change alters how many times the
  writer states a row. Measured live on chi 2026-09-18 04:01 CDT: the same
  snapshot admitted glm and escalate as `healthy` while kimi read `unknown`,
  the gateway's own `/health` reported both kimi backends up, and kimi sat at
  0 of its worker slots across every rotation. Three-layer fix, none of which
  weakens the fail-closed gate: the rotator's kimi expansion is now guarded
  like glm and codex; `acquire_lane_snapshot()` seals one row per
  `(lane, model)` binding; and `lane_health()` collapses byte-identical
  duplicate rows into one observation before the exactness check. Rows that
  DISAGREE for the same binding remain ambiguous and still fail closed.

- **New runbook: `docs/fleet/starting-a-new-project.md`.** Start-to-finish guide
  for standing up a new project on the coordination board: decomposition into
  independently testable cards, the title size markers (`[S]`/`[M]`/`[L]`/`[XL]`)
  and what each resolves to per lane, the silent skip of unsized cards
  (`SKIPPED_LOGICAL_ROUTE`), dependency mechanics and their honest limits,
  acceptance criteria that survive value drift, dispatch gates, and read-back
  verification through the kanban fold. Every command is taken from
  `cli/coord.py`, `cli/coord_amend.py`, `coord_completion.py`, or
  `scripts/fleet/skfleet-rotate.py`.
- **Docs: SK doc-standard compliance pass (README, SOP, docs-evidence).**
  Fixed what was actually wrong rather than adding bulk. SOP §3 claimed "there
  are five" console scripts while listing six (six is correct; the
  `skfleet-claim-expiry` row was also indented out of the table). README's
  "Related projects" still asserted skcapstone "holds no key material of its
  own", the exact false claim SOP §9 corrected on 2026-08-15 (RSA-2048 TLS
  key); it now matches §9. Removed README links to `../docs/AGENT_SCAFFOLDING.md`,
  `../docs/API.md`, `../docs/PMA_INTEGRATION.md`, and `../docs/NEXTCLOUD.md`
  (targets outside the repo that do not exist) and repaired the Quickstart path.
  SOP §6 now documents the fleet dispatcher gateway environment verified on chi
  2026-09-18: `SKFLEET_GATEWAY_URL` takes the gateway ROOT origin with no `/v1`
  suffix (the `/v1` form 404ed the health/queue probes and caused three days of
  zero dispatch), required per-lane session targets (chi currently codex 30,
  glm 9, kimi 9), and lane model resolution that fails closed on a route the
  gateway does not advertise. §8 gained matching Symptom/Check rows, including
  the cold-gateway case (backends read `unknown` until a real request has been
  served). The `docs-evidence` block gained four hermetic checks covering those
  facts, and `verified:` moved to 2026-09-18.
- **Gateway warm-start and kimi credential sync are now in the repo** rather
  than living only on the host that runs them. `scripts/gateway/skgw-warm`
  closes the cold-start deadlock: a backend reads `unknown` until
  `recordOutcome()` runs, and `recordOutcome()` runs only after a request, so a
  restarted gateway cannot clear its own health while fail-closed admission
  refuses every unknown backend. `scripts/gateway/sync-kimi-auth.sh` moves the
  kimi credential from the host that refreshes it to the host that serves it,
  refusing a credential that is malformed, incomplete, expired, or OLDER than
  the one already installed, and restarting the gateway only on a real change.
  Documented in `docs/fleet/gateway-warm-and-kimi-auth.md`, with the deployed
  drop-in kept verbatim in `reference/systemd/50-warm-backends.conf`.

- **The dispatcher sends each lane's own model, not the bare size bucket.**
  `_lane_model` resolves a card to the model its lane actually uses (a glm level
  for glm, the `SKFLEET_MODEL_`/`SKFLEET_CODEX_MODEL_` override for codex,
  `kimi-for-coding` or `k3` for kimi). It existed and was called by NOTHING, so
  every lane shipped the bare bucket `sk-s`/`sk-m`/`sk-l`/`sk-xl` as its model.
  The gateway advertises `sk-<size>-<public|internal|secret>` and not the bare
  bucket, so every request fell through to the local qwen38 backend.

    - Measured on chi 2026-09-18: `codex` (max 32) and `zai` (max 10) served
      ZERO requests while `chiap08-qwen38` served all of them from 3 slots. The
      estate's entire subscription capacity sat idle behind a 5-slot local
      fallback, and a codex target of 30 could never be met because codex was
      never asked for anything.
    - Probed directly at the gateway the same day, which is what proves the
      models themselves were fine: `sk-codex-mid` served by `gpt-5.6-luna`,
      `glm-4.7` served by `glm-5.3-flash`, and `sk-m` served by `qwen3.8-27b`.
    - The size bucket remains the card's ROUTE IDENTITY: `logical_route` in the
      route identity stays the bucket and only `model_or_bucket` and the model
      actually sent become the lane's resolution. The unsized-card skip is
      unchanged, because a silent downgrade hides lost capability behind work
      that quietly got weaker.
    - A test asserts the launch site and the post-race recheck both call
      `_lane_model`. A test of the function alone would have passed for the
      entire time the fleet was misrouting.
- **ATLAS operator surfaces now render the freeze store's tri-state honestly.**
  `skcapstone atlas eyes` rendered an ABSENT freeze store as "[not frozen]",
  which reads to a human as armed-and-healthy when the truth is "never
  provisioned, refusing everything". That is the exact collapse
  ACTUATION_READINESS_AND_FREEZE_STANDARD R4 forbids, in the dangerous
  direction: it under-reports missing safety infrastructure as healthy.
  Measured on all five chi hosts (freeze store absent on every one).
  `is_frozen`'s deliberate semantics (absent reads not-frozen, corrupt fails
  closed as frozen) are untouched; only display and status changed, all
  derived from the shared `store.check_actuation_gate` guard.

    - `eyes.assess` adds `freeze_state` (`frozen` / `active` / `unprovisioned`)
      to the assessment, and `eyes.render` shows three distinct headlines:
      `[FROZEN]`, `[active (freeze off)]`, and `[UNPROVISIONED]` with an
      explanation that every actuation refuses until a human runs
      `skoperator provision`.
    - `loop.run_once` carries `freeze_state` in its result and appends an
      UNPROVISIONED line to the operator report when no valid store exists.
    - `brief_publish.render_html` / `render_markdown` render UNPROVISIONED as
      its own state instead of falling through to "ALL QUIET".
    - soak samples carry `freeze_state`, and the operator HTTP act refusal
      payload includes it beside the raw `frozen` boolean.
- **The read-only Overseer identity (`mero`) is now refused at the coord
  mutation entrypoints.** ADR-0005 and `docs/fleet/seat-charters.md` define the
  Overseer as read-only (observe, recommend, create), and the charter even
  claims runtime enforcement, but the only identity the mutation surfaces ever
  checked was Jarvis: `authorize_jarvis_entrypoint` returned immediately for
  every other actor, and `coord release-claim` had no gate at all. Measured on
  the chi estate (per-card shard store, writer `mero`, 14 days to 2026-09-18):
  324 `move` and 147 `release_claim` events, written by an interactive
  controller session passing `--agent mero`, not by the `skfleet-mero` timer,
  whose census cycle is genuinely read-only. 55 of the 149 all-time releases
  hit a claim whose owner had been active on the card within the previous
  hour. `authorize_jarvis_entrypoint` now calls `require_authority` for the
  exact `mero` identity before the Jarvis check, so `claim`, `move`,
  `complete`, and `release-claim` fail closed as `mero` across the CLI and the
  MCP handlers, while `coord create --by mero` and mero verdict links keep
  working exactly as the coord briefing documents. `pi-mero-*` lane workers
  are ordinary workers and are not affected.

- **The read-only Overseer identity (`mero`) is now refused at the coord
  mutation entrypoints.** ADR-0005 and `docs/fleet/seat-charters.md` define the
  Overseer as read-only (observe, recommend, create), and the charter even
  claims runtime enforcement, but the only identity the mutation surfaces ever
  checked was Jarvis: `authorize_jarvis_entrypoint` returned immediately for
  every other actor, and `coord release-claim` had no gate at all. Measured on
  the chi estate (per-card shard store, writer `mero`, 14 days to 2026-09-18):
  324 `move` and 147 `release_claim` events, written by an interactive
  controller session passing `--agent mero`, not by the `skfleet-mero` timer,
  whose census cycle is genuinely read-only. 55 of the 149 all-time releases
  hit a claim whose owner had been active on the card within the previous
  hour. `authorize_jarvis_entrypoint` now calls `require_authority` for the
  exact `mero` identity before the Jarvis check, so `claim`, `move`,
  `complete`, and `release-claim` fail closed as `mero` across the CLI and the
  MCP handlers, while `coord create --by mero` and mero verdict links keep
  working exactly as the coord briefing documents. `pi-mero-*` lane workers
  are ordinary workers and are not affected.

- **Readiness checks each unit against the interpreter it declares.** The gate
  tested every unit's module imports against one interpreter (`--python-bin`),
  but a unit is entitled to its own virtualenv and declares it in `ExecStart`.
  Measured on chiap04: `hermes-gateway.service` runs
  `/home/skuser01/.hermes/hermes-agent/venv/bin/python -m hermes_cli.main` and
  had been active since 2026-08-27, yet readiness reported the module did not
  import, because it tested `~/.skenv/bin/python3`. Under the unit's own
  interpreter it imports fine. The staged rollout consults the readiness
  verdict as its gate, so that false failure reported a healthy host as
  not-ready and halted the rollout on it after a successful deploy.
- **Cards blocked on the human operator now stop being dispatched, and appear in
  the unified GTD.** A worker could already write
  `BLOCKED blocked_on=human referent=approval:<x>`, and it achieved nothing:
  card `83e498b6` carried exactly that verdict from 2026-08-28, and refill waves
  claimed straight through `Board.claim_task`, which has no human gate, then
  overwrote it as a retryable `blocked_on=capability`. That card now has 58
  claims across 6 owners, 47 of them one seat re-claiming every 10 minutes, and
  no agent can ever finish it because it needs a Tailscale admin console.
  Separately, 16 open cards sat at `blocked_on=human` surfaced to nobody.

    - `human_wait.waiting_on_human(home)` derives the queue from the EXISTING
      `blocked_verdict` / `review_admission.parse_blocked_on_link` parsers, and
      `assert_human_claim()` follows `assert_governed_review_claim`'s shape. No
      new label, field, store, dashboard or push.
    - The assert is called at `coord claim` and the MCP `_handle_coord_claim`.
      `coord claim --force`'s help already promised "human gates still cannot be
      bypassed" while no such gate existed.
    - `skcapstone coord waiting-on-human [--sync-gtd]` lists the queue and
      upserts each card as a GTD waiting-for, idempotent on
      `(source="coord-human", source_ref=card_id)`.
    - A later agent-written `blocked_on=capability` does NOT clear the hold;
      only a human-authored approval, void or reopen discharges it.
    - Known gap: `Board.claim_task` in the sibling skcoord package is the true
      chokepoint and is untouched, so a caller reaching skcoord directly still
      bypasses.
- **Claim-time churn breaker: refuse a looping claim until the blocker is
  recorded (ships DEFAULT OFF).** The claim ceiling stops dispatch only AFTER
  five wasted claims and never asks why, and it never self-clears: the
  scheduler's own comment says claim counts are monotonic and the only exits
  are satisfying the gate, voiding, or raising the ceiling. Measured on chi:
  `83e498b6` has 58 claims across 6 owners (47 of them one seat re-claiming
  every 10 minutes) and needs a human's admin console; `bfbb2986` has 55 and
  needs an unreachable host, while already labelled `not-claimable` and
  refilled anyway. 117 cards are now permanently excluded, against a
  dispatchable pool of roughly 29.

    - `fleet/churn_breaker.py` refuses a claim on a card with roughly 5+ claim
      attempts or 3+ distinct owners and no terminal state, until a blocker is
      recorded. `SKFLEET_CHURN_BREAKER_MODE` is `off` / `report` / `enforce`,
      mirroring `SKFLEET_CLAIM_TTL_MODE` including that `off` returns before
      doing any work. Non-finite thresholds are rejected.
    - No new vocabulary: re-permission requires the existing
      `blocked_on=<kind> referent=<kind>:<id>`, read from the fold AND from
      `coordination/card_events` where `coord link` actually lands.
    - Same-owner re-claims are not miscounted: a worker re-claiming a card it
      holds writes a second claim that one release settles.
    - All six skcapstone call sites of `Board.claim_task` are covered, and a
      test greps `src/` for `.claim_task(` so a seventh cannot be added
      silently. `Board.claim_task` itself, in the sibling skcoord package,
      remains a bypass.

- **Shell-quote the staged rollout's remote command.** The staged rollout had
  never once deployed to a remote host: every run halted on its first step with
  git's usage text, which looks nothing like the real cause. `ssh host a b c`
  does not deliver a, b and c as three remote argv entries; it JOINS them with
  spaces and hands the result to the remote login shell to re-parse, so the
  remote received `bash -lc git -C ~/work/skcapstone pull` and `bash -lc` took
  only its first word as the command string, running bare `git` with the path
  and `pull` landing in `$0`, `$1` and `$2`. Verified live against chiap03:
  unquoted returns git's usage, quoted returns the revision.

    - The existing tests could not catch this. They substitute a fake runner
      and assert on the argv list, so the argv never reaches a real ssh and the
      flattening never happens. The new tests re-join and re-split the argv the
      way ssh and the remote shell actually do, across every deploy AND
      rollback step, because `cd X && pip install -e .` and the cp step carry
      spaces and shell operators too.
    - Two adjacent gaps found while using it and deliberately NOT fixed here:
      the gate reads the readiness verdict from the LOCAL home, so a rollout
      driven from outside the estate fails its gate after a successful deploy;
      and the `record` step runs before `pip_install` while importing
      `rollout_history`, so a host whose installed package predates that module
      cannot bootstrap itself through the rollout.

- **Probe the gateway at its ROOT, not at the configured path.** The chi fleet
  had not launched a worker in three days: 373 consecutive NOOP cycles with
  every card blocked on
  `LANE_ADMISSION_BLOCKED|codex=unknown,escalate=unknown,glm=unknown,kimi=unknown,qwen=unknown`,
  while the gateway itself was healthy throughout. All three rotate hosts
  carried `SKFLEET_GATEWAY_URL=http://<host>:18790/v1`, and `/health` and
  `/queue` are served at the gateway root, so both probes 404ed, every lane
  resolved to `unknown`, and `lane_health()` is fail-closed on unknown by
  design. `e1ada0e7` had removed the hardcoded default and made the variable
  mandatory, and the docs show `$SKFLEET_GATEWAY_URL/v1/chat/completions`
  directly beside `$SKFLEET_GATEWAY_URL/health`, which makes folding `/v1` into
  the base URL the natural operator mistake.

    - `fleet_lane_health.gateway_root()` discards any path component, and is
      applied in BOTH places that compare an endpoint: the snapshot seal in
      `acquire_lane_snapshot` and the comparison inside `lane_health()`.
      Normalizing only the first relabels the outage as `endpoint-mismatch`
      with `errors: []`, which is strictly worse: the same total dispatch
      outage with the one diagnostic that exposed it deleted.
    - `fleet/review_capacity.acquire_review_route_snapshot` had the same defect
      independently. It appends `/v1` itself for the models probe while
      `/health` and `/queue` are root-relative, so a `/v1` base requested
      `/v1/v1/models`, returned no routes, and reported zero review capacity.
    - Both modules' existing test mocks resolved a request by its trailing path
      segment only, so neither could distinguish `/v1/health` from `/health`.
      Strict openers that route on the full path and 404 a miss were added,
      each with a test proving the strict opener really does reject the
      doubled prefix.

- **Release a card claim whose owner has stopped touching it, without
  requiring any host to prove the owner absent (ships DEFAULT OFF).** 349
  claims were held on chi and unreleasable: `reap_dead_claims()` releases only
  after every authoritative host proves absence, which is unsatisfiable when
  liveness evidence is host-local, most owners are one-shot identities with no
  process to find, and the store is partitioned. A second gate,
  `_parse_worker_owner()`, skips any owner not shaped
  `pi-<lane>-<host>-<cid>` before liveness logic runs, which alone accounts for
  146 of the 349.

    - `fleet/claim_expiry.py` decides, from events already on disk, which
      claims are past an idle deadline (`SKFLEET_CLAIM_TTL_H`, default 48h,
      non-finite values and anything under a 1 hour floor refused). Ownership
      and the claim revision come from `CardStore.fold()`; a hand-rolled replay
      was tried first and diverged from the fold on 75 of 143 held cards, so it
      was deleted rather than patched.
    - Liveness is measured across BOTH event stores. `coord link`, `verdict`
      and `evidence` are written to `coordination/card_events/` (81,207 records
      on chi) and never touch `cards/<id>/events/`, so an idle clock reading
      only the per-card shards is blind to the entire review workflow: an
      adversarial review demonstrated a worker posting verdicts being measured
      as idle for its whole run and losing its card.
    - Activity counts when written by the owner OR by a worker identity
      referencing that card, because the owning identity is frequently not the
      working one (29% of held cards had an owner that wrote nothing but its
      own claim). Counting any writer is the opposite error: three held cards
      had an owner idle 32 hours while a seat wrote within 10 minutes.
    - `skfleet-claim-expiry` reports what would be reclaimed and never writes.
      `_expire_idle_claims()` returns before importing anything when the mode
      is off, so a host carrying the new script with an older package cannot
      fail mid-cycle, and a store-read failure is contained rather than
      aborting the rotation.

- **Staged rollout and rollback: deploy to one node at a time, verify each,
  halt on the first failure, and go back (nimble-factory Plan B3, phase
  2).** Measured causes: phase 1 found four drift incidents by hand in one
  session that no automated signal reported (see the rollout-observability
  entry below), and a manual four-host roll on this same branch surfaced a
  stale dispatcher copy on the first host taken (`chiap02`) before the same
  step ever reached the other three; had all four gone at once, three hosts
  would have been mid-change when the problem first showed up. This phase
  turns that one measured-safe ordering into a mechanism instead of an
  operator's memory.

  - `rollout_history.record_deployment(home, manifest)` /
    `previous_manifest(home)` give a node-scoped, append-only record of the
    manifest a node ran before each change, so "the previous manifest" is a
    fact rather than a reconstruction; before this, the only rollback
    practice in this estate was hand-written `card_events` evidence with no
    code behind it.
  - `staged_rollout.plan_rollout`/`execute_rollout` deploy to nodes in a
    given order, one at a time: record, then the same four steps
    `docs/fleet/activation-runbook.md` already documents by hand (git pull,
    pip install, copy the dispatcher script, converge), then gate with the
    existing readiness verdict plus `node drift`'s own no-unambiguous-drift
    rule, never a second notion of "healthy". The first node that fails to
    deploy or fails its gate halts the rollout; every later node is left
    untouched, never attempted.
  - `staged_rollout.plan_rollback`/`execute_rollback` return nodes to
    whatever `rollout` recorded for each of them, same staging and halt
    rule. A node with no recorded previous manifest makes rollback refuse
    outright rather than guess. Rollback re-runs the gate after every node,
    including a successful one, on the same reasoning the forward path
    already accepts the cost for: this estate has two documented cases of
    an unverified change going unnoticed for a long time because nothing
    checked after it landed (a release uninstalled for sixteen hours; a
    dispatcher timer active-but-not-enabled for seven weeks).
  - `skcapstone fleet rollout` and `skcapstone fleet rollback` are the CLI
    surface, siblings of `fleet node drift`: report-only in spirit, `--json`
    and `--strict` (non-zero exit, no output change) follow the same
    contract. **`--apply` is required to execute for real; both default to
    a dry run** that previews every node's plan, numbered, in visiting
    order, with zero network or filesystem-writing calls.
  - Documented in `docs/fleet/rollout-drift.md` (new section 4), with
    pointers updated in `docs/fleet/activation-runbook.md` and
    `docs/RELEASING.md`. **This is human-invoked, not an autonomous
    actuator: nothing schedules it.** `Seat.ATLAS` is still bound to
    `{OBSERVE, ACTUATE_APPLICATION, CREATE_CARD}` only, `Action.DEPLOY`
    remains with the retired `Seat.TANK`, and ATLAS's ported
    release-and-install duty is still recorded as inoperable in
    `docs/fleet/seat-charters.md`, which now also states concretely what
    granting `DEPLOY` would take given that the manifest, the gate, and the
    rollback target it was missing now all exist.

- **Rollout observability: a deployment manifest, a caller for the readiness
  gate, and a drift check, quiet by default (nimble-factory Plan B3, phase
  1).** Measured cause: four drift incidents found by hand in one session
  that no automated signal reported, because a version string proved what
  tag was installed and nothing about whether the installed files matched
  it. Three different `skmail` binaries sat across five hosts, none matching
  the repo, invisible to every version check because the file was never in
  `pyproject.toml`'s `script-files` and so belonged to no package at all.
  Separately, `skfleet-rotate.timer` was active but not enabled (no
  `timers.target.wants` symlink) on all three rotate hosts for at least
  seven weeks; a reboot on any of them would have stopped fleet dispatch
  fleet-wide, with nothing reporting it. Found by following the same
  investigation, fixed, and now checked continuously rather than by luck.

  - `deployment_manifest.build_manifest(repo_root, home)` pins `revision` (a
    content digest, not a timestamp, so identical state always compares
    equal), `git_sha`, `package_version`, `required_env` (reused from the
    readiness gate's own AST parse, never hand-typed), and `units`.
  - `scripts/fleet/skfleet_readiness.py` finally has a caller
    (`skfleet-readiness.service`/`.timer`, every 15 minutes), is scope-aware
    via the paired timer's `ActiveState` rather than `is-enabled` (measured
    identical across rotate and seat hosts, so useless for this), and writes
    its verdict to a node-scoped path so five hosts sharing one Syncthing
    folder do not overwrite each other's result.
  - `rollout_drift.detect_drift` compares a node's installed content and
    live state against a fresh manifest: `missing`, `changed`, and
    `enablement_mismatch` findings, never collapsed into one label, plus the
    enablement check widened to cover hand-installed critical units (the
    dispatcher timer above was never in the shipped tree, so a shipped-only
    check could never have caught the incident it exists for).
  - `skcapstone fleet node drift` gives that check a caller. Run against
    this checkout its default output was 20 drift lines, and 14 were units
    this workstation never installs on purpose; the same shape was measured
    on two live hosts against their own pinned commit. This estate has no
    per-host role manifest, so "this host's role never installs it" cannot
    be told apart from "a rollout should have installed it and did not."
    Rather than guess, the default text output now lists every unambiguous
    finding by name (`changed`, `enablement_mismatch`, `git_sha`) and folds
    ambiguous `missing` findings into one count with a pointer to `--json`,
    the flag that actually expands it (`--strict` only changes the exit
    code; both still act on every finding, missing included).
  - Documented in new `docs/fleet/rollout-drift.md`, with pointers from
    `docs/fleet/activation-runbook.md`, `docs/fleet/seat-charters.md`, and
    `docs/RELEASING.md`. **This phase observes and does not actuate: no
    staged rollout, no rollback by manifest, and no change to ATLAS's
    authority.** `Seat.ATLAS` is still bound to `{OBSERVE,
    ACTUATE_APPLICATION, CREATE_CARD}` only, and its ported release-and-install
    duty is recorded as inoperable pending further work.
  - **Review follow-up, same phase.** A FAILED unit was previously
    self-consistent with a disabled `UnitFileState` and produced zero
    findings (the chiap08 seat unit that sat FAILED for weeks would never
    have been caught by the code as first written); `detect_drift` now
    reports a `failed` finding, in the default output. The readiness
    gate's own unit pair existed in the repository and on no host, because
    nothing installed it; `skfleet-readiness.service`/`.timer` are now in
    `skcapstone.systemd.ALL_UNITS`, the list `skcapstone daemon install`
    actually copies and enables (confirmed absent on chiap01 beforehand).
    `deployment_manifest.write_manifest` had no caller; `skcapstone fleet
    node manifest` is now that caller, publishing a manifest to a
    node-scoped path without changing what `node drift` itself compares.
    `detect_drift` now also digests every other `pyproject.toml`
    `script-files` entry against `~/.skenv/bin/<name>`, not just the
    dispatcher script, so the next divergent binary installed the same way
    `skmail` was is no longer invisible either.

- **Salvaged four pieces from a branch stranded on a production host.** `chiap08`,
  the chi estate's elected control-plane host, was found running a local branch 12
  commits ahead of main, 235 behind, never pushed. The branch itself must never be
  merged: `git merge-tree` reports zero conflicts because it holds whole-file older
  versions rather than conflicting lines, and merging it would have removed the
  claim ceiling, casey-authorization, the gated exit code, gate-satisfaction
  tracking and the commit-evidence gate, while shrinking the dispatcher from 6,842
  lines to 4,480.

  - `ProgressObservation` and `classify_progress()` in `fleet/worker_watchdog.py`,
    a bounded progress-proof classifier, landed as a delta into main's current file
    rather than by copying the branch's divergent version of that module.
  - The worker file heartbeat is detached from worker pipes, so a worker's exit
    evidence no longer depends on pipe state.
  - Gateway-routing work is kept off the qwen lane. The original fix assumed two
    call sites for `qwen_suitable()`; main has four, so all four are updated and a
    test now counts them, making a future partial application fail loudly instead
    of silently under-enforcing.
  - **Workspace custody is verified before cleanup.** This covers a window the
    commit-evidence gate structurally cannot see: that gate inspects a card at
    `coord complete` or `coord move done`, so a worker that crashes or is reaped
    beforehand leaves nothing behind and nothing notices. Custody is derived from
    the card's `commit_sha` and `branch` links, reusing `commit_sha_is_valid`, and
    the literal `none` sentinel satisfies it. `cleanup_decision()` is called at
    every worker exit; only the destructive execution is deferred, behind an
    explicit `# intentionally-unwired:` marker naming the reason.

  Deliberately not taken: a `coord gates` consolidation that predates several
  governance controls and would have silently regressed the diagnostic, and
  `seat_shadow_entrypoint.py` with its units, which main renamed and reimplemented
  in #638 after the old unit failed on enable.

- **Docs: the tank-to-atlas fold moved the duty, not the authority; charter
  now says so.** `docs/fleet/seat-charters.md` and
  `docs/fleet/activation-runbook.md` now document that ATLAS's ported
  release-and-install duty is inoperable pending spec A.4 / Plan B3: `Seat.ATLAS`
  in `seat_boundaries.py` has no `DEPLOY` action, `_role_seat_metadata` in
  `scripts/fleet/skfleet-rotate.py` still gates the artifact digest only on
  the retired `tank` branch, and ATLAS's own dispatch-layer rail brief tells
  workers not to deploy. No source, script, or test file changed; this is a
  documentation-only correction so an operator reading the charter does not
  conclude a governed release can be dispatched through ATLAS today. The
  charter also states plainly what not to do: do not route a routine release
  through the Casey-directed emergency gateway as a substitute, since
  `JarvisEmergencyGateway` holds `DEPLOY` and `RELEASE_ARTIFACT` unbounded
  with no artifact-digest fence, which is strictly worse than waiting for B3.
  Added two measured rollout ordering constraints to the activation runbook:
  upgrade every host's code before converging (an un-upgraded host's stale
  `LIFECYCLE_SEATS` still contains tank, so a five-seat control-plane record
  synced to it makes `load_control_plane` raise for all five seats on that
  host), and converge only on the elected host (`converge_lifecycle_seats`
  derives `active_host` from the local machine and overwrites the synced
  record, so converging from the wrong host can leave two hosts each
  believing they are elected during the Syncthing propagation window; a
  code-side refusal for this is tracked separately and not yet confirmed
  landed). Also documented that `rollback_lifecycle_seats` restores its
  captured files sequentially with no staging, so a failure partway can
  leave the control plane restored and the placement manifest not; an
  operator rolling back should read back both files before trusting the
  result.

- **Fold the tank seat into atlas; seat depinning did not land (nimble-factory
  Plan B2).** ADR-0005 names ATLAS as Operations, and ATLAS absorbed tank's real
  activity (releases and rollback rehearsals, 26 events), so `LIFECYCLE_SEATS`
  in `src/skcapstone/lifecycle_seats.py` is now five: link, mero, seraph,
  niobe, atlas. The `skfleet-tank.service` / `skfleet-tank.timer` pair is
  deleted from both systemd trees, and the bounded batch dispatch layer in
  `seat_cycle_entrypoint.py` now accepts `atlas` only, not `{"tank", "atlas"}`.
  `seat_manifest_audit.SEATS` now derives from `LIFECYCLE_SEATS` instead of
  restating it as a second hardcoded roster, which is exactly the drift that
  briefly had the audit still checking a seat, tank, that no longer existed.
  `seat_boundaries.Seat.TANK` is
  deliberately retained: tank is no longer a seat that runs, but it stays a
  known actor in the authority model so its historical board actions still
  resolve. `lifecycle_seats` also gained a generator for `seat-placement.json`,
  so that manifest stops being hand-maintained; nothing in the repository
  previously wrote it.

  **Plan B2's other half, letting any host in an estate run any seat, did not
  land, and is dropped rather than deferred.** Its premise was measured false:
  the CardStore claim fence cannot exclude a concurrent second host. `fcntl.flock`
  is taken on a card's local directory, and `~/.skcapstone` is a per-host local
  ext4 volume replicated asynchronously by Syncthing, so the same card has
  different inodes on different hosts, one flock per host, no cross-machine
  exclusion. `acquire_card_admission` says as much in its own docstring: "ON
  THIS HOST." `active_host` in `seat-control-plane.json` is therefore currently
  the only cross-host exclusion the estate has, and seats remain host-pinned to
  it. See [Amendment B](docs/superpowers/specs/2026-09-17-seat-exclusion-amendment.md)
  for the measured cause, three options, and a recommendation. This change is
  code and tests only: nothing here was rolled out to any live host, and no
  live estate's `seat-placement.json` or `seat-control-plane.json` was touched.

- **PR policy: branch push by default, PR per batch (nimble-factory Plan B1).**
  Measured cause: of the six skcapstone workflows, `docs-check` and `secret-scan`
  fire on any branch push and cost about 0.4 minutes total, while `ci`, `pytest`,
  `providers`, and `publish` fire only on a PR or on `main`. The PR was where the
  20 to 30 minute delay lived, and it was paid on every routine card. Separately,
  over 1,200 live cards, only 15 percent are sensitive enough to need the
  independent review a PR forces.

  - The worker launch prompt's DEFINITION OF DONE no longer says "Work is NOT
    done until it is an open pull request." The new default: branch first, never
    commit to `main`, commit as soon as a fast check passes, push the branch, and
    record the branch and the exact commit SHA as evidence.
  - `pr_required(core)` in `scripts/fleet/skfleet-rotate.py` opens a PR only when
    a card's title or a label matches `capauth`, `credential`, `custody`,
    `issuer`, `secret`, `key`, `rollback`, `deploy`, `production`, `release`, or
    `migration`. Every other card is batched into one PR per cycle by the
    Integrator seat instead of one PR per card.
  - Evidence moves from a PR URL to `skcapstone coord link <card> branch
    <repo>:<branch-name>` and `skcapstone coord link <card> commit_sha
    <40-character SHA>`. The branch link is repository-qualified because the
    fleet dispatches across skcapstone, skcoord, skchat, and others, and a bare
    branch name does not say which repository to fetch from. A card that needed
    no repository change links `commit_sha` to the literal `none`, which is a
    recorded decision rather than a gap.
  - Dropping the PR requirement lowers traceability unless the replacement
    evidence is actually required: measured on 544 completed cards under the old
    PR-mandatory policy, only 26.8 percent carried any code-evidence link.
    `complete_coord_task` and `coord move <id> done` now both refuse to complete
    a card carrying a `repo:<name>` label unless it also carries a `commit_sha`
    link, naming the command that supplies it. This enforcement is scoped to
    cards with that label. The original 12.6 percent figure here (739 of 5,861
    cards) was measured against raw `initial_labels`, not the folded labels the
    gate actually reads (initial_labels plus every later `add_label` /
    `remove_label` event); measured correctly, against folded labels, on a
    400-card fold sample, the figure is approximately 23.2 percent. A card
    without the label still routes to the code bridge by default and can
    produce code without tripping this gate.

- **Card lifecycle correctness (nimble-factory Plan A).** Measured cause: 444 open
  cards, 235 claimed and then abandoned with no recorded reason, some claimed
  hundreds of times. Cards looped because their acceptance criteria named an
  external reviewer the worker could never be, and nothing capped re-dispatch or
  recorded why a claim ended.

  - Claim ceiling keyed on claim events rather than launch evidence, so a card
    cannot be re-dispatched indefinitely. Ceiling exclusions are logged per card
    and counted separately from ordinary backoff, because an exclusion that reads
    as temporary backoff is invisible and permanent.
  - `exit_gates` separate criteria a worker owns from criteria only another seat
    can satisfy. `await_gates` records the worker-terminal state as a ledger fact,
    and `coord satisfy-gate` clears each gate so the card becomes dispatchable
    again. Both ship together: a producer without an exit converts a looping card
    into a permanently stuck one.
  - `coord complete` and `coord move <id> done` both refuse a card with
    outstanding gates, naming the gates and their owners. Gating only the first
    left the second as an unlocked side door, which reads as enforcement while
    providing none.
  - `--abandon-reason` on `coord release-claim`, recorded at every release site
    the vocabulary can honestly describe. Where it cannot, the reason is omitted
    rather than guessed: `_release_exact` is shared by seven callers with
    genuinely different causes, and a wrong label is unfalsifiable afterwards.
  - Fleet readiness gate refusing to start a node whose required environment
    variables or modules are missing. The first deploy it ran against caught a
    real configuration gap.
  - `scripts/fleet/backfill_exit_gates.py` splits gate language out of existing
    cards. Dry run by default; `--apply` writes a backup first because `core.json`
    is the only copy of `acceptance_criteria` and there is no ledger to recover
    from. It refuses to write a card whose split would leave no criteria at all.

  Requires `skcoord>=0.1.77`. The floor is deliberately one past the newest
  published tag so installing fails loudly rather than resolving to a real but
  lacking release; see the comment in `pyproject.toml`.

- Card `5f178417`: reconcile all running builder requests before filling up to
  four exact-claim worker slots; preserve uncertain live generations and block
  expired unclaimed offers without launch.

- Card `3402048c`: re-fold builder offers before each prelaunch binding check;
  durable mismatches block only the exact request generation without consuming
  a launch attempt, while preserving source reconstruction and claim fences.

- Card `53009558`: keep POOL_V2 source revisions anchored to raw `core.json`
  when criteria events change the folded card, so unchanged preclaim snapshots
  match while real source changes still fail closed.

- Card `81da24f6`: bound assigned-review observation to the immutable POOL_V2
  review snapshot so an empty Seraph selection emits its typed no-op before the
  service deadline, and terminate and reap the dispatcher process group on
  timeout while preserving diagnostics in an auditable health receipt.

- Card `4dcb5258`: preserve canonical and Syncthing conflict files verbatim
  instead of promoting, replacing, or deleting them by mtime; emit
  hash-bound diagnostics without declaring either copy authoritative.

- Card `4a80d2c9`: paginate the Mero blocker census across bounded cycles:
  a census-local checkpoint at `mero_census/pagination.json` records the
  window position so runs beyond the 4000-card cap deterministically sweep
  the tail of the sorted card id list, the report carries a coverage
  contract (window bounds, position, cycle, pass completion) proving
  eventual full coverage, and the 200-finding cap defers rather than drops
  unemitted findings; the checkpoint is committed atomically, touches no
  card event or lifecycle field, and preserves observe/recommend-only
  authority.

- Card `ab2a3244`: accept systemd's active/running timer state during a proven
  timer execution, avoiding a false rollout failure and redundant timer start.

- Card `f6d18fcf`: serialize Tank, Seraph, and activation-selected Niobe in one
  non-overlapping systemd generation, continue after bounded seat failures,
  and retain the shared rotation lock as defense in depth.

- Card `f6d18fcf`: give Seraph a bounded wait for the shared fleet rotation
  lock while preserving Niobe's existing wait and nonblocking Tank and Atlas
  behavior, with the Seraph lock, dispatch, and cleanup budget below the
  300-second service deadline.

- Card `9150a101`: propagate the bounded Seraph batch size through both
  `SKFLEET_TARGET` and `SKFLEET_SEAT_TARGET` so the shared dispatcher does not
  reject a manager environment that omits the required general target, and
  provision Seraph with Niobe's existing configured gateway-route drop-in.

- Card `4d90bd7a`: ship the host-neutral `skfleet-niobe-live.env.example` template in Python wheels and source distributions so packaged Niobe lane setup stays reviewable and content-free.

- Card `5245b3a5`: bound both gateway route-preflight requests to Niobe's
  inner cycle deadline and stop selection before workspace, claim, or launch
  when the terminal-receipt reserve begins, preserving fail-closed routing and
  a terminal cycle receipt before the outer dispatcher timeout.

- Card `964aa0ae`: preserve the pre-claim lifecycle column when a claim is
  released, so review-shaped backlog, ready, and doing cards remain withheld
  until an explicit move to review; exclude `do-not-claim` reviews while
  preserving governed review admission and success-only launch budgeting.

- Card `83754e0e`: unify the governed review lifecycle so an unowned
  review-column card carrying the exact `review` label folds to claimable
  reason `governed-review` and dispatches through the bounded POOL_V2
  admission snapshot, while every other review marker stays diagnostic-only
  and fails closed; the Link recommendation and Niobe launch paths require
  the same exact state, repairing POOL_V2-admitted cards withheld with
  reason=review.

- Card `27fd3463`: preflight repository and protected-branch merge policy,
  select an allowed merge method deterministically, and fail closed before
  mutation when policy is unavailable or disjoint.

- Card `b35fdf93`: audit profile-required timers through their exact
  `timers.target.wants` links and active waiting state, converge missing
  enablement without activating allowed-only timers, and record every enable
  or disable attempt in append-only attributable evidence.

- Card `74a0c101`: make the authoritative review column mandatory for pool,
  recommendation, and launch admission; exact governed-review claim release
  restores review while a later explicit backlog move suspends dispatch.

- Card `e058c2c8`: add a host-neutral workspace-runtime bootstrap that
  atomically admits under a registry lock from live meminfo and exact
  per-bucket occupancy via `fleet.capacity.admit_headroom`, then creates and
  retires isolated per-card workspaces through thin injected (or default git)
  actuators with exact path/binding checks and rollback, plus claim/unit
  mapping, successor safety, and terminal-only Herdr reclaim selection, without
  host or model contract bindings.

- Card `d49c82a1`: bound stale source-ref probes so selectable Niobe
  candidates cannot consume the cycle deadline, and terminate and reap the
  dispatcher process group before recording timeout rc=70 diagnostics.

- Card `970454ed`: bound Niobe scheduler work to ready and governed-review
  candidates, and convert its fixed 270-second dispatcher timeout into an
  auditable nonzero health receipt with preserved stdout and stderr.

- Card `fe620f49`: route elastic governed reviews to the single configured
  Niobe placement host, failing closed on missing, ambiguous, dirty, or
  conflicting pinned placement while preserving ordinary and seat ownership.

- Card `d6c08352`: preserve complete typed single-seat review markers across
  executable lifecycle transitions, and resolve empty-title review routes from
  exactly one canonical logical size label so released reviews can relaunch.

- Card `0c678c8e`: include Pi-emitted `name` and `contextWindow` in the catalog
  inventory fingerprint so identical logical IDs with metadata drift rewrite
  `models.json` instead of reporting `changed=[]`.

- Card `75de8848`: close Pi catalog review FAIL findings from `e1f4321e` /
  PR 699 — no size downgrade, healthy logical routes only, health-aware
  fingerprint, required `SKFLEET_GATEWAY_URL`, and gateway revision passed into
  reconciliation.

- Card `075a8493`: Pi's SKGateway catalog reconciler now selects only currently
  advertised gateway routes, invalidates stale served-model names when the
  gateway revision or inventory fingerprint changes, and falls a stale
  `defaultModel` back across policy-compatible logical size capacity without
  hardcoding host targets or concrete served model names.

- Added an exact, reversible coordination command for quarantining one stale
  ownerless projection bound to a voided card. Card-generation and projection
  SHA-256 fences prevent stale or broadened mutations, and restoration verifies
  both the quarantined bytes and the original retirement receipt.

- The fleet liveness publisher now reads pane evidence only through an
  explicit namespace-safe tmux socket (`SKFLEET_TMUX_SOCKET`, set to
  `%t/skfleet/tmux.sock` by its `PrivateTmp=yes` unit). A missing, non-socket,
  or unreachable socket fails closed without replacing the last published
  snapshot; `failed to connect` is no longer accepted as empty-success
  evidence. The oneshot preserves that runtime directory after exit so the
  explicit socket remains available to the next publication cycle.

- Review completion now uses exact-head hosted check totals for non-SKCapstone
  repositories instead of imposing SKCapstone's Python check names. Missing,
  partial, non-success, and stale hosted evidence still fail closed.

- Card `353e53d2`: the lifecycle seat manifest audit
  (`scripts/fleet/seat-manifest-audit.py`) now validates the documented
  canonical seat schema (`sk.lifecycle-seat/v1`) instead of three obsolete
  fields. The Link activation preflight had reported 18 false findings (3 per
  seat) because the audit required `mail_protocol.read_all_recipient` (the
  canonical field is `read_direct_and_all`), a `model_policy` block (canonical
  manifests carry top-level `model_route`/`model_profile`), and a
  `card_contract` block no canonical manifest carries. The audit now checks
  the documented mailbox, logical route, and lifecycle fields
  (`read_direct_and_all`, `model_route`/`model_profile` with card-scoped
  opt-in escalation, `schema`, `activation_state`, `safe_retirement`,
  `lifecycle_beat`) and still fails closed for genuinely missing
  requirements. Identity, estate, duplicate-fingerprint, and required-file
  checks are unchanged. Read-only toward operator manifests.

- Builder source reconstruction failures now write request-bound, retry-bounded
  status and continue to later queued work instead of terminating `sknoded`.

- Fleet hosts can publish exact local worker and claim-generation liveness
  through a dedicated read-only timer, without restoring per-host dispatch.
  Reaper authority still requires fresh, valid evidence from every configured
  host; centralized Niobe remains the only launch authority.

- Fleet workers now classify an empty code-0 exit without an attributable
  exact-claim card mutation as ineffective, apply bounded retry suppression,
  and retire that worker generation's liveness projection as inactive. The
  attribution window ends at exact release or supersession, so later writes
  by the same worker cannot retroactively make the released attempt succeed.

- Builder dispatch now releases the prior exact claim and blocks without
  launching when a changed offer supersedes persisted status for the same card.

- Card `7a13d0e1`: bound the Niobe dispatcher to 270 seconds, preserving its
  240-second fair lock wait while leaving 30 seconds for cleanup before the
  systemd service deadline.

- The shared fleet rotation lock now gives Niobe a bounded acquisition wait
  while Seraph and the other independent seats remain nonblocking. A
  240-second Seraph cycle can no longer turn every one-minute Niobe timer beat
  into `rotation_overlap`; all mutations still use the same exclusive lock.

- Bound fleet review evidence discovery to explicit card references and
  `evidence/work/<card_id>/` roots with deterministic time and file-count
  budgets, and suppress Seraph/elastic redispatch while a machine-readable
  dependency blocker remains unresolved. Re-eligibility returns only after the
  named dependency publishes shared work-root bytes or completes with a
  non-BLOCKED verdict, so temporary `do-not-claim` fences are no longer required
  for that failure mode (card 4cd4dd63 / PR662).

- Governed review placement and atomic claim authorization now consume one
  host-neutral candidate contract. Qualified Link, Mero, Seraph, and
  configured logical reviewers share every healthy, policy-compatible
  SKGateway capacity domain that satisfies the card's size bucket. Producer
  identities, unqualified or unavailable reviewers, exhausted capacity, and
  stale claim generations remain fail-closed. Card metadata retains only
  logical seats and size buckets, never a host, provider, or concrete model.
- Dreaming stopped for 19 days (2026-08-25 to 2026-09-13) and the stack read the
  silence as a quiet week. Three things were wrong at once. The "all LLM
  providers unreachable" path called `_save_state()`, which bumps `dream_count`
  and stamps `last_dream_at`, but never called `_record_dream()`, so a failure
  armed the 2h cooldown off a dream that never happened and left no dream-log
  entry. Separately, `_build_anchor_seeds_context` forwarded `self._agent_name`
  straight into skmemory's `match_blooms_for_feb`; when the daemon could not
  resolve an agent that value is `""`, which `get_agent_paths` rejects as an
  unregistered profile id, and the `ValueError` escaped `_build_prompt` and
  killed all 1864 scheduled runs before the LLM was ever called. A provider
  outage is now recorded to `dream-log.json` with its `skipped_reason` and
  leaves state untouched, so the next cycle retries immediately; anchor seeding
  passes `None` (skmemory's documented "resolve the active agent" value) and
  degrades to a blander dream instead of raising; and `dream-week-prep.sh`
  splits dreams from skipped cycles behind an ENGINE HEALTH block so the weekly
  reflection can no longer read an outage as steady state.

- The fleet rotation's worker roster was a literal tuple of one estate's five
  chi hosts, so on a second estate the live dispatcher exited immediately with
  `NOOP|noroc2027|host is outside the authorized chiap01-chiap03 worker fleet`.
  That was the last host gate refusing an activation the estate-portable
  authorization work had already granted. The roster is now estate
  configuration: an estate names its hosts once as `rotation_hosts` in its own
  record (`config/estate.json`, else the `cluster.json` already consulted for
  the operator and realm), and a host bootstrapping before that record has
  synced may state it through `SKFLEET_ROTATION_HOSTS`. Declaring nothing
  returns the chi fleet with the same members in the same ORDER, which is the
  guarantee that matters: card ownership is a hash of the card id modulo this
  tuple, so any change of contents or order moves every card and can hand two
  hosts the same one. Tests freeze both the default tuple and the owners it
  produces for a fixed set of card ids, and prove a second estate partitions
  only across its own hosts. A malformed roster (a repeated host, an empty
  entry, a name that is not a host name) now refuses the cycle rather than
  silently reshuffling ownership. The refusal message reports the fleet
  actually configured instead of the stale `chiap01-chiap03` literal, which had
  been wrong since the tuple grew to five hosts.

- The Niobe activation gate was hardcoded to one estate, so a second estate
  could not run it at all. On host noroc2027 it failed with
  `ActivationError: activation host is not chiap08`. Removed: the `chiap08`
  host literal, the `casey` operator literal, the single module-level
  `CARD_ID`, and the three-product `PRODUCTS` set. The operator, realm and
  product scope now come from the estate's own record in the synced tree
  (`config/estate.json`, else the `cluster.json` CapAuth already reads), and
  the host comes from the machine actually executing via
  `estate.local_host()`, never from a file and never from an environment
  variable. An activation minted for one host is therefore refused on
  another. `card_id` got stricter rather than looser: instead of equality
  with one shipped id it must name a card that exists in this estate and
  still hashes to the record's `card_revision`. That fence lived only in the
  two callers and could be skipped; `parse_activation` now owns it and
  requires `home`, so an unfenced parse is impossible. Nothing became a
  warning: a wrong host, a wrong operator, an expired record, a malformed
  card fence, a widened action set and a wrong live unit are all still
  refusals.

- `seat_cycle_entrypoint.load_control_plane()` now cross-checks the synced
  control record against an optional host-local lifecycle claim under
  `$XDG_CONFIG_HOME`. The election stays estate-wide exactly as
  `skcapstone.estate` argues it must; this claim can only ever refuse, never
  grant, and a machine may claim only itself. It is a second lock on the same
  door, so a record that reaches a machine by mis-sync or tampering cannot
  activate a host whose own operator never declared it.

- The Niobe rollback fence no longer compares against one literal that also
  required enabling `skfleet-niobe-shadow.timer`. A second estate whose
  truthful rollback is "disable the live timer, the bounded `skfleet-niobe`
  timer keeps running" was refused for naming a real fallback instead of that
  one. The fence is now behavioural and still exact: the rollback must
  disable the very unit the activation turns live. An empty rollback, a
  notify-only rollback and one that disables a different seat's timer are all
  still refused. The chi literal satisfies it unchanged, so **the
  `ROLLBACK_ACTION` migration deferred when that constant was removed is no
  longer required**: every activation record already on disk stays valid.

- A fresh estate can now be stood up without six hand-made files. Standing up
  the second estate (control host noroc2027) proved that nothing in the
  codebase creates the things every lifecycle seat requires, and nothing
  reports them missing, so the failure mode was a silent one: `fleet install
  --check` returned `ok=True` on an estate whose entire workflow layer was
  absent. `skcapstone coord bootstrap` now also creates
  `coordination/seat-control-plane.json` (without it all six seats refuse to
  run), `coordination/link-observations.json` (without it the Link seat
  returns `observation_feed_missing` forever), the bounded `skfleet-niobe`
  cycle units, and `SKFLEET_NODE` in the host-local `environment.d` (it was
  set only inside a systemd unit, so every interactive `skcapstone fleet`
  call failed with "no such node object"). Still create-or-skip: re-running
  never overwrites a decision the estate has already recorded.

- New `skcapstone.estate` module states the architectural split the bootstrap
  and the new checks obey. `~/.skcapstone` is ONE Syncthing folder shared by
  every node, so only estate-wide truth may live there; host-specific truth
  goes under `$XDG_CONFIG_HOME` / `$XDG_STATE_HOME` resolved from the
  environment, never a hardcoded path. No host name, estate name, or home
  directory is hardcoded anywhere in the new code.

- `load_seat_control_plane()` no longer hardcodes `chiap08`. It shipped a
  record that pinned all six seats to one estate's host and validated that
  literal, which meant the only estate it could ever describe was the one it
  was written on. The packaged file is now a template and the active host is
  resolved from the local machine. `active_host` deliberately stays in the
  SYNCED tree: it is an estate-wide election guaranteeing exactly one host
  dispatches, and a per-host answer would let two hosts both claim the seat.

- Eight new `skcapstone doctor` checks in a new `estate` category, each
  naming the exact fix: `seat-control-plane`, `skmail-helper`,
  `link-observation-feed`, `fleet-node-env`, `host-local-leak`,
  `sknoded-interval`, `seat-units` and `unit-entrypoints`. `host-local-leak`
  treats a host-local value found inside the synced tree as a defect in its
  own right, because that is the bug class that produces an estate where
  every node believes it is the control node. A question the host cannot
  answer comes back `unknown`, never a pass.

- `sknoded.service` shipped `--interval 300` against a 180s NotReady and 300s
  Dead threshold, so a perfectly healthy node read as Dead in the window
  between its own beats. It now beats every 60s, three beats before NotReady,
  and `doctor` fails any interval above `NOT_READY_AFTER_S / 3`.

- The six bounded lifecycle seat timers are now required by the `control`
  install profile and `skfleet-*` units resolve to the `core` backend, so
  `fleet install --check` stops reporting `ok=True` on an estate that has
  none of them and `fleet install` can actually lay them down.
  `scripts/install.sh` installs (but does not enable) the same six.

- Removed `skfleet-niobe-shadow.service` and its timer. Their `ExecStart`
  named `skcapstone.seat_shadow_entrypoint`, a module that is not on `main`
  and never has been, so the unit failed the instant it was enabled.
  Replaced by `skfleet-niobe.service` / `.timer`, which run the on-main
  `seat_cycle_entrypoint --seat niobe`: the bounded staging step Niobe never
  had, and the name the other five seats already use. KNOWN GAP left
  deliberately: `niobe_activation.ROLLBACK_ACTION` still validates a literal
  string naming the removed timer, and every activation record on disk
  carries it, so repointing it needs its own migration rather than a silent
  edit here. See docs/fleet/activation-runbook.md.

- Card `c5a81d4b`: reserve source-only logical-route cards for the Niobe
  builder queue and derive its sole offer host from public seat placement.

- The SKRSI fleet collector now measures `heartbeat.json`, the file the fleet's
  own phase derivation reads, instead of `node.json`. The metric was named
  heartbeat freshness while measuring the slower full self-report. Observed on
  the live estate: node-ollama's heartbeat was 24s old while its node.json was
  6m20s old, so the metric reported a healthy node as nearly six minutes stale.
  It now agrees exactly with `skcapstone fleet nodes`.

- Card `554d393b`: let bounded builder workers preserve each job's assigned
  `sk-s`, `sk-m`, `sk-l`, or `sk-xl` logical route through SKGateway without
  selecting a concrete provider backend or model on the host.

- Card `c5a81d5b`: preserve the job's `sk-s`, `sk-m`, `sk-l`, or `sk-xl`
  route through fleet launch so SKGateway, rather than a worker lane, selects
  the healthy qualified backend.

- SKRSI is activated for its first target on the nor estate:
  `scripts/skrsi/collect_fleet.py` emits fleet heartbeat-freshness
  observations into a host-local append-only outbox. SKRSI ships contracts and
  bounded components but deliberately no scheduler (its ARCHITECTURE.md states
  the target registry "does not own runtime activation"), so activation is the
  adopter's job; this is that job for one target. Observation only: it never
  approves, merges, deploys, or mutates an authority store. Metadata is
  allowlisted and every string is hashed, including the node name in the fence
  key, so no clear host name reaches the outbox while the numeric measurement
  stays readable.
- Card `1cfb52d3`: keep provider-neutral gateway route health during the final
  producer admission recheck so larger healthy routes can serve smaller cards.

- Card `733e74b0`: resolve manual and automatic fleet launches through the
  current SKGateway catalog and probe the exact logical dispatch route before
  worktree creation or claim.

- Card `2dea585b`: use current advertised SKGateway routes and shared capacity
  domains for bounded ordinary producer selection instead of treating unrelated
  long-lived Pi sessions as active gateway work.
- skmail records now stamp the sender's `from_fqid`, and `coord mail read` /
  `tail` show it. Two estates run the same agent NAMES: `jarvis@chef.skworld`
  on nor is a different being, with a different identity and operator, from
  Casey's jarvis on chi. The mailboxes are already separated structurally (a
  different Syncthing folder per estate, which is what actually keeps them
  apart), but a record carried only a bare `from: "jarvis"`, so a message
  quoted or read outside its own folder had nothing on it to disambiguate
  against. The key is always present and is `None` where the node has no
  identity file, so unqualified is explicit rather than indistinguishable from
  an older record. Additive: every legacy key keeps its name and meaning, and
  `scripts/fleet/skmail` reads by key name.

- Card `d2126814`: admit up to four concurrent nonterminal dispatch requests
  per builder node while preserving exact-request idempotency and terminal
  capacity release.

- Card `7f9751c7`: keep current available provider capacity eligible for Seraph
  while excluding only current throttled or unavailable capacity.

- Card `9012e178`: report the existing `do-not-claim` dispatcher exclusion in
  `coord gates` instead of incorrectly describing excluded cards as eligible.

- Card `d180fcf7`: discover healthy review routes from SKGateway model and
  capacity metadata, enforce size, policy, and reviewer independence, account
  occupancy per capacity domain, and persist typed route identity through
  launch receipts and worker runtime evidence.

- Card `f0e09b1d`: keep worker ownership projections intact until the wrapper
  performs the exact-generation claim release and terminal capacity cleanup.

- Card `3b881689`: align governed review diagnostics with Seraph's packaged
  two-seat target, preserve nonterminal partial findings, and reject producer
  self-review at the claim boundary.

- Card `3fa62ebd`: CAS-release an obsolete reviewer claim only after its findings and terminal-capacity evidence are published, while retaining custody on release failure.

- Card `e9fc91b4`: skip Niobe fanout reconciliation for cards without an exact request and matching receipt, avoiding false activation failures for unrelated and terminal cards.

- Card 5e7a3f11: retire an exact running reviewer generation when its source is explicitly superseded, while preserving its output and leaving current or newer claim generations untouched.

- `coord bootstrap` now creates `evidence/decisions/` explicitly, not only its
  `evidence/` parent. The decision log is where a discharged human gate is
  recorded, and leaving it absent meant the first writer had to `mkdir` it by
  hand, which is the manual step this command exists to remove.

- Card `35a61efb`: changed Seraph's hard-coded single review launch into a
  configurable batch bounded from one through eight, validated every exact
  recommendation, claim revision, launch receipt, active worker, source head,
  and producer identity independently. A failed launch is retryable only after
  its exact claim generation is released and CardStore confirms the card is
  currently claimable. The default remains `sk-codex-mid`.

- Seat dispatch now asks SKGateway for a SIZE instead of a provider. The tank
  and ATLAS role-dispatch path in `src/skcapstone/seat_cycle_entrypoint.py`
  copied the environment and then `env.update`d `SKFLEET_CODEX_MODEL_S/M/L/XL`
  to `sk-codex-mid`, so an operator's systemd drop-in setting those variables
  was silently defeated and every estate installing this fleet was pinned to one
  subscription provider. The new `resolve_size_class_models()` resolves each
  size class with operator configuration winning over the default, and the
  defaults are the generic capability buckets `sk-s`, `sk-m`, `sk-l`, `sk-xl`.
  The gateway picks a member by capability floor and trust zone, so an estate
  can run Claude, an OpenRouter free tier, NIM, or a local backend with no code
  change. `scripts/fleet/skfleet-rotate.py` gets the same neutral defaults for
  its per-size buckets (`_CODEX_LEVELS` is now `_SIZE_MODELS`), and its codex
  lane fallback model is configurable through `SKFLEET_CODEX_LANE_MODEL`
  instead of being a literal.

  A bucket with no qualifying member still fails closed at the gateway, and
  that is deliberate: nothing substitutes a smaller bucket, because a silent
  downgrade hides a real capability gap behind work that quietly got weaker.

  **Env var rename, with a deprecated alias.** `SKFLEET_MODEL_<size>` is the
  new, provider-neutral name. `SKFLEET_CODEX_MODEL_<size>` keeps working and is
  read second, so a live estate configured through the old name keeps its exact
  behaviour across the upgrade; both names are written into the dispatch child
  environment so an older deployed rotation script still receives the value. An
  empty or whitespace value counts as unset in both spellings, so a blank
  `Environment=` line cannot blank a bucket. The deprecated name will be
  dropped once no estate sets it.

- The tank and ATLAS launch verifier accepted a receipt only when its model was
  exactly `sk-codex-mid`. The launcher has emitted the job's logical route
  (`sk-s`, `sk-m`, `sk-l`, `sk-xl`) since card `c5a81d5b`, so no real launch
  receipt could ever match and every one was counted invalid; only a test
  fixture feeding the literal back hid it. `verify_role_dispatch` now accepts
  exactly the buckets the dispatch asked for, which keeps the gate real (an
  unrequested model is still an invalid receipt) without naming a provider.

- `scripts/fleet/skfleet-rotate.py` no longer compares hostnames against the
  literal `chiap08` to decide who publishes shared reconciliation output. The
  three sites (the full lifecycle reassessment report, automatic parent
  closeout, and finished review claim release) now read one documented
  `AUTHORITY_HOST`. The role is single-writer by design because concurrent
  publishers race over the same Syncthing-backed files, and on a Syncthing
  folder that produces conflict copies rather than content; which host holds it
  is estate configuration, not a property of the code.

  It is declared and resolved exactly like the rotation roster added in #639,
  deliberately so, rather than as a second near-identical mechanism:
  `estate.estate_authority_host()` reads an `authority_host` key from
  `config/estate.json`, then `cluster.json`, then `/etc/skcapstone/cluster.json`
  (the same documents `load_estate_profile()` and `estate_rotation_hosts()`
  consult), and `_resolve_authority_host()` takes `SKFLEET_AUTHORITY_HOST`
  first for a host bootstrapping before its record has synced, then the estate
  record, then the historic default. A declared value that is malformed fails
  closed with a `BLOCKED|` line instead of silently electing no publisher and
  letting the shared report go stale with nothing to say so. The default stays
  `chiap08`, the chi estate's publisher, so live behaviour is unchanged where
  nothing is declared.

- Card `bf7317af`: filter fleet worker mail recipients through configured,
  case-insensitive exclusions and prohibit implicit all-recipient broadcasts.

- Card `3fd609ed`: serialize ZIOWK01 builder selection, durable claim, workspace
  preparation, and launch so competing dispatchers cannot consume an attempt
  before claim durability or leave a partial worker after failure.

- Card `2ebebda8`: admit governed reviews to bounded elastic Codex fanout while
  preserving exact source, producer, reviewer identity, claim generation,
  capacity, verdict, and retry-safe release fencing.
### Fixed

- `scripts/telegram-catchup-all.sh` no longer loses most of its config. The
  per-group import ran inside a `while read ... done < "$CONFIG"` loop and
  inherited `telegram.yaml` as its stdin, so an unauthorized Telethon session
  prompting for a phone number consumed the rest of the config and the loop
  exited early. Every daily run reported "Success: 0 Failed: 2 Skipped: 0":
  22 groups configured, 2 attempted, 19 silently dropped and never named in
  any log, including `one client project group`. Redirecting stdin from
  `/dev/null` makes a prompting CLI fail fast on its own group and lets the
  loop walk the whole config. Verified: 21 attempted, 1 skipped (disabled).


- Card `b7f31a22`: prevent a dispatched fleet worker from re-claiming its
  already-owned card and invalidating the launch receipt's claim revision.

- Card `b7f31a20`: publish fresh Link observations for fully governed PRs even
  when unrelated legacy PRs still lack lineage, while keeping every incomplete
  PR out of dispatch and recording a hashed omission summary in the feed.

- Card `ac4e80f5`: validate repository, named base ref, and exact base revision
  across CLI, MCP, SDK, Link review materialization, and fleet preclaim. Legacy
  SHA bindings require an explicit named ref, and workers fetch and verify the
  exact detached revision before claiming work.

- Card `7f3a9c21`: refresh Link's mediated multi-repository lineage input,
  activate bounded Seraph, Tank, and ATLAS dispatch, raise Niobe to three
  Codex workers with alternate lanes disabled, preserve source-head reviewer
  independence, and record atomic dispatcher overlap as a truthful no-op.

- Card `5ae93ae0`: require every governed Seraph review card to carry its
  immutable source-card and head-revision binding before scheduler admission.

- Card `2e0772ba`: package the fleet launcher's complete adjacent runtime
  closure, including SKMail and worktree helpers, so live Seraph dispatch does
  not depend on stale host-local files.

- Card `7c4f1a2b`: resolve Seraph's dispatcher beside the active SKCapstone
  interpreter and fail closed when the wheel-owned launcher is missing.

- Card `72240d71`: package the fleet rotation launcher in the SKCapstone wheel,
  point recurring fleet units at that wheel-owned executable, and isolate the
  CI libfuse refresh from unrelated third-party apt indexes.

- Card `f398a4af`: emit one typed Seraph no-op receipt when a nonempty live
  selection is fully suppressed before launch, while preserving candidate
  diagnostics, admission controls, and exact-one receipt validation.

- Card `8daa0877`: accept typed Seraph launch and no-op receipts from either
  stdout or stderr while preserving duplicate receipt rejection.

- Card `d2771026`: preserve executable startup evidence after the Pi Node
  process replaces its command line with its process title, while retaining
  exact descendant, interpreter, shebang, title, and fleet identity checks.

- Card `20a637fe`: route every Jarvis emergency lifecycle operation through one
  signed, exact-action Casey-direction gateway with fail-closed integration
  coverage.

- Card `c6a5ce66`: preserve the invoked virtualenv interpreter directory when
  resolving the adjacent SKMail executable under a restricted service PATH.

- Card `a9f40c21`: resolve worker SKMail beside the active interpreter,
  require one startup hello and read-only direct-plus-all mailbox poll before
  work, and distinguish fast provider exits from missing executable evidence.

- Card `cf9ccb43`: reject oversized unclaimed cards before dispatch with a
  deterministic two-to-five-leaf recommendation. Each leaf carries a concrete,
  non-overlapping deliverable, acceptance criteria, verification scope, and
  focused gate. A hash-bound parent composition contract proves complete
  coverage, while unsliceable cards fail closed without placeholder work.
  Active and review custody remains advisory, checkout identity is required,
  and dependencies are added only where required. The composition digest binds
  every per-leaf assignment, and reruns suppress a successor only when its
  canonical content and digest match exactly.

- Card `44ad0d49`: add bounded elastic independent-review admission with
  source-head deduplication, reviewer independence, and physical-capacity
  limits.

- Card `20a637fe`: activate source-backed Link, Mero, Seraph, Niobe, Tank,
  and ATLAS lifecycle profiles on chiap08 with `sk-codex-mid` defaults,
  startup SKMail hello, direct and all-mail polling, bounded beats, and safe
  one-shot retirement. Jarvis is excluded from recurring lifecycle work while
  retaining Casey-directed emergency tools.

- Card `ca738f5c`: route Link and Mero lifecycle fan-out requests through the
  production Niobe dispatcher with role and card-scope intersection,
  atomic cross-card source-head reservation, verified runtime-seat authority,
  exact claim and launch receipts, and request plus claim-generation-bound
  recovery receipts.
  Recovery now retains occupancy until the exact request, card, owner, claim
  revision, session, and systemd unit tuple is terminal; card-level liveness
  cannot authorize a duplicate retry.
  Also allow the shared SKRSI handoff ledger to wait through bounded transient
  SQLite writer contention instead of failing concurrent fan-out admission.

- Cards `2e6bb78e` and `30c6909d`: add role-bounded lifecycle-seat fan-out
  allocation with source-head deduplication, the `sk-codex-mid` child default,
  and explicit exclusion of Jarvis from recurring lifecycle scheduling.

- Card `be4e7d37`: make governed review authoring fail fast, keep consumer
  review metadata out of consumer outcomes, require terminal review verdicts
  and the complete successful required-CI link set for both `[REVIEW]` and
  `[REREVIEW]`, and validate Seraph launch receipts against the exact reviewer
  claim identity. Add `coord gates` parity and bounded POOL_V2 review
  diagnostics, preserve ordinary `[REPAIR]` authoring, and serialize concurrent
  SQLite handoff initialization across Python runtimes.

- Card `2ea03ff7`: publish terminal worker capacity only for an exact
  claim generation after child-process and cgroup reconciliation. Claim
  release and snapshot invalidation now share one CardStore fence; failures
  retain occupied capacity. Malformed reports remain unchanged, sibling
  occupancy is preserved, and a real next coordination claim can use the
  managed launch path immediately. Source work whose exact credential-free
  remote ref cannot be reconstructed is rejected before workspace creation or
  claim.

- Card `2d2a6d4d`: define SKRSI as SK Recursive SELF Improvement, with
  SELF meaning Systematic Evaluation, Learning, and Feedback, and link the
  canonical standalone project documentation.

- Card `c80e3512`: consume first-wave SKRSI handoff contracts through a
  card-authorized metadata runtime and CLI. Bound admission, deadlines and safe
  retry; retain immutable recovery receipts and fence replay by source identity.

- Cut pull-request CI duplication by running the full deterministic suite once
  on Python 3.12 and a packaging, import, schema, and changed-test compatibility
  lane on Python 3.11. Main, weekly, and release calls retain the complete
  advertised Python 3.10 through 3.14 matrix, with auditable documentation-only
  classification, immutable cache inputs, exact sibling revision fences, and
  cancellation of superseded pull-request runs (`9c71f24a`).

- **Card `1b84d7f4`: Cursor Agent YOLO default.** Added `SK_CURSOR_YOLO`
  (default on) so the SK agent picker launches Cursor Agent CLI (`agent` /
  `cursor-agent`) with `--yolo`, plus doctor harness checks and docs aligned
  with Codex/Claude/OpenCode YOLO wiring. Also realigned
  `tests/test_dashboard_assistant.py` to the scoped read-only skdashboard
  assistant contract so CI stays green against current sibling main.

- **Card `83b048fc`: worktree sequencer hygiene.** Added
  `scripts/fleet/worktree-hygiene.py` plus a worker-wrapper preflight: stale
  cherry-pick, rebase, or merge state is named, auto-cleared when the tree is
  clean, and never cleared when the tree is dirty.

- **Card `3c9aa03f`: review freshness gate.** Added
  `scripts/fleet/review-freshness-gate.py` plus review guidance: independent
  PASS requires the reviewed head to contain current main and every check
  green on that exact head. No PASS on stale heads.

- **Card `963cab65`: open-PR freshness scan.** Added `scripts/fleet/pr-freshness.py`
  reporting OPEN pull requests whose head no longer contains current main
  (BEHIND/DIRTY), across the fleet repos, exiting nonzero when a refresh is
  needed. Read-only, no auto-merge.

- **Card `c6eeed44`: prevent overlapping Link and Mero recurring cycles.**
  Added per-seat nonblocking guards with immutable cycle receipts and exact Linux
  boot and process-generation evidence for crash recovery. Overlaps now record
  honest no-ops, while old timestamps and quiet output never imply abandonment.

- **Three more sites named a per-host artifact's path by convention.**
  `skfleet-niobe-live.service` passed `--dispatcher %h/.skenv/bin/skfleet-rotate.py`
  and `seat_cycle_entrypoint.py` derived the dispatcher twice as
  `Path(sys.executable).parent / "skfleet-rotate.py"`. Both resolve to the
  copy pip leaves in `~/.skenv/bin`, not the copy the rollout deploys to
  `~/.local/bin` that the units actually execute. The failure mode was worse
  than a missing file: the wrong path exists, so the `is_file()` guard passed
  and a stale dispatcher would have run silently instead of failing closed.
  All three now resolve through `deployment_manifest.deployed_artifact_path()`,
  and a regression guard fails the build on a fourth.

- **`skcapstone fleet node drift --fleet` reports nodes that disagree with each
  other.** Per-node drift detection structurally cannot catch a uniformly stale
  fleet: every expected value a node compares against is read from that node's
  own checkout, so five hosts on the wrong commit agree with themselves
  perfectly. The readiness gate now publishes `installed_git_sha` in the verdict
  it already writes every 15 minutes to the shared fleet tree, and the new check
  reads those verdicts, reporting any node outside the plurality as
  `fleet:installed_git_sha`. Existing `Drift` records, so `--json` and `--strict`
  work unchanged. Not built on `rollout_history`, which this fleet's deployments
  bypass and which was measured an hour stale. Opt-in, because during a staged
  rollout nodes are supposed to disagree.

All notable changes to **skcapstone** are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Added

- **Card 6ba25aa4: record SKDASH-AUTH-IDENTITY-01R independent review verdict.**
  Independent review of SKDashboard PR143 exact head f407bed: verified
  fail-closed multi-principal authorization (unknown, expired, duplicate, and
  mismatched principals all denied), confirmed DCE38 remains the fixed service
  signer, and verified per-subject owner revision selection. Full test suite
  724 passed; ruff clean. Verdict PASS recorded as an append-only evidence
  link, with SHA256-hashed review report, on the shared CardStore.

### Fixed

- Card `1f1a9e21`: Link now validates and durably inherits credential-free
  repository and base-ref bindings onto canonical Seraph review cards before
  launch authorization. Unsafe, missing, conflicting, or drifted bindings fail
  closed, while concurrent and replayed reconciliation remains single-card and
  idempotent.

- Card `7ad5f0c1`: lane admission now uses an explicit bounded endpoint timeout
  above measured gateway health latency, without weakening fail-closed checks.

- Card `a6f04d31`: isolated Seraph's single review slot from chiap08's two
  ordinary Codex slots, retained the three-worker physical ceiling, and added
  truthful no-work versus no-capacity receipts without overwriting generic
  fleet liveness. Complete canonical review cards now enter POOL_V2 only in a
  matching Seraph seat cycle, with their governed admission included in the
  final preclaim fingerprint and generic workers still excluded. A portable
  subprocess integration test now creates review work through Link's production
  reconciler and proves generic exclusion, one real Seraph claim and active
  launch receipt, and duplicate-free replay through the actual selector. Its
  hermetic loopback gateway supplies real health, capacity, and revision-aligned
  lane evidence in hosted CI without bypassing production lane admission.

- Card `5e2a9f10`: added bounded Seraph review dispatch, active-host seat
  placement, a Seraph-only selector filter, and one-launch-per-cycle service
  and timer templates while preserving Link recommendation and claim fencing.

- Card `c1a1c003`: atomic task creation resolves identity in the canonical
  `SKAGENT`, `SKCAPSTONE_AGENT`, `SKMEMORY_AGENT`, `SK_DEFAULT_AGENT`, then
  sole-installed-agent order and requires the published SKCoord atomic
  create-and-claim contract.

- Card `4f7e2c91`: Link now reconciles exact source-card and head review work
  into one deterministic governed backlog card and reports it launchable only
  after the fleet reviewer-assignment preflight accepts the same card.

- Card `2bb61659`: agent guidance and fleet Pi runtime checks now require all
  coordination mutations to use `skcapstone coord`; direct CardStore JSONL
  writes are prohibited and the durable broker boundary is tracked separately.

- Card `f0ba44f4`: Link now emits bounded, exact-head review-work
  recommendations from signed incomplete-lineage evidence while merge
  recommendations remain fail-closed.

- Card `35009333`: Mero now verifies lifecycle category preservation from
  CardStore classification through review assignment, preclaim, launch,
  completion, and release, while keeping all non-review false states closed.

- Cards `ca3ad02b`, `31f0642f`, and `1fea841f`: restored the Link observation
  producer and Niobe live entrypoint, with review lineage bound to the exact
  repository, pull request number, and head commit.

- Card `48db6272`: restored the released Link and Mero seat-cycle entrypoint,
  observation feed, SKMail helper, service units, and focused runtime tests.

- Cards `c106a2a6` and `d12b93ef`: POOL_V2 now supplies every dispatch row
  from one bounded admission snapshot, and governed review work reaches an
  exact distinct reviewer only after final drift and lane-health checks.

- Fleet runtime repair: selector claimability, worker startup evidence,
  heartbeat cleanup, watchdog fencing, and truthful Pi-only monitoring.

- Card `d9bfecc4`: `worker_watchdog.classify_worker` defaults above measured
  cross-host Syncthing p95 (292.336s), returns `transport-stale` vs
  `worker-stale`, and treats beat absence with an active unit as a
  non-releasable `telemetry-fault`.

- `skfleet-working` ignores non-ephemeral seat agents when scanning for STALE PROJECTION ghosts; only `...-<card>` worker names qualify.

- Fleet worker exit now idles the ephemeral agent projection after
  `release-claim` (wrapper finally/SIGTERM and rotate stop traps). Killed
  workers no longer linger as active agent projections after the unit dies.

### Added

- Card `5a71c2df`: added read-only SKRSI estate adapters for bounded lifecycle
  metrics, authority-fenced fleet fan-out, complete notification-only handoff
  contracts, and one independent Link and Seraph review launch per source head.

- Card `5a71c2de`: added a proposal-only SKRSI experiment controller with
  revision-fenced transitions, bounded budgets, replay safety, and recovery
  proposals that cannot actuate changes.

- Card `5a71c2dd`: added deterministic SKRSI cohort and quality evaluation
  with bounded evidence-backed scoring and fail-closed input validation.

- Card `5a71c2dc`: added bounded, restart-safe SKRSI metadata collection with
  hash-only dead-letter evidence, deterministic replay, and OTel-compatible
  freshness and quality measurements.

- Card `5a71c2db`: added metadata-only SKRSI target revisions, canonical
  hash-bound architecture records, redaction and fail-closed validation, and
  an append-only idempotent outbox with retention and acknowledgement cursors.

- Card `c4a2ab8f`: conservative long-runner liveness classification preserves
  quiet tool waits and drives assistance, reconciliation, metrics, and safe
  retirement through one decision cycle. Retirement receipts bind exact host,
  unit, process tree, cgroup, claim generation, beat, and workspace custody;
  concurrent SQLite writers wait safely instead of losing lifecycle evidence.

- Daily `coord-maintain` scheduler job (`config/jobs.d/coord-maintain.yaml`) and
  `coord maintain --lock-days` wiring for stale coordination lock prune. Cards
  b0a0d004 / b0a0d005.

### Changed

- Worker briefs now require SKMail checks at startup, before major phases, and
  at least every five minutes during long-running work. Replies are processed
  before acknowledgement; unanswered mail is never treated as approval.

- `coord status` hides idle/stale agent projections by default
  (`--include-idle-agents`); `coord board` / `briefing` accept `--include-done`.
  Maintain default `--done-days` is 7. Cards b0a0d003 / b0a0d001.

- `fleet_beat.validate_beat_owner` is now an alias of the single shared
  `heartbeat.validate_agent_name` allowlist (card 77d62d85): one
  implementation for heartbeat and beat writers, reject-never-sanitize
  semantics unchanged. `heartbeat.py` carries the deprecation-on-parity
  note: once Worker Beat Protocol Cards B and D are live, it is deprecated
  for worker-liveness use in favor of `fleet_beat`.


### Added

- `SK_CURSOR_YOLO` (card `1b84d7f4`): SK agent picker wraps Cursor Agent CLI
  (`agent` / `cursor-agent`) with `--yolo` by default; doctor reports
  `harness:yolo:agent`; docs cover the env var next to Codex/Claude/OpenCode.
- `fleet_beat` module (card ad0c3bfd / A of the Worker Beat Protocol): beat
  writer with atomic temp+rename, beat reader with malformed-file tolerance,
  and a pure `classify()` function returning LIVE/STALLED/BLOCKED/DEAD/
  NEVER_STARTED/UNKNOWN with the evidence class used. Invariant: no lease
  state is derived from beat evidence alone. Shadow alert TTL 900s,
  actuation floor 3600s (measured Syncthing p95 292s). Shared allowlist
  validation with heartbeat.py. 20 tests including agent-beat with disposition vocabulary and skmail emission for non-RUNNING states (Card C).
- `skmail send` self-healing (card 4a3d1119): when a recurring cross-host
  writer appends foreign records straight into another writer's mailbox
  (blocking all canonical appends for that writer, observed twice on
  2026-09-04), the send path now quarantines those records losslessly into
  their canonical `<from>@<host>.jsonl` files and retries the append exactly
  once. Unparseable lines are never deleted; contaminated destinations and
  partial records still fail closed.
### Added

- Wrapper beat loop in the worker launch command (card e03755ba / B of
  the Worker Beat Protocol). Every launched worker now runs a background
  beat loop that writes liveness state to
  `~/.skcapstone/fleet/beats/<worker>.json` every
  `SKFLEET_BEAT_INTERVAL` seconds (default 600). The beat carries owner,
  card_id, claim_revision, emitter=wrapper, disposition=RUNNING, beat_at,
  and elapsed_s. Killed on every exit path (HUP/INT/TERM/EXIT/normal).
  A failing beat never fails the worker (`|| true` on every write).
  Tunable via env without redeploy.



### Fixed

- Review handoff authorization and launch receipt attribution now use the
  actual worker/reviewer identity instead of hardcoded `actor="jarvis"`.
  This preserves worker identity in claim and completion events so Joules
  and evidence are credited to the worker that did the work (card 4c9d7a12).
- Heartbeat agent names are validated against a strict `[a-z0-9-]` allowlist
  at model construction and beacon initialization. Names containing path
  separators, `..`, spaces, or other special characters are rejected, never
  silently rewritten. The malformed file already in the heartbeats directory
  (`casimir-andrew-junior: house of kobeszko.json`) is this validation gap
  made visible. Shared `validate_agent_name()` helper is importable by any
  future beat writer (card 34006183 / F of the Worker Beat Protocol).



### Fixed

- **Card 0e010300: let the fleet bootstrap its own lane admission.** Lane
  admission required each capacity domain's SKGateway `lastCheck` to be within
  the 120 second snapshot bound, which reused a snapshot expiry bound as a
  backend observation bound. SKGateway derives health rows only from proxied
  request outcomes, so that made a lane admissible only during the two minutes
  after somebody else sent traffic to that exact domain, and the fleet could
  neither start nor restart itself. Measured against the live dispatch gateway,
  up 8 hours with `codex` reading `status=up observed=true`, all four lanes
  resolved to `(False, "unknown")`. The documented three conditions (observed
  `up` or `degraded`, not quarantined, positive queue capacity) are now the
  whole contract. Unobserved, malformed, and future `lastCheck` values still
  fail closed, and snapshot freshness is still enforced. The post-restart
  bootstrap (one warm-up request per capacity domain) is documented in
  `docs/fleet/lane-admission-health.md`.

- **Card 46c6526d: fail closed before fleet lane claims.** Fleet selection and
  the immediate preclaim gate consume a fresh snapshot that the selector creates
  by fetching SKGateway health and queue state once in the same cycle. The
  atomically sealed evidence binds endpoint, capacity domains, exact model, and
  the Git revision of the active gateway process. An unhealthy or incomplete
  lane remains unclaimed without suppressing independently healthy lanes.

- **Card ea0bc9e1: bind automatic review closeout to exact generations.** A
  completed review closes only the unchanged producer generation it names;
  later source or review mutations invalidate the old join. Chiap08 is the
  sole closer, and an exact deterministic join remains retryable after a
  transient completion failure.

- **Card 244c215a: restore coordination hub truth.** Fleet digest ignores valid
  JSONL values that are not event objects, and review launch receipts consume a
  deterministic recommendation only for the card's live claim generation.

- **Card db74500f: preserve fleet lifecycle and projection truth.** Fleet
  rotation keeps process-backed quiet workers live, consumes refreshed folded
  review metadata when selecting independent reviewers, and reports stale agent
  projections without presenting them as current ownership.

- Card 4bd61c62 reports empty fleet selections as empty pool, foreign hash
  partition, zero target, no compatible lane, or bounded selection race evidence
  instead of falsely claiming that dependency-clear work does not exist.

### Added

- **`coord mail` and `coord bootstrap`: skmail packaged, and the skeleton made
  repeatable.** skmail was a 180-line bash script that existed on one machine,
  which is why a node could have 5,141 tasks and 5,806 cards but zero mailboxes.
  The on-disk format is unchanged and byte-compatible (`skmail.d/<agent>@<host>.jsonl`,
  one writer per host), verified by reading a live production mailbox. That
  filename rule is load-bearing: a single shared `skmail.jsonl` produced a real
  sync-conflict on 2026-08-25 that silently swallowed a message, and `flock` does
  not help because the conflict is between hosts. Mailboxes are deliberately
  per-estate and never merge. `coord bootstrap` creates the coordination skeleton
  idempotently, because nothing in `coordination.py` ever created those
  directories.
- **`defaults/.stignore`: 29 rules rolled in from the chi fleet's deployed
  ruleset.** Two are load-bearing rather than tidiness: `index.db-wal`/`-shm`
  (syncing a live SQLite WAL corrupts the database) and `*seckey*`/`*.sec.*`
  (private key material must never leave a node). chi's twelve `/agents/<name>`
  prune rules were deliberately excluded: pruning an agent is per-estate policy,
  not a fleet-wide default.
- **Card ff5336c4: bound five-minute reassessment evidence.** Every fleet host
  assesses before existing actions, only chiap08 writes the capped shared full
  report, and other hosts emit compact summaries through existing actions.log.

- **Card 8fa7d8eb: decompose the Mero blocker census and keep its gate.**
  The 1027-line census module and 669-line test module of card 2516480b are
  split, behavior preserved, into focused files each under 500 lines, with
  the census test fixtures now pinning their event timestamps so the suite
  no longer fails whenever the wall clock passes a fixture instant. Every
  public name of the old module is re-exported unchanged.

- **Card 369ca2f8: report canonical shadow scheduler truth.** Fleet rotation
  emits one exclusive primary reason per card plus diagnostic facets, verifies
  exact parity with the legacy selector, and fails open to legacy selection if
  shadow reporting cannot be produced.

- **Card 43c88f26: compose governed seat runtime handoffs.** Link records a
  distinct-reviewer recommendation bound to fresh card state, Jarvis alone
  authorizes and records the exact claim-and-launch handoff in fleet rotation,
  and Mero records read-only worker observations without changing lifecycle or
  ownership. Card and same-card process drift fail closed. Non-review selection
  and dry-run behavior remain unchanged. A source-backed service drop-in uses
  the existing SKCapstone environment without changing the timer schedule.

- **Card 4274eef2: enforce fleet seat boundaries.** Link emits bounded,
  revision-fenced reviewer recommendations, Jarvis remains the only fleet
  mutation principal, and Mero observes and alerts without mutation authority.
  Missing revisions, blank reviewers, stale process state, and replay attempts
  fail closed.

- **Card ff9b46b4: bound Link merge authority.** A source-only, fail-closed
  evaluator requires a mergeable exact head, zero failed checks, a distinct
  author's independent PASS, resolved lineage, non-Link authorship, and a
  non-sensitive category. Denials produce deterministic evidence for Chef and
  no merge or deployment actuator is exposed.

- **Card c90e1c78: open provisional outcomes for independent review.** Fleet
  rotation now creates one governed review card when an open card records a
  leading `PASS_FOR_*` or `PASS_READY_*` verdict. Stable outcome-generation IDs
  make concurrent five-host sweeps converge, existing live review successors
  suppress creation, and a persisted SKCoord governor refusal prevents blind
  retries for the unchanged verdict.

- A sweep that returns cards whose recorded blocker has since completed. A worker
  records why it stopped inside its verdict, as `blocked_on=card
  referent=card:c818148b`. That is a real blocking relationship, but it lives as
  prose in an evidence link rather than as a dependency edge, so nothing on the
  board watches it, and when the cited card completes the card it was blocking
  stays blocked. Measured 2026-08-28 on the live board: of the 14 cards most often
  cited as blockers, 7 were already DONE, and 12 open cards were waiting on
  nothing at all. A card is returned once per verdict, not once per run, because
  labelling does not erase the verdict and a timer would otherwise relabel the
  same cards forever and reset their backoff on every pass. A new refusal recorded
  after the label makes the card eligible again. Reports by default; `--go`
  labels.


### Fixed

- **Card 0747c8eb: release orphaned authoritative claims.** The supported
  revision-fenced release command now uses the CardStore claim as authority
  when a stale compatibility agent projection has already dropped the task,
  then reconciles that projection. Exact replay remains idempotent and stale
  owner or revision attempts fail closed.

- **Card 3b227de2: isolate fleet workers from the rotation oneshot cgroup.** New
  workers launch as collected transient user services while slot counting and
  liveness continue to include migration-era tmux workers. Refreshed onto main
  by card 280e3c16.

- **Card fc2d87bf: prevent resurrection of voided cards.** Void now verifies
  that archival reached both legacy and CardStore projections before returning,
  and an append-only repair tool re-archives historical move-after-void cards
  without changing their original writer, timestamp, or reason.

- **Card 168d5a4f: fence fleet claim release by exact generation.** The fast
  reaper now accepts exactly one strict launcher record for the current card,
  fleet owner and explicit claim revision. Missing revisions, malformed or
  duplicate launch records, and mismatched generations fail closed. The
  `coord release-claim` mutation now requires the caller's expected revision
  and checks it while the board and card locks are held, so a newer claim held
  by the same deterministic fleet owner cannot be released by an older worker.

- The `blocked_on=card` contradiction rule now recognises the short criterion
  spelling. A criterion is named as `criterion=ac:2` but also bare as `ac=2` or
  `|ac:2|` inside a pipe-delimited verdict, and matching only the long form let
  27% of card refusals through unexplained. Measured 2026-08-28 on the live board:
  of 52 `blocked_on=card` verdicts, 31 used the long spelling and 14 the short
  one. The remaining 7 name no criterion at all and were already refused by the
  referent rule, since `ac:1` is not a card id.

- `coord link` now refuses a `blocked_on=card` verdict that names a criterion but
  not the contradiction. The rule is narrow: it applies only when `criterion=` is
  present, which is the tell that the refusal concerns a criterion rather than
  another card. `blocked_on=card referent=inc-0e190b2f` names a different card,
  is self-explanatory, and is unaffected, as are `dependency`, `human` and
  `capability`. Measured 2026-08-28: of 16 open cards refused with
  `blocked_on=card`, 13 recorded only a pointer such as
  `referent=card:95e192fd criterion=ac:5` written on card `95e192fd` itself, so
  the card named itself as its own blocker. None could be amended without
  inventing a diagnosis. The 3 that stated a contradiction were actionable at
  once and two were repaired the same hour.
- `coord complete` now refuses to complete a REVIEW card that has recorded no
  verdict. A review exists to produce a judgement, and completing one silently
  marks its parent as reviewed while leaving no record of what was found, which
  reads as approval. Measured 2026-08-28: of 317 completed review cards, 39 had
  recorded nothing at all. `a93fd881` had exactly three structural events, claim,
  claim, complete, and zero evidence rows. Part of that 39 is an ordering race
  rather than permanent silence: `a93fd881` was observed reading
  complete-with-no-verdict and then `PASS` a minute later, because the worker
  completed first and recorded second. Requiring the verdict first removes that
  window. Any verdict satisfies the rule, including BLOCKED; it requires that one
  exists, it does not judge it.


- `coord link` now refuses a BLOCKED verdict that does not record `blocked_on`
  with a category (dependency, card, human, capability) AND the exact thing it
  refers to. Measured on the live board 2026-08-27: of 39 open cards whose latest
  outcome was BLOCKED, 18 were the literal word and 20 more named no `blocked_on`
  at all, so that pool could not drain. Only outcome-shaped keys with a value
  beginning BLOCKED are validated; PASS verdicts and pr/commit/artifact links are
  untouched. Shape is deliberately tolerant: JSON, prose and key=value all pass.
  A referent for `dependency` or `card` must now be an actual card id: a claim
  that another card is in the way is only checkable if that card is named.
  `blocked_on=card referent=ac:1` is refused, because `ac:1` is an acceptance
  criterion and no query returns it. `human` and `capability` keep free-form
  referents, since an approval name has no id and demanding one would push
  workers back toward recording nothing at all.
- `validate_task_id` now accepts ITIL-prefixed card IDs (`inc-`, `prb-`, `chg-`).
  The hex-only pattern rejected all 314 such cards in the live store, so
  `coord release-claim` could not release a claim on an incident, problem or
  change card at all.
- `coord void` now refuses an already-completed card instead of appending an
  event the fold discards while reporting success. `CardStore.fold` has no
  handler for the `void` action at all, so voiding is expressed by archival and
  degrades to a no-op on a card that has already completed. `--force-terminal`
  records an audit-only void and states plainly that the card still folds to done.

### Added

- **Card 2ff077b8: report leaf-eligible coordination work.** `coord status`
  now distinguishes unowned, dependency-complete leaf work from the broader
  open count. Human gates, parent and sprint containers, superseded cards,
  do-not-claim cards, and malformed records are excluded, while review work
  that needs a reviewer identity is reported separately. The same summary is
  available through the coordination MCP status response.

- **Headless out-of-band alerting for daemon-down / agent-dark.** The daemon
  watchdog now fires an alert through a configurable non-desktop channel
  (`SKCAPSTONE_ALERT_WEBHOOK` for a generic webhook POST, or
  `SKCAPSTONE_HEADLESS_ALERT` to shell out to `sk-alert`) when a component
  goes dark (crashed thread or missed heartbeat) or the watchdog exhausts its
  restart budget and gives up. Opt-in: with neither channel configured this
  is a no-op, and dedup keys stop per-tick spam while a component stays dark.

- **Coord a88bfb18: `skcapstone journal summary --week`.** Weekly LLM-generated
  recap of journal entries — gathers the last N days (7 by default) and
  produces a concise summary of themes, notable moments, and emotional arc.

- **Coord 020dcfb0: record `notification`-tagged memories on send.** Every
  desktop notification dispatch now records a matching `notification`-tagged
  memory, so `skcapstone notifications` can show real history instead of an
  always-empty feed.

### Changed

- **Card 0146e817: require `skcoord>=0.1.44` for CardStore path and core
  guards.** Coordination commands now reject a `coordination/` subdirectory as
  the shared home and reject describe, link, or acceptance-criteria mutations
  when the target has no foldable immutable core. CLI and MCP callers receive
  explicit errors, and no orphan overlay or CardStore event is written.

- **Card e1d24370: add a byte-reproducible package build procedure.** The
  task-owned entry point derives a fixed source epoch and exact setuptools-scm
  version from a clean commit, then normalizes source-archive metadata so
  differently timed builds produce identical wheel and sdist bytes. It uses only
  existing build requirements and adds no runtime dependency.

- **Card db5ce143: require `skcoord>=0.1.39` for acceptance-criteria parity.**
  The released SKCoord fold now presents the latest append-only criteria amendment
  through the default CardStore lane and every supported rollback selector (`1`,
  `dual`, `0`, `off`, `false`, and `no`). Malformed fold state fails closed instead
  of presenting stale immutable birth criteria, and the registry contract gate pins
  the exact qualifying SKCoord wheel before any source overlay.

- The operator-plane standard and migration plan are marked RATIFIED. They had
  stayed `Status: PROPOSED` while the board card said "doing" and commit messages
  already called the standard ratified: three sources disagreeing about whether the
  design was settled, right as Phase 2 began building on it. P0 through P3 are
  implemented and merged; the HTTP surface ships gated OFF (`SKOPERATOR_HTTP`
  unset), so nothing in either document has yet changed a running service.

### Removed

- **`run_ansible_playbook` MCP tool.** An audit under card `e51a3e7e` found
  `ansible_tools.py` ran `ansible-playbook <path> -i <inventory>` as a raw
  subprocess with no freeze check, no capauth check, no ITIL requirement, no
  policy classification, and no allowlist: any agent session holding the MCP
  surface could run any playbook against any inventory, live. A follow-up
  search across every repo, all 14 Claude Code transcripts mentioning the
  tool name, every coordination card, and every agent's memory, journal and
  logs for the `ansible-run` memory tag found zero live-run consumers, zero
  check-mode consumers, zero successful runs ever, and no Ansible playbooks
  reachable on the host at all. `skharness`'s autocode tool firewall already
  denied this tool by name, next to `capauth_secret_get`, so the estate's own
  security tooling already treated it as forbidden. An ungated subprocess
  into arbitrary infrastructure that nothing has ever used, and that another
  part of the estate already blocks, should not ship. This supersedes PR #197
  (`fix/ansible-check-only`), which had restricted the tool to check mode as
  a holding position while the deletion decision was pending; that PR should
  be closed unmerged.

### Added

- **Card 90b5b277 (epic c880017b): `skcapstone atlas soak`, the Phase 3
  dual-read soak harness (`docs/OPERATOR_PLANE_MIGRATION.md` Phase 3,
  `operator_seat/soak.py`).** Phase 3's per-app cutover recipe ("register
  endpoint -> dual-read for one week -> zero LaneConflict and zero
  Unknown-regression -> demote old lane") had no instrument to run it against;
  this ships one, built entirely on `operator_seat.eyes` rather than a third
  probe. `atlas soak record` calls `eyes.assess` for one read-only pass,
  reduces it to a compact sample (per app: the ENDPOINT lane, derived from
  eyes' `cli_lane` under its v2 precedence, versus the OLD lane, eyes'
  `seat_lane` -- exactly the pairing Phase 5 already names "advisory through
  dual-read, deleted after two clean weeks"), and appends it to an
  append-only, per-node-per-day file under `<fleet-root>/atlas/soak/`,
  pruning samples older than `--retention-days` (default 21) on every call.
  `atlas soak report` reads a window back and answers the two gate questions
  per app -- **LaneConflict count** (endpoint and old lane disagreeing on a
  condition both actually read) and **Unknown-regression count** (old lane
  had True/False, endpoint reads Unknown -- the dangerous, signal-losing
  direction) -- plus a `READY`/`BLOCKED`/`SOAKING`/`PENDING`/`NO-ENDPOINT`
  verdict per app (`READY` requires zero of both gates across the ratified
  one-week span AND a sample-count floor, both configurable). Unknown stays
  three distinct, never-collapsed flavours: `no-endpoint-registered` (no app
  has one yet -- today's universal, correctly-reported state), an unreachable
  endpoint (`endpoint-unreachable`, currently always `endpoint-pending` since
  the Phase 3+ transport client doesn't exist), and a per-condition `Unknown`
  inside an otherwise-`ok` endpoint reading. Read-only and freeze-independent
  by construction (built on `eyes.assess`, which already is both): never
  calls `act`, never writes to `fleet/objects/`, never touches the freeze
  file or `SKOPERATOR_HTTP`. A soak with zero endpoints registered anywhere
  (today's live state) reports "no soak samples yet" / `NO-ENDPOINT` for
  every app rather than a false-clean `READY`.
- **Card ccbe1a37: add the read-only `coord portfolio-plan` shadow CLI.**
  The command accepts one frozen, typed JSON input on stdin or from a file and
  emits the exact deterministic SKCoord proposal. Expected abstention succeeds
  by default, while `--strict` exits nonzero for automation. It has no board,
  model, queue, claim, or mutation path.

- **Card 90b5b277 (epic c880017b): `sknoded` grows a read-only operator-plane
  HTTP surface, P1 of the `skoperator.remote/v1` migration
  (`docs/OPERATOR_PLANE_REMOTE_STANDARD.md`, PR #179).** `sknoded` now serves
  `/operator/v1/{healthz,readyz,apps,apps/{app}/explain,apps/{app}/observe,
  observe (SSE watch),estate,apps/{app}/act (reserved)}` on port 9392,
  tailnet-bind only, never `0.0.0.0`/`::`. Gated OFF by default behind
  `SKOPERATOR_HTTP` (unset, a node behaves byte-identically to before this
  surface existed, and `sknoded.main_loop` never imports the new module's
  heavy dependencies); a one-shot `--once` report pass never starts it
  regardless of the gate. Auth is capauth end to end: a detached PGP request
  signature (`X-SK-Fingerprint`/`X-SK-Timestamp`/`X-SK-Nonce`/`X-SK-Signature`
  over `method\npath\nsha256(body)\ntimestamp\nnonce`, pinned to the claimed
  fingerprint's OWN key, never "any trusted key") establishes identity, then
  `capauth.authz.decide()` (the shipped PDP, not a new scheme) checks
  `operator.observe` / `operator.act` / `operator.estate.read` -- observe
  never implies act. The observe tree is GET-only and freeze-independent by
  construction: `apps`/`explain`/`observe`/`estate` never read
  `store.is_frozen`, reusing `operator_seat.eyes`'s already freeze-proof
  cli/seat lanes rather than `operator_seat.loop`'s freeze-gated pass, so
  `skcapstone atlas eyes` keeps working exactly as it does today while
  frozen. Failure taxonomy stays three distinct, never-healthy families
  (`Unreachable`/`Unknown`/`Unauthorized`, `REASON_FAMILY` asserted
  exhaustive by tests): a genuine cli/seat lane disagreement renders that
  condition `Unknown (LaneConflict)` rather than picking a winner. `act`
  exists only as a reserved, always-`501` path (checks freeze server-side on
  every call, gated on the separate `operator.act` scope) -- no actuation
  ships in this card. Registered port 9392 in `docs/PORTS.md` and
  `FLEET_RESERVED_PORTS`. `fleet/signing.py` gained `roster_by_fingerprint()`
  and `own_fingerprint()` (additive) so a claimed identity can be pinned to
  its own key rather than "any roster key verifies".

- **Card 90b5b277 (epic c880017b): registration contract v2, P2 of the
  `skoperator.remote/v1` migration
  (`docs/OPERATOR_PLANE_MIGRATION.md` Phase 2, schema only).**
  `Operatorapp.spec.contractVersion: 2` adds `endpoint`, `node`, and
  `transport` (`fleet/operatorapp.py`, `normalize_operatorapp_spec`),
  store-side validated: a contractVersion 1 spec (every one of the 8 apps
  registered in production today) now REJECTS all three v2 fields outright,
  making "v1 means cli-local" an enforced invariant instead of just
  documentation; a contractVersion 2 spec validates `endpoint`/`node` as
  non-empty strings and `transport` as one of `{"http", "cli-local"}`.
  `operator_seat.eyes`, `operator_seat.discovery`, and
  `operator_seat.manifest_adapter` learn the precedence order the standard
  ratifies: (1) `endpoint`, authoritative when declared -- renders
  `Unknown (endpoint-pending)`, since the signed remote transport client is
  Phase 3+ work once a real endpoint is registered, not fabricated here; (2)
  `spec.cli` exec'd by the app's HOME-NODE agent only, gated by the new
  `fleet.operatorapp.cli_exec_eligible(spec, local_node)` -- a contractVersion
  2 spec homed on a different node (or with no declared node at all) is NEVER
  exec'd locally and renders `remote-node`, proven by tests asserting the
  injected subprocess runner is never called; (3) the seat's built-in
  adapter, unchanged, still advisory-only for conflict detection. Every
  contractVersion 1 app is byte-identical before and after (verified via
  `skcapstone atlas eyes`: zero BLIND, zero CONFLICT, zero lane
  disagreements, both before and after this change). Out of scope for this
  card by design: no per-app cutover, no endpoint actually registered on any
  live Operatorapp object, `sknoded`'s `operator_http.py` HTTP surface
  untouched (it wasn't named in the precedence requirement and stays exactly
  as P1 shipped it).

### Fixed


- Pinned `skcoord` at one version across `pyproject.toml`, the pytest workflow's
  registry-contract step, and `SOP.md`, and made the guard test derive the
  expected version from `pyproject.toml` instead of naming its own. The CI pin
  had sat at 0.1.44 while skcoord released through 0.1.53, and because
  `tests/test_coord_amend.py` runs once against the pinned registry wheel and
  again against skcoord from git main, the two steps began asserting opposite
  contracts and no assertion in that file could satisfy both.
- `test_coord_amend` now asserts malformed criteria are surfaced loudly on the
  store-read path (projected as an `UNREADABLE`, critical, labelled card with an
  attributable source) rather than asserting the whole board refuses. skcoord
  0.1.51 changed `KanbanBoard.cards()` to degrade one unreadable card instead of
  failing closed. Legacy-read selectors still assert the board refuses outright.
- **Card `5b57816b`: recovered service incidents now resolve without masking
  recurring failures.** Generic service health resolves only its own incidents
  after an authority-node `up` result, and the Syncthing guard resolves only
  its own incidents after a verified healthy run. A same-day recurrence with
  the same service and failure class reopens that append-only record after the
  Syncthing guard's existing failure threshold is met.

- **Card 90b5b277: skdashboard, fleet, and skbrain made observable (ATLAS
  Eyes was showing 1 BLIND app + 2 structurally invisible ones).**
  - `skdashboard` was registered as an Operatorapp with a working, tested
    adapter (`operator_seat/skdashboard_adapter.py`) that was simply never
    added to `loop.ADAPTERS`, so an unfrozen ATLAS never actually observed it
    (seat: `NO ADAPTER`) -- and its declared cli contract was dead
    (`skcapstone dashboard operator` exited 2, "unexpected extra argument":
    `dashboard` was a plain command with no subcommands). Both are fixed: the
    adapter is wired into `loop.ADAPTERS`, and `skcapstone dashboard` is now a
    group (`invoke_without_command=True`, same pattern as `capabilities`/
    `usage`) exposing `dashboard operator explain|observe|act`, mirroring
    `cmdb operator`. `skdashboard` now reads OK in both lanes.
  - `fleet` (`fleet_adapter.fleet_observe`) has been a `loop.ADAPTERS` builtin
    since the first cut of the operator seat but was deliberately excluded
    from `registration.APP_REGISTRY` ("the reference the apps plug into, not
    an Operatorapp"), which meant the discovery path -- anything that lists or
    ratifies apps via the fleet store rather than the in-process loop -- could
    not see it at all. Decision: register it. `cli` is deliberately `None`
    (not a made-up command): fleet is not a separate daemon with its own CLI,
    and inventing one that does not resolve would just trade "no
    registration" for "cli-error" -- a confident-but-wrong reading. An
    out-of-process transport for the fleet reference is tracked by the
    remote-operator-plane epic (`c880017b`) and its HTTP surface
    (`fleet/sknoded.py`), out of scope here.
  - `skbrain` (a shell module, `enabled: false` in `shell/modules.json`, no
    Operatorapp) is not given a fabricated adapter -- it is not installed in
    this environment, so any probe would either invent a confident value or
    manufacture a new BLIND row, both of which this pass exists to prevent.
    Instead, "disabled on purpose" is now made legible as its own state,
    distinct from "invisible / no observation path exists": `eyes.py` used to
    fold both into one "BLIND EVEN IF UNFROZEN" bucket, distinguished only by
    an inline `(enabled)`/`(disabled)` word. A disabled module no longer
    appears there at all; it gets its own `disabled_modules` assessment key
    and a separate, non-alarming "DISABLED (off by choice, not a blind spot)"
    report section (`eyes.disabled_module_notes`). An *enabled*-but-
    unregistered module (a real gap) still surfaces under "BLIND EVEN IF
    UNFROZEN" as before.
  - Net result: `skcapstone atlas eyes` now reports zero BLIND rows (down
    from 1), zero CONFLICT rows, and zero lane-conflict (`!=`) lines, with
    `fleet` newly enumerable via `skoperator apps list`/`apps ratify`.
- `skcapstone coord claim --force` now retains its compatibility spelling but
  cannot bypass incomplete, unknown, review, or human dependency gates. The
  CLI returns a concise nonzero refusal listing every blocking ID (card
  54cd56f2).

- **Card 504d0046: the 10 lying ATLAS Eyes lane conflicts, root-caused and
  fixed; `atlas eyes` now reports zero CONFLICT rows.** ATLAS Eyes' first real
  run (PR #178) found the cli lane and the in-process seat lane disagreeing on
  10 conditions across 5 apps. Root causes, all fixed at the source (never by
  hiding a disagreement or inventing a confident default):
  - `skcomms_adapter._default_probe` / `skmemory_adapter._default_probe`
    shelled out to `<app> daemon status`, a subcommand that no longer exists
    on either CLI (exit 2), which read as confidently WRONG health; and the
    skcomms probe hardcoded `queue_depth: 0`, so `QueueDrained` could never see
    a real backlog. Both now delegate to the app's own
    `<app>.operator_probe.observe()` / `queue_depth()` (the exact module the
    `<app> operator observe` cli lane runs): one real signal, two callers.
  - `skos_adapter._default_probe`'s `SchedulerAlive` shelled out to
    `skos scheduler status` (also nonexistent, exit 2); `GtdSinkDraining` was
    hardcoded `None` (never implemented) though the real quarantine-backlog
    signal was available the whole time. Both now delegate to
    `skos.operator_probe.observe()`.
  - `skchat.operator_probe` (skchat repo) and `skharness.operator_cli` (the
    skcode-hostd operator facet) each collapsed a genuinely-unknown signal
    (`AuthEnforced` with neither the daemon nor the env reporting anything;
    `HostdReady`/`SessionsHealthy`/`RegistryConsistent`/`AuthEnforced` when
    hostd was totally unreachable) into a confident `True`, while Atlas's
    in-process seat adapters already read Unknown for the same nodes. Fixed
    upstream in those repos (skchat PR #181, skharness PR #59) to render
    Unknown instead of inventing health.
- **Lane conflicts are now a hard failure, not just a printed line.** Added
  `eyes.LaneConflict` and `eyes.assert_no_conflicts(assessment)`, and wired
  `skcapstone atlas eyes --strict` to raise it (non-zero exit, after still
  printing the report) when any app has a lane conflict. Per PR #179's design
  ("exactly one authoritative producer per condition; two authoritative
  readings = hard LaneConflict rather than a silent preference"), this makes
  the P0 gate ("eyes CONFLICT=0") script-checkable instead of relying on a
  human reading the report carefully enough to notice a `!=` line.

### Added

- Added `skcapstone atlas eyes` (`operator_seat/eyes.py` + `cli/atlas_cmd.py`):
  a read-only, freeze-proof estate assessor. In one pass it observes every
  registered Operatorapp through TWO lanes - the declared `<spec.cli> observe`
  contract out-of-process (hard per-app timeout) and the in-process
  `loop.ADAPTERS` code an unfrozen ATLAS would run - and renders per-app
  verdicts (OK / FIRING / CONFLICT / UNKNOWN / BLIND). Unknown is a first-class
  result distinct from unreachable (`no-cli` / `cli-error` / `timeout` /
  `unparseable` / `no-adapter`), declared-but-unreported conditions surface as
  Unknown (absent), and lane disagreements are flagged per condition. The pass
  correlates open ITIL incidents/problems to apps, surfaces the pending-change
  backlog, unmigrated legacy flat ITIL files, unregistered shell modules, and
  ends with a plain "blind even if unfrozen" list. It never calls `act`, never
  touches the freeze, and writes nothing.

### Fixed

- Fixed card `0e98a570` (critical, blocked lifting the ATLAS freeze): a
  genuinely later real-world recurrence of a condition that had already run
  its lifecycle to a terminal ledger state (VERIFIED / ROLLED_BACK /
  ESCALATED) previously died with `invalid action transition: <terminal> ->
  authorized` and never actuated again, because
  `action_ledger.stable_intent_id()` derives identity from nine governance
  fields with no time or attempt component, so two separate real occurrences
  of the same condition on the same target hashed to the same `intent_id`.
  `ActionIntent` now carries an `occurrence` field (omitted from the identity
  hash, and therefore byte-identical for occurrence 0, when it is unset), and
  `ActionLedger.resolve_occurrence()` derives it purely from durable on-disk
  lineage state: it reuses occurrence 0 while that lineage is still open
  (dedup holds - a condition observed repeatedly within one still-open
  episode never gets a second intent), and advances to the next occurrence
  only once every prior one has reached a terminal state. `loop.py` memoizes
  the resolved occurrence for the lifetime of one operator pass, so two
  identical proposals within the SAME pass still collapse onto one intent
  even if the first finishes (e.g. VERIFIED) before the second is examined -
  only a genuinely later pass is allowed to see the prior terminal state and
  mint a new occurrence. Accepted failure mode: a condition that flaps
  faster than the existing cooldown/circuit-breaker window will now create
  one ledger lineage per flap (previously it silently stopped after the
  first terminal state); it still cannot re-actuate faster than that
  cooldown, because `safety.ExecutionState`'s fingerprint-keyed eligibility
  check is untouched by this change and still gates every physical
  actuation attempt independently of the ledger.
- Fixed the companion correlation loss on the `--honor` path (same card,
  defect 2): `act_dispatch.build_apply_fn` auto-creates its own ITIL change
  whenever proposer-supplied `change_id` is absent, but that id was created
  after the `ActionIntent` was already frozen and so was never recorded
  anywhere the ledger could show it. The frozen intent's `itil_change_id`
  field stays proposer-scoped by design (rewriting it post-freeze would
  silently change what identity it hashes to), but `loop.py` now records the
  auto-created change id on the durable, append-only `VERIFIED` (success) or
  `FAILED`/`ESCALATED` (failure) event's `detail`, and `build_apply_fn`
  stamps it onto any exception it raises so the correlation survives a
  failed attempt too. Combined with the recurrence fix above, the circuit
  breaker's `retry_budget` (previously unreachable on the production
  `--honor` path for any standard action with no `rollback_plan`, because
  one failure already terminated the ledger lineage before a second retry
  could occur) is now genuinely reachable: 3 consecutive real failures are
  each a distinct occurrence/intent, and only the 4th attempt is refused,
  by `safety.ExecutionState`'s circuit breaker, not the ledger.
- Rebased the ATLAS P3.2 fault-injection drill's `scenario 11` and
  `scenario 7` onto this fix (both previously asserted the pre-fix gap
  behaviour) and added two scenarios: same-episode duplicate observations
  still dedupe onto one intent even when the first's lineage completes
  terminal mid-pass, and `retry_budget` is genuinely reachable on the
  `--honor` path with a lifecycle ledger attached.

### Documentation

- Added the remote operator-plane transport standard
  (`docs/OPERATOR_PLANE_REMOTE_STANDARD.md`) and its no-flag-day migration
  plan (`docs/OPERATOR_PLANE_MIGRATION.md`): HTTP/1.1+JSON over Tailscale
  served by a per-node sknoded operator agent (port 9392) with SSE watch and
  cursor/relist semantics, capauth request signing with separate
  `operator.observe` / `operator.act` scopes, a three-way
  unreachable/unknown/unauthorized failure taxonomy that never renders as
  healthy, a single-authoritative-lane rule resolving the Eyes lane
  disagreements (card 504d0046), skos as a read-only estate consumer, and a
  disk-SEV2-gated sequencing for moving skgateway to .100. Design only; no
  running service changed.
- Recorded the GitHub-first, two-node CMDB package deployment and verification
  procedure used by card `3799733b`, including the dashboard restart required
  after updating the in-process `skcoord`/`skdashboard` dependencies.

### Added

- Added the ATLAS P3.2 fault-injection drill harness (card `b993eaaa`, epic
  `fb3cc09d`): `skcapstone.operator_seat.fault_injection_drill` assembles the
  already-merged safety mechanisms (`act_dispatch.py`'s injectable actuation
  seam, `safety.ExecutionState` cooldown/circuit-breaker, `loop.py`'s
  `performed=False` and post-action verification gates, typed rollback +
  escalation, and the signed `action_ledger`) into one real end-to-end run
  against an isolated, guarded fleet root, run via
  `scripts/atlas_p32_fault_injection_drill.py`. The root guard delegates to
  `skcapstone.fleet.drill.resolve_drill_root` (never SKFLEET_ROOT-trusting)
  so the drill hard-refuses to run against production. 17 scenarios cover the
  documented mechanisms plus gaps the existing unit tests don't reach:
  duplicate observations, stale evidence, key revocation, a mid-run freeze
  race, scheduler overlap, and (the most significant finding) that
  `action_ledger.stable_intent_id()` has no time component, so once a
  standing condition's ledger lineage reaches a terminal state
  (VERIFIED/ROLLED_BACK/ESCALATED) every later, separate real-world
  recurrence of that exact condition fails closed with an "invalid action
  transition" ledger error instead of a genuine re-attempt.
- Added priority-based context-window budgeting to
  `SystemPromptBuilder._build_prompt`: when the assembled system prompt would
  exceed the token budget, soul, identity, warmth, behavioral rules, and the
  most-recent peer history are preserved verbatim while the trimmable middle
  (gathered memories/journal context and recent snapshots) is shortened or
  dropped lowest-priority-first, replacing the previous blind tail-truncation
  that could cut off protected sections first.
- Added `validate_seed_for_store()` to `skcapstone cli skseed`, wiring a
  raising guard (schema validation plus store-level size/type limits on
  summary length, key-claim count, and tag type) into the `ingest_document`
  store flow before a seed reaches `MemoryStore.snapshot`, so malformed or
  oversized seeds are rejected with a clear error instead of being silently
  stored.
- Added a bounded Syncthing guard for scheduled fleet reconciliation. It can
  verify service state and CMDB coverage, attempt an approved service restart,
  and retain checksummed evidence without exposing API credentials.

- Added an opt-in, loopback-only Windows browser proxy through each
  workstation's canonical WSL Tailscale identity. The installer provides
  shared enable and disable desktop controls, preserves per-profile browser
  settings for rollback, and denies resolved destinations outside the
  Tailscale overlay ranges.
- Added read-only `skfleet node endpoint-audit` reconciliation between
  canonical fleet node identities and live or captured Tailscale status. It
  flags duplicate, stale, mismatched, offline, and ambiguous registrations,
  names exact retirement candidates, and only marks routing safe when one
  active peer matches the declared endpoint or every active Windows and
  Linux/WSL runtime has a unique role-scoped endpoint with matching OS
  evidence.
- Added fail-closed per-node Tailscale policy checks for allowed peer operating
  systems and maximum active peer count, including WSL-only workstation
  enforcement.

- Added a single-fire CMDB reconciliation job pinned to `chiap04` and
  `jarvis`. The bundled scheduler tick remains inert until reviewed JSON
  configuration enables it with exact targets and `skvault://` references.
  Enabled runs use bounded collection, configurable retries and stale grace,
  safe positive reconciliation, retained checksummed summaries, and
  deduplicated CI-linked ITIL escalation.

- Added explicit `skcapstone cmdb plan`, `cmdb apply`, and `cmdb status`
  operations. Apply validates the evidence batch before writes and delays
  retirement lifecycle updates until validation succeeds; the existing
  `cmdb reconcile` command remains compatible with deployed timers.

### Fixed

- Fixed `cmdb reconcile --local`/`--host` silently dropping `--record-run`
  and `--apply` evidence: `write_run_artifact()` was only ever wired into
  the `--network` branch, so the 3-hourly `skcapstone-cmdb-reconcile.service`
  timer (`--local --apply`) was mutating the live CMDB with zero auditable
  artifact. The local/host branch now builds the same checksummed run
  envelope (scan id, timing, scope, reconcile report) as the network branch
  and persists it via the existing `orch.write_run_artifact()`, with
  `completeness.complete` only true for an actual `--apply` so a
  `--record-run`-only dry run cannot be mistaken for a fresh apply by
  `cmdb status`'s freshness SLO.
- Updated the release gate and runtime dependency to require the Syncthing
  discovery contract published by skcoord 0.1.32.

- Reject blank legacy `MemoryEntry.memory_id` values at load, save, index,
  verification, and both promotion boundaries. This prevents the SKCapstone
  verifier/promoter from recreating unsafe `.json` files after SKMemory has
  quarantined them. Canonical unified SKMemory records (`id`, not
  `memory_id`) are now routed away from the legacy loader at debug level, so a
  promotion sweep neither mutates them nor emits one warning per valid record.
- Restored the enforced Black/Ruff gate after the new coordination-amendment
  and qualification VCS-audit modules landed with formatting drift.
- Updated the legacy CMDB seed tests to the schema-driven discovery contract
  shipped by current `skcoord`, preventing dependency upgrades from breaking
  the otherwise clean unit-test gate.
- Warm the Ollama model selected by the validated consciousness configuration
  instead of a hard-coded default, and query canonical PyPI distribution names
  (`skcomms`, `skchat-sovereign`, and `cloud9-protocol`) during version checks.
- Added a fail-closed systemd credential-file path for protected CapAuth
  signing keys. ATLAS can now sign noninteractively without exposing its
  passphrase in a unit environment or command line; symlinked, foreign-owned,
  overlarge, and group/world-accessible credential files are rejected.
- Restored the `main` push trigger for `publish.yml`, making its existing
  GitHub-owned patch-tag job reachable and bringing the release workflow back
  into agreement with this SOP. The main run publishes the version it tags;
  manually pushed release tags build and publish directly.
- Cleared the repository-wide Ruff gate by normalizing legacy test names and
  imports, removing unused test imports, and replacing an ambiguous local name;
  these are test-only cleanups with no runtime behavior change.
- Restored the packaged `skcapstone-cmdb-reconcile-network.service` contract
  used by ATLAS for governed credentialed CMDB applies. The unit fails closed
  unless the owner-reviewed exact-target/SKVault launcher exists; the legacy
  local-only reconcile service is no longer misdocumented as the ATLAS target.

### Added

- Added `skcapstone init --non-interactive --name X --role ROLE`, a scriptable
  provisioning path for lightweight fleet role agents (workers, reviewers). It
  scaffolds `<home>/agents/<slug>/` with `identity/identity.json`,
  `profile.yaml`, and an optional `MANDATE.md` role template - no prompts, no
  PGP/capauth, memory, trust, soul, security, or sync pillars. The
  lightweight-vs-sovereign capability delta and the upgrade path are documented
  in `docs/LIGHTWEIGHT_AGENTS.md`.
- Extended Atlas's skcode operator adapter with authenticated SKHarness activity
  replay/live-stream discovery and expiring idempotent steering commands plus receipt
  lookup. Monitor and control scopes remain separate, and queued commands are never
  presented as applied work. Replay filters now include job/card/contract/lease IDs so
  Atlas can preserve the controller-owned cross-agent lineage back to an immutable card,
  signed contract, source commit, attempt, and evidence rather than treating a display
  name as identity or authority.
- Added the ChatGPT/Codex SK client deployment runbook for Linux and Windows
  with WSL2, including MCP registration, current Codex skill paths, global
  Jarvis/soul bootstrap, SKWhisper, acceptance, safe restart, and rollback.
- Added `skcapstone dashboard --host ADDRESS` and propagated the selected bind
  address to SKDashboard. The default remains `127.0.0.1`; the SOP documents
  deliberate tailnet or all-interface exposure.
- Added `skcapstone qualify` commands for exact source checkpoints, independent
  review dispositions, evidence-only completion inventories, durable
  content-addressed review artifacts, and split exact-Git dependency audits that
  preserve hash enforcement for registry packages.
- Added `coord reconcile-agents`, a read-only-by-default audit with explicit,
  serialized repair receipts for card lifecycle versus mutable agent claims.

### Changed

- Raised the `skcoord` runtime floor to 0.1.18, delegated acceptance-criteria
  reads to the authoritative `CardStore.fold`, and added a registry-only CI
  gate that enforces the `skcoord`-first release order.
- `coord move` and the matching MCP tool now use `skcoord` lifecycle transitions so
  Review stops active execution while preserving accountable ownership, Done clears
  live claims and records history, and reopen transitions remove stale completion
  state before returning.

## [0.15.17] - 2026-08-20

### Added

- Added Pi coding-agent harness integration: the shared agent picker now wraps `pi`,
  registration installs Pi's managed `AGENTS.md`/context loader, and Pi receives the
  default `skcapstone` and `skmemory` MCP servers from `~/.skenv/bin`.
- Added `skcapstone cmdb retire` for append-only, idempotent CI retirement by explicit
  ID or discovery orphan set. Retirement preserves attributes, relationships, and
  history instead of deleting records.

### Fixed

- Codex bootstrap now exports the shared SK environment and enables the profile's
  unrestricted (`SK_CODEX_YOLO=1`) mode by default.
- Agent resolution no longer silently chooses a named or alphabetically-first identity
  when several profiles are installed. Explicit environment selection wins; otherwise
  only a sole installed agent is an acceptable fallback.

### Verification

- `pytest tests/test_doctor.py tests/test_multi_agent.py tests/test_register_paths.py tests/test_register_plugins.py -q`
- `pytest tests/test_cli_cmdb.py -q`
- `ruff check` on every changed Python source and test file; `bash -n` on the picker.

### Added
- **`skcapstone cmdb`: a CLI over the CMDB.** The CMDB held 48 CIs and had only
  a dashboard surface, so the only way to see or populate assets was the web
  UI. It also left the skbrain pack shipping
  `cronjob-skbrain-cmdb-reconcile.json`, whose command is
  `sk-cron-run skcapstone cmdb reconcile` -- a verb that did not exist, so the
  job has never run.

  Six verbs: `list`, `show`, `scan`, `reconcile`, `drift`, `impact`, each read
  verb taking `--json` so this composes into the operator and Atlas paths
  instead of only printing for a human. `scan` and `reconcile` are read-only
  unless `--apply` is passed. Observation is opt-in per host (`--local`,
  `--host NAME[=ssh-target]`, repeatable) and `scan` says out loud when no
  runner was given, because a scan that quietly read only specs looks identical
  to a scan that found a clean fleet.

  Requires the `skcoord.discovery` collectors; an older skcoord gets a message
  naming the package to upgrade rather than a bare `ImportError`.
### Security
- **The .100 smoke probe certified cloud-served models as sovereign, because it
  matched a model NAME** (card `16af7915`). `dot100-inference-smoke.sh` carried
  `SOVEREIGN_MODELS="ornith qwen llama mxbai beellama"` and matched it as a
  SUBSTRING against the `model` field of the gateway's response body. Measured
  against the live gateway ledger (`skgateway/data/metrics.db`, `energy_log`,
  opened read-only) on 2026-08-17: **76 rows** carry one of those tokens while
  running on `backend=nvidia`, `basis=imputed_cloud`, including
  `meta/llama-3.3-70b-instruct`, `nvidia/llama-3.3-nemotron-super-49b-v1` and
  `qwen3.8-27b-huihui-abliterated-q4_k_m`. Reproduced end to end against a stub
  gateway: the old probe printed
  `PASS gateway-sovereignty  sk-default served by meta/llama-3.3-70b-instruct`
  for a call whose serving backend was `nvidia`. The probe existed to catch
  silent cloud failover and it was the thing announcing the failover as healthy.
- **The probe now reads WHO SERVED, from skgateway's own attribution headers**
  (`x-sk-backend`, `x-sk-energy-basis`, `x-sk-energy-node`), which the gateway
  already emits for the serving attempt. Sovereignty is a claim about hardware
  and jurisdiction, so the discriminator is the backend plus the energy basis,
  never the model name: `ornith-1.0-9b` served by `nvidia` is a violation and
  the same weights served by `reg:ornith` are not. The weights are not the
  variable.
- **One definition, called rather than mirrored.** The rule lives in skharness
  (`skharness/autocode/sovereignty.py`) and this script shells out to
  `python3 -m skharness.autocode.sovereignty`. A bash copy of the rule would
  become a second definition the moment either side was edited, with nothing to
  report the drift; calling across the seam costs one subprocess and makes
  drift impossible. Requires the matching skharness change to be installed.
- **Fails closed, in three distinct states.** `sovereign` passes; `violated`
  fails naming the backend; `unobserved` (a gateway that emits no attribution)
  ALSO fails, because unknown is not sovereign and reading "nothing" as a pass
  is what made the old allowlist look healthy. A classifier that will not run at
  all is reported as "cannot classify" rather than as a violation: the probe
  branches on the state word and cross-checks the exit code, since
  `python3 -m some.missing.module` also exits 1 and an exit-code-only reader
  would point an operator at the routing when the real problem is the install.


### Fixed
- **`admit --preset` silently applied nothing on the GPU node.** `PRESETS` was keyed
  `node-100`, but `paths.self_node_name()` derives from the hostname and produces
  `node-ollama`, so the lookup missed and the box got no labels, no role and no
  taint while the command exited 0. This is the SAME defect that was fixed for the
  control node (`node-158` to `node-noroc2027`) and it survived that fix because
  only one of the two address-style keys was rekeyed. Rekeyed to `node-ollama`,
  with `node-100` kept as an alias so a runbook that says
  `admit node-100 --preset` still does what it reads like it does.
  Pinned by tests rather than by care: every live node name must resolve a preset,
  every legacy spelling must resolve to the same object, and every canonical key
  must be a name a node can actually have. That last invariant was stated wrongly
  on the first attempt (it flagged any key ending in digits, which wrongly
  condemns `node-41`, a real hostname-derived name); the defect was never "looks
  like an address" but "matches no live node", so the test asserts membership.
  Negative-controlled: 3 of 8 fail against the old table.

- **Concurrent joule settlements no longer lose updates** (card `b2bd1cad`).
  `JouleEngine.record_work` read the balance (`JouleWallet.__init__` loading the
  snapshot), added to it and wrote it back, with nothing serialising that
  sequence. Two writers therefore captured the same balance and the second write
  erased the first. This is measured, not theoretical: the live `lumina` wallet
  lost a 25 J credit and a 50 J credit exactly this way, both of them
  `auto_tokenize_task` entries (`[<card_id>] Task completed: <title>`).
  `record_work` now holds a cross-process `flock` across the WHOLE
  read-modify-write, wallet acquisition included, and reloads the snapshot inside
  the lock so a cached balance written by somebody else since construction cannot
  be carried into the mutation.

  The lock file name and its resolution are a cross-repo contract, not a local
  detail. skharness settles against the same wallet files from its own process,
  and two processes holding two DIFFERENT locks over one wallet protect nothing,
  so `SETTLE_LOCK_NAME`, `SETTLE_LOCK_TIMEOUT` and `_settle_lock_path()` mirror
  `skharness.autocode.joules` exactly. skharness is deliberately not a dependency
  here (the arrow runs the other way), so the constants are mirrored rather than
  imported and `tests/test_skjoule_settle_lock.py` asserts both that the two
  resolved paths are byte-identical and that the two locks actually exclude each
  other in both directions. A drift in either repo now fails a test instead of
  silently un-protecting the wallet.

  Evidence: the race tests are deterministic, not opportunistic. Each writer is
  held at a rendezvous placed immediately after it has read the balance and
  before it writes, so neither can write until both have read. Against
  unmodified `origin/main` the thread race lost an update in 5 of 5 runs and the
  two-process race lost one in 5 of 5 runs (balance 125 where 150 was owed); on
  this branch, 0 of 5 and 0 of 5. A positive control covers the other half of the
  argument, since a lock that turned every settlement after the first into a
  silent no-op would pass a race test too: sequential settlements from separate
  engines both land, five settlements on one engine all land, and a write from
  outside the process is picked up rather than clobbered.

  The lost 25 J and 50 J are deliberately NOT restored here. That is a separate
  reconciliation decision; this change stops the bleeding.

- **`coord reconcile` now reports the cards it refused to un-complete.** Pairs
  with the skcoord guard that skips cards which are `done` in the store but not
  yet in legacy, instead of dragging them backward to match a lagging legacy
  projection. Those cards keep failing parity, so the CLI has to say why: an
  operator otherwise sees a gate that will not go green with no explanation and
  reaches for a bigger hammer. Printed loud rather than dimmed, unlike the
  informational priority/swimlane bucket, because this is a real divergence a
  human must resolve on the legacy side rather than noise to filter out. Adds
  `--allow-uncomplete` (off by default, documented as MOVES THEM OUT OF DONE).

- **The packaged systemd unit tree now includes `skmeter.service`.** The drift
  guard `test_packaged_tree_matches_canonical` had been red on `main` for five
  consecutive commits because `scripts/sync-systemd-units.py` was not re-run when
  the canonical unit was added. Regenerated, no hand-editing. The guard exists
  precisely to catch this, and it did: what it could not do is stop the resulting
  red from making every other pull request's gate unreadable.
- **The execute-mux idempotency guard compared truthiness where it meant identity,
  so the code leg was never wired against a mocked dispatcher.**
  `_maybe_wire_execute_mux` read `if getattr(d, "_is_execute_mux", False)`, and any
  object with a permissive `__getattr__` satisfies that. `unittest.mock.Mock`
  auto-creates the attribute as a truthy child mock, so the function returned early
  and left the existing dispatcher unwrapped. `build_execute_mux` stamps exactly
  `True`, so the guard now compares with `is True`. This was one of three failures
  keeping `main` red. A regression test asserts both directions: a truthy-but-not-True
  marker does NOT count as already-muxed, and a real `True` marker still does, so the
  fix cannot be mistaken for disabling idempotency.

- **`black --check` no longer fails on `main`.** `src/skcapstone/cli/coord.py` was
  unformatted, so every open pull request inherited a red lint. A permanently red
  gate stops being a signal: it cannot distinguish a change that broke something
  from one that inherited the breakage, and the honest reading of any red becomes
  "probably pre-existing". Formatting only, one file, no behaviour change.

### Added

- **The test suite isolates the joule wallet by default, and asserts that it
  did.** `JouleWallet`/`JouleEngine` fall back to `skjoule.SHARED_ROOT` when no
  `home` is given, and mint/spend are writes to real economic state, so a test
  that forgot `home=tmp_path` edited the operator's live ledger and the entries
  it left were indistinguishable from real ones. The sibling harness measured
  1,366 fixture mints totalling 102,450 joules reaching a live wallet before
  anybody noticed. An autouse `_isolate_joule_wallet` fixture now redirects the
  default wallet root for every test, and `assert_not_production_wallet_in_test()`
  raises `ProductionWalletInTestError` when a test reaches a production root by
  some path the fixture does not cover (an explicit `home=`, for instance). The
  fixture keeps honest tests safe; the assertion is what proves they were. The
  set of production roots is frozen at import, because a guard whose definition
  of production moves with the thing it is guarding is not a guard.

- **`skfleet seat-audit`: two-seat detection by provenance, not by collision**
  (card `4c32df6f`, gap G2). The only existing detector was the Syncthing conflict
  file, and the drill measured what it actually catches: two seats writing inside
  one sync interval produce 1 conflict file, but the same two seats with a sync
  between the writes produce 10 writes and **zero** conflict files. The interleaved
  case is the likely one (a 368K folder converges in seconds against a 15-minute
  timer), and the promotion runbook's own advice to wait one full timer cycle names
  precisely the interval that guarantees no collision is raised. So a quiet conflict
  directory was being read as evidence of a single writer when it is nothing of the
  kind. The audit groups every spec by the `writer` block it already carries.
  Verified against the live store: one operator seat, 39 objects. A discarded
  conflict copy cannot inflate the count, and objects with no writer block are
  reported separately rather than counted as clean.
  Its limit is documented in the module and repeated in `--help`, because it decides
  how much a clean result is worth: this is CURRENT-STATE only. `write_spec` emits no
  event, so a second seat that wrote and was later overwritten leaves no trace at all.
  Closing that needs an event on `write_spec` (card `27aa2d4d`), not a better reader.

- **`skfleet label`, because there was no safe way to change a label.** Labels are
  what the scheduler actually filters on: `scheduler.feasible` reads them and never
  reads `spec.role`, so a node's labels decide whether anything can be placed on it.
  The only tool for changing one was `skfleet apply`, which replaces the whole spec
  from the document handed to it. During the promotion drill (card `4c32df6f`) a
  label-only apply silently dropped `taints`, `cordoned` and `address`, un-cordoning
  the node, and exited 0, so the documented way to fix a label corrupted the spec it
  was fixing. `skfleet label NODE key=value ... [--remove key]` merges instead:
  every other spec field survives and the generation bumps by exactly one. Removing
  an absent key is a silent no-op, so a revert is safe to run twice and safe to run
  when you do not know how far a promotion got. Setting and unsetting the same key
  in one call is refused rather than resolved, since either resolution would make
  the outcome depend on argument order.
  The promotion runbook's Step 2.2b is now one line instead of a copy-the-whole-
  document dance. A test asserts the end-to-end property the card is really about:
  `set-role node-41 control` alone leaves the seat INFEASIBLE for a
  `control-plane`-selecting workload, and labelling is what makes it schedulable.

### Fixed
- **The operator seat rewrote 7 unchanged specs every 15 minutes, forever.**
  `skoperator.timer` refreshes all operatorapp objects on a 15-minute cycle, and
  `_write_preserving_ratifications` called `write_spec` unconditionally.
  `write_spec` has no no-op short-circuit of its own, so every refresh bumped the
  generation and rewrote the file. Measured on the live control node: those objects
  had reached generation **1674**, and watching one across a tick caught the write
  directly, generation 1674 to 1675 with a **byte-identical body** (sha
  `3abb1b3523529136` on both sides). That is roughly **672 no-op writes a day** into
  `~/.skcapstone`, a Syncthing folder shared to four machines, which is the same
  shape as the outbox floods.
  The helper now compares before writing. The guard is deliberately in this caller
  rather than in `write_spec`: fourteen call sites rely on that primitive bumping
  the generation, and `set_role`, `set_taint` and `set_labels` each have a test
  asserting a bump of exactly one, so making the primitive conditional would change
  all of them to fix one caller. `write_placement` already returns
  `(existing, False)` on unchanged content, so the store's own precedent for this is
  per-writer rather than global.
  Four tests, negative-controlled (two fail against the old code). One covers the
  subtle case: the helper injects prior ratifications into the spec it compares, so
  a ratified object has to settle too, rather than differing from the incoming spec
  on every pass and rewriting forever.
  Downstream impact was checked rather than assumed and is currently nil:
  `store.py` flags a status stale when `observedGeneration < generation` and
  `service_controller` acts on that, but only three live statuses carry
  `observedGeneration` and all three are `node.json`. Nothing observes operatorapp
  objects, so the bumps marked nothing stale. That changes the moment anything does.

- **The drill's containment guard could be relocated by the caller** (card `4c32df6f`,
  gap G0). `drill.sovereign_home()` expanded `~` through `os.path.expanduser`, which
  prefers the `HOME` environment variable, so the definition of "production" moved
  whenever `HOME` moved. Drilled: under a rewritten `HOME` the guard computed a
  different forbidden prefix and ACCEPTED the real production tree as a drill root.
  No write was performed, but the refusal that is the entire point of the guard did
  not fire, and 10 of the other 11 refusal probes had passed, so the suite looked
  healthy. The leading `~` is now expanded against the password database, which the
  protected process cannot set. Negative-controlled: the new tests fail against the
  old code and pass against the fix, with a positive control asserting a legitimate
  scratch root is still accepted, since a guard that refused everything would satisfy
  the other assertions while being useless.

- **A test asserted the CAB self-approval bypass that skcoord had just closed, and it
  held `main` red.** skcoord `941570f` ("a raw `status` event can no longer grant CAB
  approval") stopped `update_change(..., new_status="approved")` from being the thing
  that grants approval, because `agent` there is free text: without the guard, any
  caller (the MCP tool and CLI included) could approve its own change around
  `submit_cab_vote()` and its no-self-approval fold guard.
  `test_process_one_execute_blocked_once_approved` built its fixture with exactly that
  shortcut, so it began asserting `approved` against a change the guard correctly left
  at `proposed`. The guard is right and the test was wrong, so the fixture now reaches
  approval the way a real CAB approval happens: a `human` APPROVE vote via
  `submit_cab_vote()`, with a voter that differs from the drafter so the fold's
  no-self-approval filter keeps it. No test helper force-sets the status, since that
  would rebuild the bypass inside the suite and leave it unable to notice a regression.
  A negative control was added alongside (`test_raw_status_event_cannot_grant_cab_approval`)
  that asserts the raw-status route still folds to `proposed`, so the guard now has a
  test that fails if it is ever removed. This was the only raw-status approval shortcut
  in the tree; it kept every open PR inheriting a red on `main`, which is how a red gate
  stops being a signal.

- **A Syncthing conflict copy silently overrode the real fleet object.**
  `store.list_specs` and `store.list_placements` globbed `*.json`, which also matches
  `<stem>.sync-conflict-<timestamp>-<device>.json`, and both readers key on the `name`
  field inside each payload rather than on the filename. The conflict copy therefore
  replaced the real object in the result mapping, so the store served the version
  Syncthing had discarded. Reproduced against a scratch fleet: with the object on disk
  at `role=builder-standby cordoned=true`, `skfleet nodes` reported `role=control` and
  showed no CORDONED flag, meaning a node an operator had explicitly cordoned read as
  schedulable to the scheduler. Found by running the promotion runbook end to end
  (card `4c32df6f`), where this is exactly the artifact a two-seat write produces: the
  conflict file meant to be the alarm had quietly become the corruption. Conflict
  copies are now skipped on read. They are not hidden, since the `SyncConflict`
  condition still reports them, so they remain visible as a finding while no longer
  being obeyed as data.

- **Six tests depended on a security bug and broke when it was fixed.** capauth PR #38 made
  `issue_token` refuse to store an unsigned capability token instead of downgrading the
  signing failure to a warning, which means every "signed" token this fleet issued through
  that path was in fact unsigned. The tests created a placeholder identity with no secret
  behind it and asked capauth to sign with it, so they had been passing on the strength of
  the bug. They now use genuinely signed tokens, and one test asserts the refusal itself,
  so the property is guarded rather than merely no longer violated.

### Added
- **Atlas can see when the watchdog stops narrating** (card `f0786ba6`, cross-repo follow-up
  to WD-11). The skos operator adapter declared two conditions and now declares four.
  `WatchdogDigestFresh` reads the published `digests/latest/digest.json` and fires when it is
  older than 26h. This is the signal nobody raises on their own: a missing morning digest
  reads to a human as "nothing happened", not as "the thing that tells me what happened is
  broken". `GradingBacklog` fires only when the latest digest carries a `GradingGap` event
  whose `meta.budget_exhausted` is true, meaning `GRADE_RUN_BUDGET_S` ran out mid-list.
  That flag is the whole point of the condition. The same `GradingGap` kind is also emitted
  when the grader was unreachable or a reply did not parse, which is grader availability and
  not backlog, so the check stays narrow on purpose: widening it to any `GradingGap` would
  make every skgateway blip look like a backlog and retire the real signal.
  Two properties are held by tests rather than by intent. Observation is read-only: the
  watchdog root is resolved by mirroring `skos.watchdog.cursor.watchdog_home()`'s precedence
  instead of calling it, because that helper (and `publish.digests_dir` / `latest_dir`)
  mkdirs, and a probe that creates the store it looks at manufactures the state it reports.
  A test asserts nothing exists under the root after a full observe pass. And the two
  watchdog probes fail to `Unknown`, never to healthy, so a missing or unreadable digest can
  never report "fresh" and silence the exact case the condition exists to catch.
  `GradingBacklog` is the first problem-when-true condition owned by an app adapter, so
  `loop.PROBLEM_WHEN_TRUE` now unions each adapter's own declaration onto the fleet's set;
  without that the brief would have read the backlog upside down and fired when grading was
  healthy. skos' `skworld_manifest` mirrors this adapter's `CONDITIONS` and the drift guard
  lives in this repo, so the manifest needs the same two entries in the same order.
- **`.100` holds a node-class capauth identity, and the PDP ceiling is proven rather than
  asserted** (epic `3bbf39ea`, card `5ee6510f`). The key was generated on `.100` and its
  private half never left the box. The class assignment denies `token:issue`,
  `identity:sign` and `*` with the pinned reason strings, while the same subject is still
  allowed `skgateway.infer`, so the denial is demonstrably about the capability and not a
  broken subject.
  Two results worth keeping. Re-deciding all 133 enrolled subjects across 12 capabilities
  (1596 decisions) against a store with the class row removed changed exactly 9 outcomes,
  all of them the node itself and all of them already denials, so no live seat lost access.
  And a genuinely signed `Capability.ALL` token is denied with the class present and
  GRANTS with it removed, which is what makes the ceiling load-bearing rather than
  decorative. The previous protection was incidental: `token:issue` was denied only as an
  unknown capability and `change.deploy` only on enrollment mode, both of which would
  evaporate on a rule addition or a `verified` enrollment.
  `scripts/fleet/issue-node-identity.py` captures the attestation trap in code: an attested
  enrollment needs a signed MESSAGE, not a detached signature, because the verifier compares
  the embedded payload against the challenge bytes. A detached blob passes `gpg --verify`,
  passes bare pgpy, and is still rejected.

### Fixed
- **Six tests asked capauth for a token no key could sign, and used to get one.**
  They stood up a throwaway identity whose fingerprint has no secret half in any
  gpg keyring, then issued a capability token against it. Until capauth PR #38 that
  silently produced an UNSIGNED token, which `capauth.authz.decide` rejects, so
  every token those paths ever minted authorized nothing while looking issued.
  capauth now refuses, and the tests went red. They are fixed honestly rather than
  skipped: a session-scoped fixture generates a real passphrase-less ed25519 key in
  an isolated temp `GNUPGHOME` (never `~/.gnupg`, gpg-agent killed and the home
  removed on teardown) and binds the agent's identity to it, so issuance runs the
  genuine sign-then-store path. `test_full_token_lifecycle` now also asserts the
  token actually carries a signature and that `verify_token` affirms it, which no
  test checked before. Added
  `TestIdentityTokenLifecycle::test_issue_refuses_when_issuer_has_no_secret_key`
  as the regression guard: against an empty keyring, issuance must raise
  `TokenSigningError` and leave the token store empty. Nothing in this repo
  guarded that fail-closed behaviour until now. Tests only; no `src/` change.
- **The `.100` smoke gate could pass while sovereign traffic went to the cloud.**
  It probed `.100:8082` directly, which proves the node is up and proves nothing
  about what actually answers `sk-default`. When `.100` was down for four hours on
  2026-08-16, skgateway silently failed `sk-default` over to a cloud provider and a
  direct probe would have returned a healthy 200 throughout. Added a
  `gateway-sovereignty` probe that asks the gateway and asserts the SERVING model is
  sovereign hardware, so a silent substitution fails the gate instead of hiding
  behind it. Absent gateway skips rather than fails, since the script also runs on
  boxes that do not host one.

### Added
- **Node roles wave 4** (epic `3bbf39ea`). Report-only throughout; no node state changed.
  - `skfleet node stignore`: checks that a node holding a sovereign Syncthing folder
    still carries the private-key ignore rules. Those three lines (`*.key`, `*.pem`,
    `**/private.*`) are the only reason the control node holds 11 agent private keys
    while the GPU worker holds zero, in the same `sendreceive` folder. Keyed by FOLDER
    id, not by role, because every node in a folder needs byte-identical rules; a
    role-keyed ruleset would recreate the drift it exists to stop.
  - `skfleet drill`: a scratch-fleet harness for rehearsing the promotion runbook. It
    is structurally incapable of touching production: the target is resolved before it
    is judged (so `..` and symlinks cannot walk in), the forbidden prefix is the whole
    sovereign home rather than the fleet folder alone, an ownership marker means it can
    never adopt or delete a tree it did not create, and `SKFLEET_ROOT` is never read as
    the target so an exported variable cannot aim a drill at the live fleet.
  - `src/skcapstone/defaults/.stignore` refreshed from 40 to 70 patterns with nothing
    dropped, comments carried across with their rules. Those comments are the only
    record of which incident bought each rule.
  - Docs: the control-bus nesting decision, the `skfleet-control` share runbook, the
    control unit set `.41` must gain to become control, and the promotion runbook with
    a documented revert for every step.

### Fixed
- **`skfleet node doctor <name>` graded the LOCAL node's units against another node's
  profile.** Run from the control node, `node doctor node-41` collected this node's
  inventory and returned a confident, well-formed report about the wrong machine. It
  disagreed silently with `--all`, which correctly reported that node-41 had published
  no inventory. Only the local node can be inventoried live; any other node is now read
  from what it published, the same source `--all` uses, through one shared helper so the
  two paths cannot drift apart again.

### Added
- **`skfleet install`: profile-aware stack installer (the actuation half of the
  node-roles-install-profiles epic `3bbf39ea`).** Reads the applied profile from the
  synced fleet store, reports drift (`--check`), and closes `missing_required`
  packages/units (`--apply`) by driving the per-repo installers as backends. Freeze +
  per-node actuation-opt-in gated; only ever adds `missing_required`, never removes;
  `--json` is the contract the AI/GUI install wizard wraps. `fleet/installer.py` +
  `fleet/install_backends.py` + the `skfleet install` verb.
- **Fleet install profiles: a node can now say what it is, and be checked against
  it** (epic `3bbf39ea`, waves 1 and 2). The fleet could already schedule work onto
  nodes; nothing said what a node of a given role was *supposed to have installed*.
  - `fleet/profiles.py` defines the `Profile` kind. Service role and state tier are
    **orthogonal** fields, neither derived from the other, because conflating them is
    how a GPU worker ended up holding agent memories and stale checkouts it never
    needed. `stateTier` and `capauthIdentityClass` have no default: a profile that
    will not say how much state it holds is one nobody should converge against.
    Contradictions (a name both allowed and forbidden, or required but not allowed)
    raise rather than resolve, so a drift verdict is never non-deterministic.
  - `fleet/nodeinventory.py` does read-only observation of enabled units and installed
    SK packages, through the injectable runner from `actuation.py`. Degrades to empty
    rather than raising, so an uninventoriable node reports nothing instead of
    reading as "everything is missing".
  - `fleet/profile_doctor.py` is the pure six-category diff. Severity is deliberately
    asymmetric: `forbidden` is the only error grade, `missing_required` is warn, and
    `unexpected` is info, because grading a lagging manifest as an error trains
    everyone to ignore the report.
  - `Node.spec.role` plus `skfleet set-role` and `admit --role`, binding a node to a
    profile. An unbound node is a legitimate state that the doctor skips, not an error.
  - `skfleet node doctor [--json] [--all] [--strict]`. Report only: exits 0 with
    drift unless `--strict`, and performs zero writes.
  - `skfleet get profiles` and `skfleet explain profile`.
  - Four generated manifests under `deploy/fleet-objects/profile/` (control,
    builder-standby, worker-gpu, observer), produced from real read-only node
    inventories rather than hand-typed.
  - `scripts/fleet/dot100-inference-smoke.sh`, the before/after gate for the
    inference node, and `scripts/fleet/gen-node-disposition.py`.
- **Alert surface + execute mux + comms send authority** (P4, card `c6a87139`,
  design doc `docs/specs/2026-08-13-unified-consent-plane-arch.md` sections 5+6).
  Chef's ask: "when the alert comes up, give me the option of next steps so I can
  just say 'do it'." `agent_run.ensure_card` gains an `alert-` branch (a new
  `alert_store.py` file-per-id record store, since none existed: pubsub messages
  are ephemeral/24h-TTL/pruned with no get-by-id, and `operator_seat.decisions`
  belongs to a different subsystem's invariants) that materializes a shadow card
  carrying the alert's own 2-4 options in `meta.origin.options`, surfaced verbatim
  by `suggest_next_steps` (never LLM-regenerated for an alert card: design doc
  section 4.3, untrusted text must never write the option list) and clamped
  draft-only by the existing send-verb check. `mcp_tools/suggest_tools.py`'s
  `_SURFACES`/`_resolve_card_id` registry gains `"alert"` alongside `coord`/`gtd`/
  `itil`, and `agent_run.gate()` gains an `origin == "alert"` row, same shape as
  the existing `gtd` row.
  New `execute_mux.build_execute_mux()` reads the folded card's `meta.origin.surface`
  and a `repo:<name>` label to route a queued execute run to the code bridge or to
  a new `comms_executor.CommsExecutor`; `agent_run._maybe_wire_execute_mux()` wires
  it into the existing `set_execute_dispatcher` seam every job tick, wrapping
  whatever `_maybe_wire_execute_bridge()` left behind (that function's own
  fail-closed contract, and its test suite, are untouched). `CommsExecutor` can
  only ever draft: it imports no send-capable client, and its `send()` method
  exists only to raise, mirroring `skharness.autocode.direct.DirectExecutor._merge`.
  New `send_authority.SendAuthority` is the only object able to invoke a (currently
  unwired, fail-closed) send dispatcher, and only when constructed with an explicit
  `armed=True`, given an `armed_by` identity, and that identity differs from the
  draft's `prepared_by` (no-self-approval, mirroring `skcoord.itil`'s CAB
  `agent != prepared_by` fold guard); any missing condition raises
  `SendAuthorityError` before a transport is ever touched. Wiring a real transport
  behind `send_authority.set_send_dispatcher` is deliberately future work; this
  card ships the structural boundary it will sit behind.

### Added
- **Node roles wave 3** (epic `3bbf39ea`): the profile layer gains its enforcement
  path, its budget guard and its ADRs. Everything remains report-only by default.
  - `skfleet node doctor` now works fleet-wide with no ssh: `sknoded` publishes a
    bounded `status.inventory` block into `node.json`. Collected on a 15 minute
    cadence rather than the 60s heartbeat, sorted, capped, and stripped of its
    timestamp before the write-on-change comparison, so an unchanged node writes
    nothing and cannot flood the control-bus folder.
  - `SKFLEET_PROFILE_GATE` (`off` default, `shadow`, `enforce`) in `converge`,
    modelled on the existing `SKFLEET_SIGNING` rollout. Enforce refuses to HEAL a
    unit the role forbids and never issues a stop verb: stopping a running service
    over a manifest disagreement is the failure this layer exists to avoid.
  - `skfleet taint` / `skfleet untaint`. `NoExecute` is deliberately rejected
    because nothing in this fleet evicts a running workload, so accepting it would
    be policy that reads like eviction and does nothing.
  - `skfleet control-bus audit`, enforcing the 10MB scope contract and naming the
    two growth risks by name. It reports that `events.jsonl` is capped at 2MB per
    node, so five nodes at the cap would spend the entire budget.
  - ADRs: `docs/fleet/adr-node-role-model.md` (the two axes, the four roles, the
    accepted single-management-seat SPOF, norpv1300 left unmanaged) and
    `docs/fleet/adr-edge-device-class.md` (an auth-only device is a capauth device
    class, not a node role).

### Fixed
- **`skfleet node doctor` read an absent inventory as total drift.** `.get("inventory")
  or {}` collapsed ABSENT into EMPTY, so a node that had simply not published yet
  graded as missing every required unit. During a rollout that is every node not
  upgraded. Absent now skips with a note, while a genuinely empty published
  inventory is still graded, since fixing only the first half would have hidden
  real findings.
- **`worker-gpu` declared `stateTier: none` while joining `skfleet-control`.**
  Self-contradictory: `none` means the node holds no SK state, and that folder is
  the fleet store. Corrected to `control-bus`, matching what both design documents
  already said, with a test pinning the general rule that a tier and the folders it
  joins must agree.
- **Build work could be scheduled onto the control box.** The live fleet store
  carried `heavy-build=true` on BOTH `node-41` (20 cores, 739G disk) and
  `node-noroc2027`, the control node, which has 4 cores and under 5G of free disk.
  `scheduler.feasible()` filters on cores and ram only and never looks at disk, so a
  build declaring modest requests but a large real disk footprint could legitimately
  land on the small box and fill its root filesystem. Label removed from the control
  node, with a regression test pinning the consequence using the real measured
  capacity numbers. `node-41` also carried `gpu=true`; `nvidia-smi` fails there, there
  is no `/dev/nvidia*`, and the only display device is Intel Iris Xe integrated
  graphics, so that label was removed too. The GPU box in this fleet is .100.
- **`admission.PRESETS` keys were dead.** They were keyed `node-158`, but
  `paths.self_node_name()` derives the node name from the hostname, so the live
  control node is `node-noroc2027` and `skfleet admit --preset` silently applied
  **nothing** there. Rekeyed to real node names, with `PRESET_ALIASES` keeping the
  old spelling working. The existing test asserted the broken key set, so it was
  pinning the defect rather than catching it.
- **`syncthing_setup._write_stignore()` silently reverted a node's ignore rules.**
  It was an unconditional `write_text()` of the bundled template, so one
  `skcapstone sync setup` reverted that node to whatever the packaged template held.
  The live rules had drifted ~40 lines ahead, and each of those lines is an incident
  someone already paid for (`**/comms/outbox`, the SQLite `-shm`/`-wal` rules,
  `**/memory/chroma`, `(?d)**/*.tmp`). Now non-destructive: union only, back up
  first, no write when already covered. Union is the only safe direction for an
  ignore file, since ignoring less leaks keys and floods the mesh.
- **Docs claimed skcapstone holds no key material. It does.** `SOP.md` §9 and
  `README.md` both declared the maturity tier as
  `T0 / N/A (no key material; delegates identity/crypto to capauth)`. The delegation
  half is true, the "no key material" half is not: `src/skcapstone/tls.py` generates an
  RSA-2048 private key and writes it unencrypted to `~/.skcapstone/tls/daemon.key`
  (0600), `src/skcapstone/sync/vault.py` PGP-encrypts and GPG-detached-signs state
  bundles, and `src/skcapstone/fleet/signing.py` produces and verifies detached capauth
  signatures. The tier stays **T0** (everything is classical), but the false clause is
  gone and §9 now carries the actual per-surface inventory.
- **Docs sent operators to the wrong port.** The SOP asserted `127.0.0.1:7777`
  throughout. On a fleet node the daemon binds a **per-agent** port resolved by
  `_resolve_agent_port` (`lumina` 9383, `opus` 9389, `jarvis` 9391, unknown agents
  9400-9499); the live daemon here answers on **9383** and nothing listens on 7777.
  Two constants named `DEFAULT_PORT` disagree (`daemon.py` 7777 vs `__init__.py` 9383)
  and the CLI imports the latter. §5 now documents the resolution order and how to
  resolve the port instead of assuming it.
- **`SKCAPSTONE_ROOT` documented as the home override.** It is not;
  `SKCAPSTONE_HOME` is. `SKCAPSTONE_ROOT` and `SKCAPSTONE_SHARED_ROOT` are
  backwards-compatible aliases that default to `SKCAPSTONE_HOME`, so setting only
  `SKCAPSTONE_ROOT` silently fails to move anything.
- **Version and release steps were impossible to follow.** §5 said to bump `version`
  in `pyproject.toml` and mirror it in `package.json`. `pyproject.toml` is
  `dynamic = ["version"]` (setuptools-scm, the tag is the version) and there is **no
  `package.json`** in this repo. The quoted `0.13.0` matched nothing (newest tag
  `v0.15.14`). §3/§5/§9 now describe the real flow.
- **`ci.yml` was implied to be a test gate. It runs no tests** (black, ruff, a
  shim-import check, build). The gate is `pytest.yml`. §4 now contrasts the two.
- Console scripts listed as three; there are **five** (`skfleet` and `skoperator` were
  missing). MCP tool count was stated as both "80+" and "125" in the same document.
- Documented that `skcapstone.coordination` / `.card_store` / `.itil` are transparent
  re-export shims over the hard dependency `skcoord`, so patching them here does
  nothing.

### Added
- **`docs-evidence` block + `.github/workflows/docs-check.yml`** (tiers 1,2). Twelve
  executable checks pin the five entry points, both `DEFAULT_PORT` constants, the
  per-agent port map, the loopback-only bind, the `/ping` handler, the TLS key
  inventory, the version source, the skcoord shim, `SKCAPSTONE_HOME`, and the fact
  that `ci.yml` runs no tests. Negative-tested with 25 mutations, all correctly
  non-zero.
- **GFS backup job + staleness monitor** (`gfs_backup.py`). A scheduled backup
  built on the existing `backup.create_backup` primitive with Grandfather-Father-Son
  retention and a health monitor. `select_gfs_retention()` is a pure function that,
  given timestamped artifacts and a `GFSPolicy` (daily/weekly/monthly/yearly counts),
  returns the keep/prune partition using borg/restic union semantics (newest per
  distinct period, per tier); an all-zero policy means "pruning disabled", never
  "delete all". `run_backup_job()` creates an artifact in a configurable dir, prunes
  with hard confinement (only `backup-*.tar.gz` files directly inside the backup dir
  are ever unlinked), and records a `gfs-state.json` sidecar. `check_backup_health()`
  reports `ok`/`stale`/`missing`/`failed` against a freshness threshold. All
  destinations/thresholds are config-driven (`config.yaml` `backup:` block or
  `SKCAPSTONE_BACKUP_*` env vars) with safe defaults (7 daily / 4 weekly / 6 monthly,
  26h threshold). New CLI `skcapstone backup gfs` and `skcapstone backup health`
  (exits non-zero when unhealthy). Zero-arg scheduler entrypoints
  `skcapstone.gfs_backup:run_scheduled_backup` and `:run_backup_monitor` for a
  `type: python` job; `make_backup_monitor_task()` logs and (with
  `SKCAPSTONE_BACKUP_ALERT=1`) fires `sk-alert`. Template systemd units in `systemd/`
  (`skcapstone-gfs-backup{,-monitor}.{service,timer}`) are inert until manually
  installed; install + `jobs.d` wiring documented in `docs/BACKUP.md`. Coexists with
  the operator shell cron (`scripts/skcapstone-gfs-backup.sh`) without touching its
  `skcapstone-state-*` output. Covered by `tests/test_gfs_backup.py` (22 tests).
- **Context-window management in the consciousness loop.** New
  `ContextWindowManager` (`context_window.py`) is wired into `ConsciousnessLoop._process`:
  after each reply it tracks per-sender cumulative token usage and, once a peer's
  history reaches 80% of `ConsciousnessConfig.max_context_tokens` (default `8000`),
  the oldest messages are summarized by the LLM into a single paragraph (keeping the
  4 most recent verbatim) and atomically rewritten. Token counting uses `tiktoken`
  (`cl100k_base`) when installed, else a `len // 4` estimate. The compression summary
  is also persisted as a durable memory (`_store_context_summary_memory`) so nothing
  is lost. Adds `ConversationStore.replace()` for the atomic whole-history rewrite and
  a new `context_stats` MCP tool (per-sender token/message counts, percent of budget,
  last-compressed timestamp), bumping the MCP tool count 124 → 125. The whole check is
  fail-safe: any error is caught and never breaks the loop.
- **Gated desktop notification on consciousness-loop responses.** After generating a
  reply the loop routes through the shared `skcapstone.notifications` path
  (`_notify_response`): title `"Agent response"`, body the first 120 chars. It is
  strictly opt-in via `SKCAPSTONE_DESKTOP_NOTIFY` (default off, checked through
  `desktop_notifications_enabled()`), so background agents never flood the desktop
  tray, and any failure is swallowed. Replaces an ad-hoc raw `notify-send` subprocess.
- **Agent systemd unit hardening.** The per-agent template `skcapstone@.service` (and
  the legacy single-agent unit, the packaged copy under `src/skcapstone/data/systemd/`,
  and the `generate_unit_file()` code path) now ship with `MemoryHigh=3G` /
  `MemoryMax=4G`, exponential restart backoff (`RestartSteps=5` +
  `RestartMaxDelaySec=300`, so restarts ramp 10s → 20s → 40s … capped at 5 min instead
  of a fixed 10s hot-loop), and a crash-loop guard (`StartLimitIntervalSec=1800` +
  `StartLimitBurst=6`) so a persistently failing daemon stops and stays failed inside
  a bounded window. Adds `OnFailure=skcapstone-alert@%i.service`: a new best-effort
  oneshot unit that always writes a visible journal event (tag `skcapstone-alert`,
  priority `err`) and opportunistically pages via `sk-alert`. This encodes the .41
  outage fix (previously hand-applied host state only) into the repo so rebuilt
  machines inherit it.
- **`coord reconcile` command + parity open-count alert.** New `coord reconcile`
  (`--apply`) converges the CardStore fold on the authoritative legacy board via
  append-only, idempotent corrective events (`card_store.reconcile_from_legacy`). The
  `coord parity` soak check now also compares store-served vs legacy open-counts and
  raises a `PARITY ALERT` when the drift exceeds `OPEN_DRIFT_THRESHOLD`, pointing at
  the `coord migrate` → `coord reconcile --apply` repair path.

### Changed
- **Model tier defaults now resolve to backend-verified models.** The default
  `ModelRouterConfig` tier map referenced Ollama names never pulled on the fleet
  (`devstral`, `deepseek-r1:8b`, `qwen3-coder`) which 404'd, and a stale
  `claude-sonnet-4-5` alt. Defaults are re-pointed to models verified live against
  Ollama `/api/tags` (`qwen3.5:4b`, `gemma3:1b`) and the SKGateway `/v1/models`
  catalog (`claude-sonnet-4-6`, `claude-haiku-4-5`, `claude-opus-4-8`).

### Fixed
- **CardStore fold-drift.** The store fold now consumes the two sanctioned legacy
  append-only paths (`coordination/archive/<host>.jsonl` archive index +
  `coordination/card_events/*.jsonl` kanban overlay) as synthesized fold events
  (`load_legacy_mutations`), merged into each card's event stream. Mutations that only
  reached a legacy file (mirror off, or claims/completes recorded pre-cutover) are now
  seen by the fold, so `coord status` no longer overcounts open cards.
- **MCP GTD writes routed through the locked/atomic/deduped skos sink.** `gtd_tools`
  was the last writer using bare `path.write_text` (in-place truncate, no flock, no
  tmp+fsync+os.replace, no whole-store dedupe). `_handle_gtd_capture` now routes
  through `skos.gtd_ingest.capture()` (whole-store `(source, source_ref)` dedupe +
  lock + atomic save) when available; the id-keyed `clarify`/`move`/`done` mutations
  wrap their load-modify-save under the shared `_store_lock()` and persist via the
  atomic saver. Soft-imports skos's exact mechanism (with a local fallback keyed on the
  same lock) so cross-process exclusion with skos holds either way.
- **Repaired pre-existing test failures + wired the memory-promotion truth gate.**
  `fuse_mount.SovereignFS.__init__` no longer crashes with `PosixPath / None` when no
  agent resolves (mirrors `memory_engine._memory_dir` resolution). The memory-promotion
  truth-check gate (`memory_verifier.verify_before_promotion`) is now wired into the
  SHORT_TERM → MID_TERM transition in `memory_engine._promote` / `store()` and
  `PromotionEngine._promote` (fail-open when the backend is unavailable; blocked
  candidates stay in short-term). Test isolation was hardened so the suite reads no
  live `~/.skcapstone` and needs no network, and `daemon._load_components` registers
  the dreaming-job loop reference outside the scheduler-build try-block. Clean
  `pytest -m "not integration and not e2e"` run is green.

## [0.14.0] - 2026-07-03

### Added
- **Per-sender consciousness rate limiting.** The consciousness loop now
  throttles inbound message intake with a thread-safe, per-sender sliding
  window (`_RateLimiter`). Over-limit messages are skipped (logged, never
  crashing the loop); each sender has an isolated window that resets over time,
  and sender identities are normalized before counting. Configurable via new
  `ConsciousnessConfig` keys `rate_limit_enabled` (default `true`),
  `rate_limit_max_messages` (default `20`), and `rate_limit_window_s`
  (default `60.0`); a non-positive `rate_limit_max_messages` disables limiting.
- **Startup pillar-degradation health check + notify.** New
  `skcapstone.health` module (`startup_health_check` / `degraded_pillars`)
  evaluates every pillar's status at startup and emits a single `critical`
  desktop notification (reusing `skcapstone.notifications`) summarizing any
  `DEGRADED` / `ERROR` pillars. Healthy startups (all pillars `ACTIVE` or
  `MISSING`) notify nothing. Wired into `runtime.py`.
- **Message-classification logging + `consciousness classification` CLI.**
  `ConsciousnessMetrics.record_classification()` tracks per-tag counts
  (persisted in daily snapshots and surfaced in `to_dict()` /
  the `/consciousness` endpoint as `classification_usage`). The loop now emits
  an INFO `Classified message` log record (sender, tags, ~tokens, privacy) and
  records the tag distribution — observability only, routing behavior is
  unchanged. New `skcapstone consciousness classification` command shows
  today's tag distribution as a Rich table (with `--json-out`), reading the
  live daemon first and falling back to today's daily metrics file.
- **Recommended GFS backup cron + docs.** New `scripts/skcapstone-gfs-backup.sh`
  writes compressed, checksummed tarballs of the *irreplaceable* `~/.skcapstone`
  state on a Grandfather-Father-Son rotation (14 daily / 8 weekly / 12 monthly /
  2 yearly), excluding the rebuildable vector store + `index.db` and transient
  churn (comms queues, logs, skwhisper cache, media renders) so a ~0.8 GB home
  compresses to ~80 MB and the whole rotation stays a few GB. Includes a 2 GB
  free-space guard (fires `sk-alert` on low disk) and per-file `.sha256`
  sidecars. Optional **off-site 3-2-1 replication**: set `OFFSITE_DEST` in
  `~/.skcapstone/config/backup.env` and each run also `rsync`s the whole
  rotation to another host (best-effort — a failed push alerts but never fails
  the local backup). Documented in [docs/BACKUP.md](docs/BACKUP.md) alongside the
  portable `skcapstone backup` CLI, with a cross-link from
  [docs/HOUSEKEEPING.md](docs/HOUSEKEEPING.md) (backup preserves / housekeeping
  prunes) and a Documentation-table row in the README.
### Changed
- **ITIL → GTD is now a push adapter on the skos `gtd-ingest` port.**
  `itil.py::_gtd_emit()` builds `GtdCapture(source="itil", source_ref=<id>)` and
  routes incidents/problems/changes through `skos.gtd_ingest.capture()` (deduped by
  ID, idempotent), with a legacy fallback if skos isn't importable. Same sev →
  next-action/inbox routing; the store is now unified with all other GTD sources.
  See skos `docs/gtd-ingest-architecture.md` + `docs/gtd-ingest-SOP.md`.

---

## [0.13.0] — 2026-06-16

### Added
- **Legacy & broadcast comms-outbox sweep in housekeeping.** New
  `prune_legacy_comms()` sweeps the v1 outbox layouts that the v2-only
  housekeeping never reached: `~/.skcapstone/comms/outbox/<recipient>/` and
  every `~/.skcapstone/agents/<agent>/comms/outbox/<recipient>/`. Stale
  `*.skc.json` envelopes (>7d) are deleted; a v1 broadcast subdir literally
  named `*` is removed wholesale regardless of age. Wired into
  `run_housekeeping` as the `legacy_comms` target (with dry-run counting via
  `_count_stale_legacy_comms`) and surfaced in the `skcapstone housekeeping`
  CLI table.
- **Weekly housekeeping default job.** A standalone `jobs.d` drop-in
  (`config/jobs.d/housekeeping.yaml`, schedule `0 4 * * 0`) runs
  `skcapstone housekeeping` weekly as a safety net decoupled from the daemon.
  Bundled in package defaults and installed idempotently into
  `~/.skcapstone/config/jobs.d/` on a fresh `init` (never overwrites an
  existing user file).

### Fixed
- Prevents the unbounded profile growth that overheated a Framework 13 laptop
  (462k files in `~/.skcapstone`). Root cause: ~256k stale v1 `recipient="*"`
  presence-broadcast envelopes accumulating in directories literally named
  `*` under the legacy v1 outbox paths, which the existing v2 housekeeping
  never swept.

---

## [0.9.0] — 2026-03-02

### Sprint 15 — Exception Handlers, LLM Retry, Tests, Docs, Systemd, Deps
- Added structured exception handlers across CLI and daemon entrypoints
- Implemented LLM retry logic with exponential back-off in `LLMBridge`
- Expanded test suite: consciousness E2E, cross-package, agent runtime coverage
- Added `systemd` service unit template with watchdog dependency and consciousness flags
- Updated `pyproject.toml` dev dependencies: `pytest-cov>=4.0`, `pytest-asyncio>=0.21`
- Improved inline documentation and docstrings across all pillars

### Sprint 14 — Production Hardening
- ACK (acknowledgement) protocol for reliable SKComm message delivery
- Message deduplication layer prevents duplicate processing under inotify storms
- Input validation hardened on all daemon API endpoints
- Inotify watcher now auto-restarts on `OSError` (inotify limit exceeded)
- Reduced false-positive self-healing triggers via smarter health-check thresholds

### Sprint 13 — CPU Inference Optimization, Daemon E2E, Ollama Fixes
- CPU-only inference path: batching, thread pinning, reduced context window for low-RAM hosts
- End-to-end daemon test: start → send SKComm message → verify LLM response in < 60 s
- Fixed Ollama model-not-found error when model name included `:latest` tag
- `skcapstone daemon start` now waits for Ollama readiness before accepting messages
- `consciousness status` CLI command shows live backends, message counts, and conversation count

### Sprint 12 — Fallback Cascade Fix, llama3.2 FAST Tier, Timeout Scaling
- Fixed `LLMBridge.generate()` fallback cascade — passthrough tier was never reached
- `llama3.2` (2 GB) promoted to primary FAST tier for CPU-only hosts
- Response timeout now scales linearly with model size (configurable via `SKCAPSTONE_TIMEOUT_SCALE`)
- Tailscale transport hostname matching switched to exact match (fixes substring collision)

### Sprint 10–11 — Model Tier Fixes, Context Loader, Exports, Flutter UI
- Three-tier model routing: FAST (`llama3.2`) → STANDARD → CAPABLE (configurable)
- `context_loader.py`: injects agent identity and recent memories into system prompt
- Clean public exports from `skcapstone.__init__` (`ConsciousnessLoop`, `LLMBridge`, etc.)
- Flutter dashboard: agent status card, consciousness badge (online/offline), message feed
- `skcapstone coord` CLI surface: `status`, `claim`, `complete`, `list`

### Sprint 9 — Consciousness Loop, Prompt Adapter, Self-Healing
- `consciousness_loop.py`: autonomous message-processing loop backed by SKComm inotify watcher
- `prompt_adapter.py`: `ModelProfile` + `PromptAdapter` normalise prompts across Ollama model families
- `self_healing.py`: `SelfHealingDoctor` monitors pillars, auto-remediates common faults
- `ConsciousnessConfig` dataclass — YAML-driven configuration for all loop parameters
- `/consciousness` HTTP endpoint exposes live status (backends, counters, conversations)

---

## [0.1.0] — 2025-11-01 (initial release)

### Added
- Core pillar scaffold: identity, memory, trust, security, sync, skills
- `skcapstone status` CLI with Rich table output
- MCP server with `memory_store`, `memory_search`, `coord_status`, `coord_claim` tools
- CapAuth PGP fingerprint identity verification
- Coordination board (YAML-backed): tasks, agents, priorities
- `skcapstone context --format claude-md` for Claude Code integration
