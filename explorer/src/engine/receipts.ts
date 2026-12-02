// The page's receipt log. Each entry has the shape of a Ratchet RESULT entry (ratchet_core.build_entry
// with store_raw_args): the receipt body as canonical JSON in args_digest, chained by
// entry_hash = sha256(canonical_json({...entry, prev_hash})). Editing, dropping or reordering an entry
// breaks the chain, and `verify` finds where.
//
// A public page holds no Ratchet token, so entries are marked unsigned: token_id is "unsigned".

import { canonicalJson } from "./py.ts";
import { sha256Hex } from "./sha256.ts";

export const GENESIS_HASH = "0".repeat(64);
export const UNSIGNED = "unsigned";

export interface ReceiptEntry {
  timestamp: number;
  delegation_chain: string[];
  tool_name: string;
  args_digest: string;
  resource: string | null;
  decision: "RESULT";
  reason_code: string;
  token_id: string;
  prev_hash: string;
  entry_hash: string;
}

export function entryHash(prevHash: string, body: Omit<ReceiptEntry, "prev_hash" | "entry_hash">): string {
  return sha256Hex(canonicalJson({ ...body, prev_hash: prevHash }));
}

export class ReceiptLog {
  readonly entries: ReceiptEntry[] = [];
  readonly agentUri: string;
  readonly resource: string;
  private readonly clock: () => number;

  constructor(agentUri: string, resource: string, clock: () => number = () => Date.now() / 1000) {
    this.agentUri = agentUri;
    this.resource = resource;
    this.clock = clock;
  }

  lastHash(): string {
    return this.entries.length ? (this.entries[this.entries.length - 1] as ReceiptEntry).entry_hash : GENESIS_HASH;
  }

  append(tool: string, body: Record<string, unknown>, reason: string): ReceiptEntry {
    const prev = this.lastHash();
    const fields = {
      timestamp: this.clock(),
      delegation_chain: [this.agentUri],
      tool_name: tool,
      args_digest: canonicalJson(body),
      resource: this.resource,
      decision: "RESULT" as const,
      reason_code: reason,
      token_id: UNSIGNED,
    };
    const entry: ReceiptEntry = { ...fields, prev_hash: prev, entry_hash: entryHash(prev, fields) };
    this.entries.push(entry);
    return entry;
  }

  /** The receipt body of an entry. */
  static body(entry: ReceiptEntry): Record<string, unknown> {
    return JSON.parse(entry.args_digest) as Record<string, unknown>;
  }

  /** Replay the chain. Returns the index of the first entry that does not hold, or null. */
  verify(): number | null {
    let prev = GENESIS_HASH;
    for (const [i, e] of this.entries.entries()) {
      const { prev_hash, entry_hash, ...fields } = e;
      if (prev_hash !== prev || entryHash(prev, fields) !== entry_hash) return i;
      prev = entry_hash;
    }
    return null;
  }
}
