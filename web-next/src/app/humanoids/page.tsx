/* Budget humanoids: open-source humanoid builds from about $50 to
 * $900, with the build files each one ships, checked live with Firecrawl. */
import type { Metadata } from "next";
import AppShell from "@/components/shell/AppShell";
import OpenHumanoids from "@/components/humanoids/OpenHumanoids";

export const metadata: Metadata = {
  title: "Budget humanoids",
  description: "Open-source humanoid robots you can build for $50 to $900, cheapest first, with which ones ship CAD, STEP, STL, parts lists and code.",
};

export default function HumanoidsPage() {
  return (
    <AppShell active="robots" wide crumbs={[{ label: "Robodex", href: "/robots/" }, { label: "Budget humanoids" }]}>
      <OpenHumanoids />
    </AppShell>
  );
}
