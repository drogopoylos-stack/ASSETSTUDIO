import AssetBrowser from "../components/AssetBrowser";

// The pictures and videos the Studio made. The 3D models have the Catalog to themselves.
export default function Media() {
  return <AssetBrowser kind="media" />;
}
