"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/shell";
import { RunView } from "@/components/run-view";

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <AppShell>
      <RunView key={id} id={id} />
    </AppShell>
  );
}
