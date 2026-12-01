import { useEffect, useState, type ReactNode } from "react";
import type { ApiError } from "../lib/api";
import { fullTime, isoAttr, relTime, shortTime } from "../lib/format";
import { labelStyle, shapeSvgPath, STATUS } from "../lib/visual";

// Small pieces shared by every screen.

export function LabelIcon({ label, size = 14, faded = false }: { label: string; size?: number; faded?: boolean }) {
  const st = labelStyle(label);
  const r = size * 0.36;
  const c = size / 2;
  const ring = st.shape === "ring";
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      aria-hidden="true"
      className="label-icon"
      style={{ opacity: faded ? 0.45 : 1 }}
    >
      <path
        d={shapeSvgPath(st.shape, c, c, ring ? r * 0.85 : r)}
        fill={ring ? "none" : st.color}
        stroke={st.color}
        strokeWidth={ring ? 1.8 : 0}
      />
    </svg>
  );
}

export function LabelBadge({ label }: { label: string }) {
  return (
    <span className="label-badge">
      <LabelIcon label={label} size={12} />
      {label}
    </span>
  );
}

export type Tone = "good" | "warning" | "serious" | "critical" | "neutral";

const TONE_ICON: Record<Tone, ReactNode> = {
  good: <path d="M3.5 8.5 6.5 11.5 12.5 4.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />,
  warning: (
    <>
      <path d="M8 2.5 14 13H2Z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
      <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="8" cy="11.3" r="0.9" fill="currentColor" />
    </>
  ),
  serious: (
    <>
      <circle cx="8" cy="8" r="5.6" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M4.2 11.8 11.8 4.2" stroke="currentColor" strokeWidth="1.6" />
    </>
  ),
  critical: <path d="M4.5 4.5 11.5 11.5M11.5 4.5 4.5 11.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />,
  neutral: <circle cx="8" cy="8" r="3" fill="currentColor" />,
};

export function ToneIcon({ tone, size = 14 }: { tone: Tone; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" className="tone-icon">
      {TONE_ICON[tone]}
    </svg>
  );
}

/** A status in words, with an icon and a color. Never color alone. */
export function StatusTag({ tone, children, title }: { tone: Tone; children: ReactNode; title?: string }) {
  return (
    <span className="status-tag" style={{ color: STATUS[tone] }} title={title}>
      <ToneIcon tone={tone} />
      <span className="status-text">{children}</span>
    </span>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span className="spinner-wrap" role="status">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

export function LoadingBlock({ label = "Loading" }: { label?: string }) {
  return (
    <div className="state-block">
      <Spinner label={label} />
    </div>
  );
}

export function ErrorBlock({ error, onRetry, what }: { error: ApiError; onRetry?: () => void; what: string }) {
  const down = error.status === 0;
  return (
    <div className="state-block state-error" role="alert">
      <StatusTag tone="critical">{down ? "The API is not answering" : `Could not load ${what}`}</StatusTag>
      <p className="muted">
        {down ? (
          <>
            Start it from the repo with <code>edgewise ui</code>, then try again.
          </>
        ) : (
          error.message
        )}
      </p>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function EmptyBlock({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state-block state-empty">
      <p className="empty-title">{title}</p>
      {children && <div className="muted">{children}</div>}
    </div>
  );
}

/** Re-render every `ms` so relative times stay current. */
export function useNow(ms = 30000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(t);
  }, [ms]);
  return now;
}

export function RelTime({ t, now }: { t: string | number; now?: number }) {
  return (
    <time dateTime={isoAttr(t)} title={fullTime(t)}>
      {relTime(t, now)}
    </time>
  );
}

export function ClockTime({ t }: { t: string | number }) {
  return (
    <time dateTime={isoAttr(t)} title={fullTime(t)}>
      {shortTime(t)}
    </time>
  );
}

export function Eyebrow({ children, as: Tag = "p" }: { children: ReactNode; as?: "p" | "h2" | "h3" | "span" }) {
  return <Tag className="eyebrow">{children}</Tag>;
}
