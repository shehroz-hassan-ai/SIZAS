import type { Metadata } from "next";
import Script from "next/script";

import ThemeProvider from "@/components/ThemeProvider";

import "./globals.css";

const themeBootstrap = `try {
  const savedTheme = window.localStorage.getItem("sizas-theme");
  const legacyThemes = { dark: "obsidian-emerald", light: "daylight-studio" };
  const allowedThemes = ["obsidian-emerald", "midnight-slate", "daylight-studio"];
  const theme = legacyThemes[savedTheme] || savedTheme;
  document.documentElement.dataset.theme = allowedThemes.includes(theme)
    ? theme
    : "obsidian-emerald";
} catch {
  document.documentElement.dataset.theme = "obsidian-emerald";
}`;

export const metadata: Metadata = {
  title: "SIZAS — Autonomous Code Intelligence Studio",
  description: "A focused workspace for investigating bugs and building reliable code repairs.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" data-theme="obsidian-emerald" suppressHydrationWarning>
      <head>
        <Script id="sizas-theme-init" strategy="beforeInteractive">
          {themeBootstrap}
        </Script>
      </head>
      <body>
        <ThemeProvider>{children}</ThemeProvider>
      </body>
    </html>
  );
}
