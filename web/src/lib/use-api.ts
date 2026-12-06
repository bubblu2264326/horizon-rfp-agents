"use client";

import { useEffect, useState } from "react";
import { api, type AppConfig, type Health, type RfpDoc } from "./api";

/** Fetch once per page load and share the answer between components; retry on the next mount if it failed. */
function shared<T>(load: () => Promise<T>) {
  let p: Promise<T> | null = null;
  return () => {
    p ??= load().catch((e) => {
      p = null;
      throw e;
    });
    return p;
  };
}

const configOnce = shared(() => api.config());
const rfpOnce = shared(() => api.rfp());

export function useConfig() {
  const [cfg, setCfg] = useState<AppConfig | null>(null);
  useEffect(() => {
    configOnce().then(setCfg, () => {});
  }, []);
  return cfg;
}

export function useRfp() {
  const [rfp, setRfp] = useState<RfpDoc | null>(null);
  useEffect(() => {
    rfpOnce().then(setRfp, () => {});
  }, []);
  return rfp;
}

/** API health with its backends, polled slowly so the indicator notices a restart. */
export function useHealth(everyMs = 30000) {
  const [health, setHealth] = useState<Health | null>(null);
  const [down, setDown] = useState(false);
  useEffect(() => {
    let live = true;
    const tick = () =>
      api.health().then(
        (h) => live && (setHealth(h), setDown(false)),
        () => live && setDown(true),
      );
    tick();
    const t = setInterval(tick, everyMs);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [everyMs]);
  return { health, down };
}
