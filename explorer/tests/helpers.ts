// Shared test setup: Relate's WebAssembly build in Node, loaded with the committed demo bundle.

import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { initSync, RelateDb } from "@relate/relate-wasm";
import { loadBundle, RelateWasm, type Bundle } from "../src/engine/relate.ts";
import { Schema } from "../src/engine/schema.ts";

export const HERE = dirname(fileURLToPath(import.meta.url));
export const EXPLORER = resolve(HERE, "..");
export const REPO = resolve(EXPLORER, "..");

let initialized = false;

export function relateDb(): RelateDb {
  if (!initialized) {
    const wasm = readFileSync(join(EXPLORER, "node_modules/@relate/relate-wasm/relate_bg.wasm"));
    initSync({ module: wasm });
    initialized = true;
  }
  return new RelateDb();
}

export function demoBundle(): Bundle {
  return JSON.parse(readFileSync(join(EXPLORER, "public/demo.bundle.json"), "utf8")) as Bundle;
}

export function demoEngine(): { db: RelateWasm; schema: Schema; bundle: Bundle } {
  const bundle = demoBundle();
  const db = new RelateWasm(relateDb());
  loadBundle(db, bundle);
  return { db, schema: new Schema(bundle.schema), bundle };
}

/** What the Python engine says, for the parity test: EDGEWISE_PARITY names a file, or Python writes one. */
export function pythonParity(): unknown {
  const given = process.env.EDGEWISE_PARITY;
  if (given) return JSON.parse(readFileSync(given, "utf8"));
  const python = process.env.EDGEWISE_PYTHON ?? join(REPO, ".venv/bin/python");
  const out = join(mkdtempSync(join(tmpdir(), "edgewise-parity-")), "parity.json");
  execFileSync(python, ["-m", "edgewise.explorer_export", "parity", "--out", out], { cwd: REPO, stdio: "inherit" });
  return JSON.parse(readFileSync(out, "utf8"));
}
