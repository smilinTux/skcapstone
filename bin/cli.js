#!/usr/bin/env node
/**
 * CLI bridge: forwards every argument, unchanged and without a shell, to the
 * Python `skcapstone` CLI (pip install skcapstone).
 * Usage: skcapstone-js --help
 */

const { spawnSync } = require("child_process");

const r = spawnSync("skcapstone", process.argv.slice(2), { stdio: "inherit" });
if (r.error) {
  if (r.error.code === "ENOENT") {
    console.error("skcapstone not found on PATH. Install the Python package: pip install skcapstone");
    process.exit(127);
  }
  throw r.error;
}
process.exit(r.status === null ? 1 : r.status);
