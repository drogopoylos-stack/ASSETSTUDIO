import { useState } from "react";
import AssetBrowser from "../components/AssetBrowser";
import CatalogCleanup from "../components/CatalogCleanup";

// Every 3D model, by game. Pictures and videos are on the Media tab.
export default function Catalog() {
  const [cleanup, setCleanup] = useState(false);
  return cleanup
    ? <CatalogCleanup onClose={() => setCleanup(false)} />
    : <AssetBrowser kind="models" onCleanup={() => setCleanup(true)} />;
}
