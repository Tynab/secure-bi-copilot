import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Executive Command Centre · Secure BI Copilot",
  description: "Tenant-scoped, role-aware BI dashboards generated from natural-language questions.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
