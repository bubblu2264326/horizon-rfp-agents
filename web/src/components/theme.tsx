"use client";

import { Moon, Sun } from "lucide-react";
import { useSyncExternalStore } from "react";
import { Toaster } from "sonner";
import { cn } from "@/lib/ui";

export type Theme = "dark" | "light";
import { THEME_KEY as KEY } from "@/lib/theme-boot";

function current(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function subscribe(onChange: () => void) {
  const obs = new MutationObserver(onChange);
  obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  const onStorage = (e: StorageEvent) => {
    if (e.key === KEY && (e.newValue === "light" || e.newValue === "dark")) document.documentElement.dataset.theme = e.newValue;
  };
  window.addEventListener("storage", onStorage);
  return () => {
    obs.disconnect();
    window.removeEventListener("storage", onStorage);
  };
}

/** The active theme, kept in step with the <html data-theme> attribute (changed by the toggle or another tab). */
export function useTheme(): [Theme, (t: Theme) => void] {
  const theme = useSyncExternalStore<Theme>(subscribe, current, () => "dark");
  const setTheme = (t: Theme) => {
    const root = document.documentElement;
    root.classList.add("theme-switching");
    root.dataset.theme = t;
    try {
      localStorage.setItem(KEY, t);
    } catch {}
    window.setTimeout(() => root.classList.remove("theme-switching"), 300);
  };
  return [theme, setTheme];
}

export function ThemeToggle({ className }: { className?: string }) {
  const [theme, setTheme] = useTheme();
  const light = theme === "light";
  return (
    <button
      type="button"
      onClick={() => setTheme(light ? "dark" : "light")}
      aria-label={light ? "Switch to dark mode" : "Switch to light mode"}
      title={light ? "Dark mode" : "Light mode"}
      className={cn(
        "grid size-8 place-items-center rounded-lg border border-line text-muted transition hover:border-line-strong hover:bg-white/[0.04] hover:text-fg",
        className,
      )}
    >
      {light ? <Moon className="size-3.5" /> : <Sun className="size-3.5" />}
    </button>
  );
}

export function ThemedToaster() {
  const [theme] = useTheme();
  return <Toaster theme={theme} position="bottom-right" toastOptions={{ className: "!bg-raised !border-line !text-fg" }} />;
}
