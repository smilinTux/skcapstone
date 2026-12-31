- `codex_setup`: `ensure_codex_setup` and `ensure_pi_setup` no longer write the
  managed block through a symlinked `AGENTS.md` (for example
  `~/.codex/AGENTS.md -> ~/AGENTS.md`), and `check_codex_setup` accepts that link
  as configured. Before, the next register or doctor run appended the block to the
  node's shared instructions file.
