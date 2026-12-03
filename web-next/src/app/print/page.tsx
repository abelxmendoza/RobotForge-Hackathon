/* Print-in-place robot: rigid shells and soft TPU joints in one print,
 * with print checks and a Bambu Studio 3MF. */
import type { Metadata } from "next";
import AppShell from "@/components/shell/AppShell";
import PrintInPlace from "@/components/print/PrintInPlace";

export const metadata: Metadata = {
  title: "Print-in-place robot",
  description: "Design a posable robot with rigid shells and soft TPU joints that prints in one job and comes off the bed ready to move. No screws, no pins.",
};

export default function PrintPage() {
  return (
    <AppShell active="workshop" wide crumbs={[{ label: "Workshop", href: "/garage/" }, { label: "Print-in-place robot" }]}>
      <PrintInPlace />
    </AppShell>
  );
}
