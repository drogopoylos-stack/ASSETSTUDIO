import React from "react";
import ReactDOM from "react-dom/client";
import { ModelViewerElement } from "@google/model-viewer";
import App from "./App";
import "./index.css";
import { connectWS } from "./api/ws";
import { initSkin, initTheme } from "./theme";
import { mirrorUiPrefs, seedUiPrefs } from "./uiPrefs";
import { installIdleMotion } from "./idleMotion";

// The games' models are packed with meshopt and KTX2, and <model-viewer> opens neither until it is
// told where the decoders are. It bundles the meshopt one but only switches it on after "loading" a
// script, so an empty one does; the KTX2 transcoder is copied into dist (scripts/copy-three.mjs).
Object.assign(ModelViewerElement, {
  meshoptDecoderLocation: "data:text/javascript,",
  ktx2TranscoderLocation: "/vendor/basis/",
});

initTheme();
initSkin();
connectWS();
// A new PC takes the UI preferences its settings brought with it; the desktop app keeps them
// current in settings.json. See uiPrefs.ts.
seedUiPrefs();
mirrorUiPrefs();
installIdleMotion();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
