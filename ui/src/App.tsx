import { useEffect, useRef } from "react";
import { ErrorBlock, LoadingBlock } from "./components/ui";
import { api } from "./lib/api";
import { live, useLive, type LiveStatus } from "./lib/live";
import { useLinkInterception, useRoute, type Screen } from "./lib/router";
import { useFetch } from "./lib/useFetch";
import AgentsScreen from "./screens/AgentsScreen";
import BenchScreen from "./screens/BenchScreen";
import GraphScreen from "./screens/GraphScreen";
import ReceiptsScreen from "./screens/ReceiptsScreen";
import WalksScreen from "./screens/WalksScreen";

const NAV: { screen: Screen; href: string; name: string }[] = [
  { screen: "graph", href: "/graph", name: "Graph" },
  { screen: "agents", href: "/agents", name: "Agents" },
  { screen: "walks", href: "/walks", name: "Walks" },
  { screen: "receipts", href: "/receipts", name: "Receipts" },
  { screen: "bench", href: "/bench", name: "Bench" },
];

const LIVE_WORDS: Record<LiveStatus, string> = {
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting",
  offline: "Offline",
};

function LiveBadge() {
  const { status } = useLive();
  return (
    <span className={`live-badge is-${status}`} title="Server-sent events from /api/events">
      <span className="live-dot" aria-hidden="true" />
      <span>{LIVE_WORDS[status]}</span>
    </span>
  );
}

export default function App() {
  useLinkInterception();
  const route = useRoute();
  const schema = useFetch((s) => api.schema(s), "schema");
  const mainRef = useRef<HTMLElement>(null);
  const firstScreen = useRef(true);

  useEffect(() => live.start(), []);

  const screen = route.screen === "missing" && window.location.pathname === "/" ? "graph" : route.screen;
  const current = NAV.find((n) => n.screen === screen);

  useEffect(() => {
    document.title = current ? `${current.name} | Edgewise` : "Not found | Edgewise";
    if (firstScreen.current) {
      firstScreen.current = false;
      return;
    }
    // Move focus to the new screen so keyboard and screen reader users land in it.
    mainRef.current?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [screen, current]);

  const store = schema.data?.store;

  return (
    <div className={`app screen-${screen}`}>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="app-header">
        <a className="brand" href="/graph" aria-label="Edgewise, the graph">
          <svg width="20" height="20" viewBox="0 0 32 32" aria-hidden="true">
            <path d="M8 22 L16 10 L24 22" fill="none" stroke="#8ab4ff" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
            <circle cx="8" cy="22" r="3.2" fill="#338ced" />
            <circle cx="16" cy="10" r="3.2" fill="#e6e8eb" />
            <circle cx="24" cy="22" r="3.2" fill="#00b894" />
          </svg>
          <span>edgewise</span>
        </a>
        <nav className="main-nav" aria-label="Screens">
          <ul>
            {NAV.map((n) => (
              <li key={n.screen}>
                <a href={n.href} aria-current={n.screen === screen ? "page" : undefined}>
                  {n.name}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <div className="store-info">
          {store && (
            <span className="store-name" title={`${store.path}, embeddings ${store.embedding_model}`}>
              {store.name} <span className="mono faint">{store.id}</span>
            </span>
          )}
          <LiveBadge />
        </div>
      </header>

      <main id="main" ref={mainRef} tabIndex={-1}>
        {schema.status === "loading" && !schema.data && <LoadingBlock label="Connecting to the Edgewise API" />}
        {schema.status === "error" && !schema.data && (
          <div className="page">
            <ErrorBlock error={schema.error} onRetry={schema.reload} what="the store" />
          </div>
        )}
        {schema.data && (
          <>
            {screen === "graph" && <GraphScreen route={route} schema={schema.data} />}
            {screen === "agents" && <AgentsScreen schema={schema.data} />}
            {screen === "walks" && <WalksScreen id={route.param} schema={schema.data} />}
            {screen === "receipts" && <ReceiptsScreen />}
            {screen === "bench" && <BenchScreen />}
            {screen === "missing" && (
              <div className="page">
                <h1>Not found</h1>
                <p className="muted">
                  There is no screen at <span className="mono">{window.location.pathname}</span>.{" "}
                  <a className="text-link" href="/graph">
                    Go to the graph
                  </a>
                  .
                </p>
              </div>
            )}
          </>
        )}
      </main>
    </div>
  );
}
