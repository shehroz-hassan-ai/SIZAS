"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";

export type Theme = "obsidian-emerald" | "midnight-slate" | "daylight-studio";

type ThemeContextValue = {
  theme: Theme;
  selectTheme: (theme: Theme) => void;
  persistenceError: boolean;
};

const ThemeContext = createContext<ThemeContextValue | null>(null);
const storageKey = "sizas-theme";
const defaultTheme: Theme = "obsidian-emerald";

const themes: Array<{ value: Theme; label: string; description: string }> = [
  {
    value: "obsidian-emerald",
    label: "Obsidian Emerald",
    description: "Flagship dark",
  },
  {
    value: "midnight-slate",
    label: "Midnight Slate",
    description: "Focused night",
  },
  {
    value: "daylight-studio",
    label: "Daylight Studio",
    description: "Light presentation",
  },
];

function isTheme(value: string | undefined): value is Theme {
  return themes.some((theme) => theme.value === value);
}

function getThemeSnapshot(): Theme {
  const currentTheme = document.documentElement.dataset.theme;
  if (isTheme(currentTheme)) return currentTheme;
  return currentTheme === "light" ? "daylight-studio" : defaultTheme;
}

function subscribeToTheme(callback: () => void) {
  const observer = new MutationObserver(callback);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
  return () => observer.disconnect();
}

function useTheme(): ThemeContextValue {
  const context = useContext(ThemeContext);
  if (!context) throw new Error("ThemeSwitcher must be used inside ThemeProvider.");
  return context;
}

export default function ThemeProvider({ children }: { children: ReactNode }) {
  const theme = useSyncExternalStore(subscribeToTheme, getThemeSnapshot, () => defaultTheme);
  const [persistenceError, setPersistenceError] = useState(false);

  const selectTheme = useCallback((nextTheme: Theme) => {
    document.documentElement.dataset.theme = nextTheme;
    try {
      window.localStorage.setItem(storageKey, nextTheme);
      setPersistenceError(false);
    } catch {
      setPersistenceError(true);
    }
  }, []);

  return (
    <ThemeContext.Provider value={{ theme, selectTheme, persistenceError }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function ThemeSwitcher() {
  const { theme, selectTheme, persistenceError } = useTheme();
  const detailsRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    const handlePointerDown = (event: PointerEvent) => {
      if (
        detailsRef.current?.open &&
        event.target instanceof Node &&
        !detailsRef.current.contains(event.target)
      ) {
        detailsRef.current.open = false;
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && detailsRef.current?.open) {
        detailsRef.current.open = false;
        detailsRef.current.querySelector("summary")?.focus();
      }
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, []);

  const chooseTheme = (nextTheme: Theme) => {
    selectTheme(nextTheme);
    if (detailsRef.current) {
      detailsRef.current.open = false;
      detailsRef.current.querySelector("summary")?.focus();
    }
  };

  return (
    <div className="theme-control">
      <details className="theme-switcher" ref={detailsRef}>
        <summary className="theme-switcher-trigger" aria-label="Choose color theme">
          Theme
        </summary>
        <div className="theme-switcher-menu" role="group" aria-label="Color themes">
          {themes.map((option) => (
            <button
              aria-pressed={theme === option.value}
              className="theme-option"
              key={option.value}
              onClick={() => chooseTheme(option.value)}
              type="button"
            >
              <span className="theme-swatch" data-theme-swatch={option.value} aria-hidden="true" />
              <span className="theme-option-copy">
                <span>{option.label}</span>
                <span className="theme-option-description">{option.description}</span>
              </span>
            </button>
          ))}
        </div>
      </details>
      <span className="sr-only" role="status">
        {persistenceError ? "Theme changed, but this browser could not save the preference." : ""}
      </span>
    </div>
  );
}
