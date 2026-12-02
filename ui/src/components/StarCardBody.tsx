// What the card beside a star says (Mani's 4A): the star, and who can see it and why, or why not.

import { AccessList, type AccessRow } from "@manideep/sky-panels";
import { useMemo } from "react";
import { api } from "../lib/api";
import { ON_LINK } from "../lib/base";
import { keyOf } from "../lib/format";
import { useFetch } from "../lib/useFetch";
import { starCss } from "./sky";
import { Spinner } from "./ui";

export default function StarCardBody({
  id,
  label,
  title,
  onDetails,
}: {
  id: string;
  label: string;
  title: string;
  onDetails: () => void;
}) {
  const access = useFetch((s) => api.access(id, s), id);
  const rows = useMemo(
    (): AccessRow[] =>
      (access.data?.regions ?? []).map((r) => ({
        region: r.region,
        scope: r.scope,
        holders: r.agents.map((a) => ({ name: a.name, status: a.status })),
        sees: r.sees,
        depth: r.everything ? null : r.depth,
        path: r.path,
        line: r.line,
        detail: r.why_not,
        rule: r.rule,
      })),
    [access.data],
  );
  const key = keyOf(id);
  const name = title.startsWith(key) ? title.slice(key.length).trim() || title : title;
  return (
    <>
      <p className="sc-kind">
        <span style={{ color: starCss(label, 0.95) }}>{label}</span> · {key}
      </p>
      <p className="sc-title">{name}</p>
      {access.status === "loading" && !access.data && <Spinner label="Asking who can see it" />}
      {access.status === "error" && <p className="sc-error">Could not ask who can see it: {access.error.message}</p>}
      {access.data && rows.length === 0 && <p className="sc-none">No region holds this yet.</p>}
      <AccessList rows={rows} viewer={ON_LINK ? "agent" : "owner"} paths={false} className="sc-access" />
      <button type="button" className="btn btn-small btn-quiet sc-more" onClick={onDetails}>
        Details and paths
      </button>
    </>
  );
}
