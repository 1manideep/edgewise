# Edgewise on Relate 1.6.0, on the final build: the briefs (Dec 10)

The counted runs were measured on Relate 1.5.0. These proofs show that every brief Edgewise hands an agent
under Relate 1.6.0 is byte-identical to the one the final build of Dec 10 hands under Relate 1.5.0.

- **The 1.5.0 side:** commit `e58838f`, the final build of Dec 10, with `relate-db` 1.5.0 and stores Relate
  1.5.0 built.
- **The 1.6.0 side:** commit `3f55793`, the final build moved to Relate 1.6.0, with `relate-db` 1.6.0 and stores
  Relate 1.6.0 built: world v2 compacted (11,309,056 bytes, SHA-256 `88891446…`, the release asset
  `demo-data-v2-r16`) and Relate's repository (44,843,008 bytes).
- **Stores:** every store was copied before it was opened, and every source store was byte-identical
  afterwards.
- **Run:** Dec 10, 19:42 to 19:44 UTC.
- **Command:** [`command.txt`](command.txt). Every number: [`briefs.json`](briefs.json).

| Part | What | Result |
|---|---|---|
| 1 | World v2 briefs | All 120 identical to the frozen 1.5.0 digests. `freeze_brief_digests --check` printed the same lines on both sides: 2 differences each, the 2 golden files added after the freeze. |
| 2 | Briefs on Relate's own repository | All 320 identical (80 DEV questions, 4 roles). Graph digest and each role's region the same on both sides. |
