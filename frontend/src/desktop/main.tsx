// The desktop grader's page (DESKTOP_PLAN.md). The local server in backend/app/desktop
// serves it and opens it with the launch token after "#"; every request sends the token
// back. Only the grader is in this bundle. Built by `npm run build:desktop` into
// dist-desktop.
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import { ErrorBoundary } from "../ErrorBoundary";
import GraderApp, { type Shell } from "../grader/GraderApp";
import { setLaunchToken } from "../grader/api";
import { desktopInfo, getSettings, quitDesktop, type DesktopInfo, type SettingsView } from "./desktop";
import Messages from "./Messages";
import Review from "./Review";
import Settings from "./Settings";
import { takeToken } from "./token";
import "../styles.css";

declare global {
  interface Window {
    /** For the launcher's smoke test: ready once the page has reached the server with its token. */
    graderDesktop?: { ready: boolean; problem: string | null };
  }
}

const NO_TOKEN =
  "This page has to be opened by the grader itself. Start Rubric Grader again: it opens its own window.";

const token = takeToken(window.location, window.history, window.sessionStorage);
if (token) setLaunchToken(token);
window.graderDesktop = { ready: false, problem: token ? null : NO_TOKEN };

function Message({ title, text }: { title: string; text: string }) {
  return (
    <div className="g-app">
      <main className="g-main">
        <section className="g-card">
          <h2>{title}</h2>
          <p className="g-muted">{text}</p>
        </section>
      </main>
    </div>
  );
}

function Desktop() {
  const [info, setInfo] = useState<DesktopInfo | null>(null);
  const [problem, setProblem] = useState<string | null>(token ? null : NO_TOKEN);
  const [stopped, setStopped] = useState(false);
  const [settings, setSettings] = useState<SettingsView | null>(null);

  useEffect(() => {
    if (!token) return;
    desktopInfo()
      .then((i) => {
        setInfo(i);
        window.graderDesktop = { ready: true, problem: null };
        getSettings().then(setSettings).catch(() => undefined);
      })
      .catch((e: unknown) => {
        const message = e instanceof Error ? e.message : String(e);
        setProblem(message);
        window.graderDesktop = { ready: false, problem: message };
      });
  }, []);

  if (stopped) return <Message title="The grader has stopped" text="You can close this tab." />;
  if (problem) return <Message title="The grader cannot open here" text={problem} />;
  if (!info) return null;
  const g = settings?.grading;
  const shell: Shell = {
    version: info.version,
    dataFolder: info.data_folder,
    onQuit: info.can_quit ? () => void quitDesktop().finally(() => setStopped(true)) : undefined,
    openSettings: info.needs_setup,
    confirmLeave: info.mode === "browser",
    runDefaults: g ? { k: g.votes, effort: g.effort, concurrency: g.parallel } : undefined,
    review: (args) => <Review {...args} />,
    messages: (args) => <Messages {...args} mode={info.mode} />,
    settings: (close, changed) => (
      <Settings
        dataFolder={info.data_folder}
        onClose={close}
        onChanged={(s) => {
          setSettings(s);
          changed();
        }}
      />
    ),
  };
  return <GraderApp shell={shell} />;
}

createRoot(document.getElementById("root")!).render(
  <ErrorBoundary>
    <Desktop />
  </ErrorBoundary>,
);
