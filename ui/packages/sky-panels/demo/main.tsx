// The demo: each panel with made-up data, unstyled, for the owner and for an agent.

import { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import { AccessList, RegionPicker, RoutePath, type AccessRow } from "../src/index.ts";

const path = {
  nodes: ["Project:QRY", "Ticket:QRY-7", "Decision:D-07"],
  edges: [
    ["Ticket:QRY-7", "IN_PROJECT", "Project:QRY"],
    ["Decision:D-07", "DECIDED_IN", "Ticket:QRY-7"],
  ] as const,
};
const rows: AccessRow[] = [
  { region: "claude-code@1", scope: "claude-code", holders: [{ name: "claude-code" }], sees: true, depth: 2, path },
  { region: "chatgpt@2", scope: "chatgpt", holders: [{ name: "chatgpt" }], sees: false, rule: "direction", line: "Every way in follows CITES against the direction the rule allows." },
  { region: "gemini@3", scope: "gemini", holders: [{ name: "gemini" }], sees: false, rule: "label", line: "The rule leaves out every Decision." },
];

function Demo() {
  const [region, setRegion] = useState<string | null>("");
  return (
    <main>
      <h1>Sky panels</h1>
      <RegionPicker regions={rows.map((r) => ({ id: r.region, name: r.scope, count: 100 }))} value={region} onChange={setRegion} />
      <h2>The owner</h2>
      <AccessList rows={rows} viewer="owner" onPick={(id) => console.log(id)} />
      <h2>Claude Code</h2>
      <AccessList rows={rows} viewer="agent" />
      <h2>A path</h2>
      <RoutePath route={path} />
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Demo />
  </StrictMode>,
);
