import type { Metadata } from "next";
import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import { ThemedToaster } from "@/components/theme";
import { themeBootScript } from "@/lib/theme-boot";
import "./globals.css";

export const metadata: Metadata = {
  title: "Mandate · Proposal studio",
  description: "Mandate: three AI agents turn a client's brief into a reviewed, evidence-backed proposal a CEO can sign.",
  applicationName: "Mandate",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${GeistSans.variable} ${GeistMono.variable} antialiased`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeBootScript }} />
      </head>
      <body className="min-h-dvh">
        {children}
        <ThemedToaster />
      </body>
    </html>
  );
}
