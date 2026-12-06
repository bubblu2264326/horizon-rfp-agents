import type { Metadata } from "next";
import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import { Toaster } from "sonner";
import "./globals.css";

export const metadata: Metadata = {
  title: "Horizon · RFP Agent Studio",
  description: "Three grounded agents turn an RFP into a CEO-grade proposal deck, with every number traced.",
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
