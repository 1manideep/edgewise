// The worlds the page opens by URL (?world=relate), checked against the Python engine where their
// bundles have been exported. The relate world's bundle is built from a store that is not committed
// (the snapshot behind it is fetched, not committed), so without it these tests are skipped; with it,
// every role grant's region must be the one Python stored: the same id, the same members, and exactly
// the planted items its role may see.
//
//   python -m edgewise.explorer_export bundle --world relate --out explorer/public/relate.bundle.json

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { loadBundle, RelateWasm, type Bundle } from "../src/engine/relate.ts";
import { ensure, membersDigest, openRegion } from "../src/engine/regions.ts";
import { Schema } from "../src/engine/schema.ts";
import { compileScope } from "../src/engine/scope.ts";
import { EXPLORER, REPO, relateDb } from "./helpers.ts";

interface Manifest {
  source: { repo: string; sha: string };
  graph_digest: string;
  schema_digest: string;
  counts: { total_nodes: number; total_relationships: number };
  planted: { ids: string[] };
  regions: Record<string, { region: string; members: number; members_digest: string; planted: string[] }>;
}

const RELATE_BUNDLE = join(EXPLORER, "public/relate.bundle.json");
const RELATE_MANIFEST = join(REPO, "data/relate-repo/manifest.json");
const skip = existsSync(RELATE_BUNDLE) ? false : "no public/relate.bundle.json (export it from data/relate-repo.rl)";

describe("the relate world", { skip }, () => {
  test("every role grant's region is the one Python stored, planted items included", () => {
    const bundle = JSON.parse(readFileSync(RELATE_BUNDLE, "utf8")) as Bundle;
    const manifest = JSON.parse(readFileSync(RELATE_MANIFEST, "utf8")) as Manifest;
    const db = new RelateWasm(relateDb());
    const load = loadBundle(db, bundle);
    assert.equal(load.nodes, manifest.counts.total_nodes);
    assert.equal(load.edges, manifest.counts.total_relationships);
    assert.deepEqual(bundle.questions, [], "the relate world has no written questions");
    const schema = new Schema(bundle.schema);
    const planted = new Set(manifest.planted.ids);
    assert.deepEqual(
      bundle.scopes.map((s) => s.scope.id).sort(),
      Object.keys(manifest.regions).sort(),
      "the bundle carries every role grant",
    );
    for (const { scope: json } of bundle.scopes) {
      const python = manifest.regions[json.id];
      assert.ok(python, `the manifest has no region for ${json.id}`);
      const scope = compileScope(json, schema);
      assert.equal(scope.regionId, python.region, json.id);
      const [region] = ensure(db, schema, scope);
      const [, ids] = openRegion(db, scope);
      assert.equal(region.members, python.members, json.id);
      assert.equal(membersDigest(ids), python.members_digest, json.id);
      assert.deepEqual([...ids].filter((id) => planted.has(id)).sort(), python.planted, json.id);
    }
  });

  test("the world block says what the page holds, as the manifest records it", () => {
    const bundle = JSON.parse(readFileSync(RELATE_BUNDLE, "utf8")) as Bundle;
    const manifest = JSON.parse(readFileSync(RELATE_MANIFEST, "utf8")) as Manifest;
    const world = bundle.world;
    assert.ok(world, "a relate bundle carries its world block (explorer_export bundle --world relate)");
    assert.equal(world.format, "edgewise-explorer-world/1");
    assert.equal(world.source.repo, manifest.source.repo);
    assert.equal(world.source.sha, manifest.source.sha);
    assert.equal(world.graph_digest, manifest.graph_digest);
    assert.equal(world.schema_digest, manifest.schema_digest);
    assert.deepEqual(world.counts, { nodes: manifest.counts.total_nodes, relationships: manifest.counts.total_relationships });
    assert.deepEqual(
      world.planted.map((p) => p.id),
      [...manifest.planted.ids].sort(),
    );
    for (const p of world.planted) assert.ok(p.title.startsWith("[PLANTED]"), p.id);
    for (const [role, want] of Object.entries(manifest.regions)) {
      assert.deepEqual(world.roles[role], {
        region: want.region,
        members: want.members,
        members_digest: want.members_digest,
        planted: want.planted,
      });
    }
    // The open link is the world's, not one of the page's roles: every label, every link both ways.
    const schema = new Schema(bundle.schema);
    assert.ok(!bundle.scopes.some((s) => s.scope.id === world.open.scope.id));
    assert.equal(world.open.scope.id, "open");
    assert.deepEqual(world.open.scope.labels, [...schema.labels.keys()]);
    assert.ok(Object.values(world.open.scope.relationships).every((way) => way === "both"));
    assert.equal(Object.keys(world.open.scope.relationships).length, schema.relationships.size);
    assert.equal(world.open.scope.region ?? null, null);
    assert.deepEqual(world.open.scope.limits, bundle.scopes[0]?.scope.limits);
  });
});
