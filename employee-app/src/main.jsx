import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import Home from "./Home.jsx";
import WorkerScreen from "./Worker.jsx";
import Board from "./Board.jsx";
import Manager from "./Manager.jsx";
import "./styles.css";

// Tiny hash router: #/worker/w1, #/board, #/manager
function useRoute() {
  const [hash, setHash] = useState(location.hash || "#/");
  useEffect(() => {
    const on = () => setHash(location.hash || "#/");
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  return hash.replace(/^#/, "").split("/").filter(Boolean);
}

function App() {
  const [page, arg] = useRoute();
  if (page === "worker" && arg) return <WorkerScreen workerId={arg} />;
  if (page === "board") return <Board />;
  if (page === "manager") return <Manager />;
  return <Home />;
}

if ("serviceWorker" in navigator && import.meta.env.PROD) navigator.serviceWorker.register("/sw.js").catch(() => {});
createRoot(document.getElementById("root")).render(<App />);
