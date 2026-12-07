import type { Metadata } from "next";
import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import { Toaster } from "sonner";
import "./globals.css";

export const metadata: Metadata = {
  title: "Mandate · Proposal studio",
  description: "Mandate: three AI agents turn a client's brief into a reviewed, evidence-backed proposal a CEO can sign.",
  applicationName: "Mandate",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${GeistSans.variable} ${GeistMono.variable} antialiased`}>
      <body className="min-h-dvh">
        {children}
        <Toaster theme="dark" position="bottom-right" toastOptions={{ className: "!bg-raised !border-line" }} />
      </body>
    </html>
  );
}
