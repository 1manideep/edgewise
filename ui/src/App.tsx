import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ErrorBlock, LoadingBlock } from "./components/ui";
import { api, type SchemaResponse } from "./lib/api";
import { ON_LINK, stripBase, withBase } from "./lib/base";
import { storeName } from "./lib/format";
import { live, useLive, type LiveStatus } from "./lib/live";
import { useLinkInterception, useRoute, type Screen } from "./lib/router";
import { useFetch } from "./lib/useFetch";
import AgentsScreen from "./screens/AgentsScreen";
import BenchScreen from "./screens/BenchScreen";
import GraphScreen from "./screens/GraphScreen";
import ReceiptsScreen from "./screens/ReceiptsScreen";
import WalksScreen from "./screens/WalksScreen";

// On a link's pages the screens are that link's own: its grant's part of the graph, its agent, its
// walks and receipts. The bench reads the whole store, so it is the owner's alone.
interface NavItem {
  screen: Screen;
  href: string;
  name: string;
  note: string;
}

const NAV: NavItem[] = ([
  { screen: "graph", href: "/graph", name: "Graph", note: ON_LINK ? "The store, as this link sees it" : "The store, seen through a grant" },
  { screen: "agents", href: "/agents", name: "Agents", note: ON_LINK ? "The agent this link is" : "Who holds which grant" },
  { screen: "walks", href: "/walks", name: "Walks", note: "Each question, step by step" },
  { screen: "receipts", href: "/receipts", name: "Receipts", note: ON_LINK ? "This link's receipts and the chain" : "The audit log and its chain" },
  { screen: "bench", href: "/bench", name: "Bench", note: "The latest measured run" },
] satisfies NavItem[])
  .filter((n) => !(ON_LINK && n.screen === "bench"))
  .map((n) => ({ ...n, href: withBase(n.href) }));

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

/** A concave corner in the frame's ink, where a bite meets the surface. */
function Fillet({ className }: { className: string }) {
  return (
    <svg className={`fillet ${className}`} width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
      <path d="M0 0H22A22 22 0 0 0 0 22Z" />
    </svg>
  );
}

/** The tabs: words only, in a curved notch cut into the top of the surface. The one you are on turns
 * white, with a glowing line under it that slides between tabs. */
function Tabs({ screen }: { screen: Screen }) {
  const midRef = useRef<HTMLDivElement>(null);
  const [line, setLine] = useState<{ x: number; w: number } | null>(null);
  const placed = useRef(false);

  useLayoutEffect(() => {
    const mid = midRef.current;
    if (!mid) return;
    const place = () => {
      const a = mid.querySelector<HTMLAnchorElement>('a[aria-current="page"]');
      setLine(a ? { x: a.offsetLeft, w: a.offsetWidth } : null);
    };
    place();
    const ro = new ResizeObserver(place);
    ro.observe(mid);
    void document.fonts?.ready.then(place);
    return () => ro.disconnect();
  }, [screen]);

  useEffect(() => {
    if (line) placed.current = true;
  }, [line]);

  return (
    <nav className="notch" aria-label="Screens">
      <svg className="shoulder" viewBox="0 0 44 56" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 0C24 0 20 56 44 56V0Z" />
      </svg>
      <div className="notch-mid" ref={midRef}>
        <ul className="tabwords">
          {NAV.map((n) => (
            <li key={n.screen}>
              <a className="tab" href={n.href} aria-current={n.screen === screen ? "page" : undefined}>
                {n.name}
              </a>
            </li>
          ))}
        </ul>
        {line && (
          <span
            className={`wordline ${placed.current ? "is-placed" : ""}`}
            aria-hidden="true"
            style={{ transform: `translateX(${line.x}px)`, width: line.w }}
          />
        )}
      </div>
      <svg className="shoulder is-right" viewBox="0 0 44 56" preserveAspectRatio="none" aria-hidden="true">
        <path d="M44 0C20 0 24 56 0 56V0Z" />
      </svg>
    </nav>
  );
}

/** The menu: hidden in the frame until ☰ is pressed, then it slides in and pushes the page over. */
function Drawer({
  open,
  screen,
  store,
  onClose,
}: {
  open: boolean;
  screen: Screen;
  store: SchemaResponse["store"] | undefined;
  onClose: () => void;
}) {
  const { status } = useLive();
  return (
    <aside id="menu" className={`drawer ${open ? "is-open" : ""}`} aria-label="Menu" inert={!open}>
      <p className="drawer-brand">
        edgewise<span className="brand-dot" aria-hidden="true" />
      </p>
      <p className="drawer-kicker">Screens</p>
      <ol className="drawer-nav">
        {NAV.map((n, i) => (
          <li key={n.screen}>
            <a href={n.href} aria-current={n.screen === screen ? "page" : undefined} onClick={onClose}>
              <span className="dn" aria-hidden="true">
                {String(i + 1).padStart(2, "0")}
              </span>
              <span className="dtext">
                <span className="dname">{n.name}</span>
                <span className="dnote">{n.note}</span>
              </span>
            </a>
          </li>
        ))}
      </ol>
      {store && (
        <>
          <p className="drawer-kicker">Store</p>
          <dl className="drawer-facts">
            <div>
              <dt>Name</dt>
              <dd>{storeName(store)}</dd>
            </div>
            <div>
              <dt>Id</dt>
              <dd className="mono">{store.id}</dd>
            </div>
            <div>
              <dt>Embeddings</dt>
              <dd className="mono">{store.embedding_model}</dd>
            </div>
            {store.path && (
              <div>
                <dt>File</dt>
                <dd className="mono">{store.path}</dd>
              </div>
            )}
          </dl>
        </>
      )}
      <p className="drawer-kicker">Events</p>
      <p className="drawer-live">
        <span className={`live-badge is-${status}`}>
          <span className="live-dot" aria-hidden="true" />
          <span>{LIVE_WORDS[status]}</span>
        </span>
        <span className="dnote">New steps and receipts arrive as agents work.</span>
      </p>
      <p className="drawer-foot">Read only. Nothing here changes the store.</p>
    </aside>
  );
}

export default function App() {
  useLinkInterception();
  const route = useRoute();
  const schema = useFetch((s) => api.schema(s), "schema");
  const mainRef = useRef<HTMLElement>(null);
  const menuBtnRef = useRef<HTMLButtonElement>(null);
  const firstScreen = useRef(true);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => live.start(), []);

  const routed = ON_LINK && route.screen === "bench" ? "missing" : route.screen;
  const screen = routed === "missing" && stripBase(window.location.pathname) === "/" ? "graph" : routed;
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

  const closeMenu = useCallback((refocus: boolean) => {
    setMenuOpen(false);
    if (refocus) menuBtnRef.current?.focus();
  }, []);

  // Escape closes the menu; opening it moves focus to the screen you are on.
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeMenu(true);
    };
    document.addEventListener("keydown", onKey);
    document.querySelector<HTMLAnchorElement>('.drawer a[aria-current="page"]')?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen, closeMenu]);

  const store = schema.data?.store;

  return (
    <div className={`app screen-${screen} ${menuOpen ? "menu-open" : ""}`}>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <Drawer open={menuOpen} screen={screen} store={store} onClose={() => closeMenu(false)} />
      <div className="surface">
        <header className="topbar">
          <div className="bite">
            <button
              ref={menuBtnRef}
              type="button"
              className="menu-btn"
              aria-expanded={menuOpen}
              aria-controls="menu"
              aria-label={menuOpen ? "Close the menu" : "Open the menu"}
              onClick={() => (menuOpen ? closeMenu(false) : setMenuOpen(true))}
            >
              <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
                {menuOpen ? (
                  <path d="M4.5 4.5l9 9M13.5 4.5l-9 9" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
                ) : (
                  <path d="M3 5.5h12M3 9h12M3 12.5h12" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
                )}
              </svg>
            </button>
          </div>
          <Fillet className="beside-bite" />
          <Fillet className="under-bite" />
          <a className="brand" href={withBase("/graph")} aria-label="Edgewise, the graph">
            <span className="brand-word">
              edgewise<span className="brand-dot" aria-hidden="true" />
            </span>
            {store && (
              <span className="brand-store" title={`${store.path ? `${store.path}, ` : ""}embeddings ${store.embedding_model}`}>
                {storeName(store)}
              </span>
            )}
          </a>
          <Tabs screen={screen} />
          <div className="rbite">
            <LiveBadge />
          </div>
          <Fillet className="beside-rbite" />
          <Fillet className="under-rbite" />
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
                  <header className="screen-head">
                    <h1>Not found</h1>
                    <p className="lede">
                      There is no screen at <span className="mono">{stripBase(window.location.pathname)}</span>.{" "}
                      <a className="text-link" href={withBase("/graph")}>
                        Go to the graph
                      </a>
                      .
                    </p>
                  </header>
                </div>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
