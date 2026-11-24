import { Suspense } from "react";
import type { ReactNode } from "react";

import StudioShell from "@/components/StudioShell";

export default function StudioLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<main className="full-screen-state">Loading your SIZAS workspace…</main>}>
      <StudioShell>{children}</StudioShell>
    </Suspense>
  );
}
