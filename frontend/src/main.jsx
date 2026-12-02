import React from "react";
import ReactDOM from "react-dom/client";
// Self-hosted fonts (design brief: island bandwidth — no CDN)
import "@fontsource/barlow-condensed/600.css";
import "@fontsource/barlow-condensed/700.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/ibm-plex-mono/600.css";
import App from "./App.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
import { PREFIX, enableThemes, loadBrand } from "./brand.js";
import "./index.css";

// The Projects app wears the seasonal theme; the other apps do not ask.
enableThemes();
loadBrand();

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {/* Last resort: a crash anywhere used to leave a white page with nothing
        to report. It now shows what broke (owner 2026-09-09). */}
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);

// Planet Desktop: register the service worker that makes the app installable
// (own window + Dock icon) and delivers desktop push. Served by Django at
// /sw.js with Service-Worker-Allowed:/ — the Vite dev server has no such
// route, so only the built app registers.
// A sister instance under a path prefix has no worker of its own yet.
if (import.meta.env.PROD && !PREFIX && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
      /* installability is a progressive enhancement — ignore failures */
    });
  });
}
