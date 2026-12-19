"use client";

import { useEffect } from "react";

export default function PwaRegister() {
  useEffect(() => {
    if (typeof window === "undefined" || !("serviceWorker" in navigator)) {
      return;
    }

    const registerSw = () => {
      navigator.serviceWorker
        .register("/sw.js", { updateViaCache: "none" })
        .then((reg) => {
          reg.update().catch(() => {});
          console.log("[KAI PWA] Service Worker active, scope:", reg.scope);
        })
        .catch((err) => {
          console.warn("[KAI PWA] Service Worker registration error:", err);
        });
    };

    if (document.readyState === "complete") {
      registerSw();
      return;
    }

    window.addEventListener("load", registerSw);
    return () => window.removeEventListener("load", registerSw);
  }, []);

  return null;
}
