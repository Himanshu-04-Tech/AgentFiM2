import type { Metadata } from "next";
import "@fontsource-variable/urbanist";
import "./globals.css";
import { AuthProvider } from "@/lib/auth";

export const metadata: Metadata = {
  title: "AgentFi — AI finance operations for SMEs",
  description: "Multi-agent finance assistant: cash flow, invoices, expenses and approvals.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
