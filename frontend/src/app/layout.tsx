import type { Metadata } from "next";
import "./globals.css";
import { TopNav } from "@/components/TopNav";

export const metadata: Metadata = {
  title: "Dellivery NDR Rescue — Ops Console & WhatsApp Simulator",
  description:
    "Multilingual WhatsApp NDR rescue agent simulator, live Ops console, human takeover, and immutable audit timeline.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">
        <TopNav />
        <main className="mx-auto max-w-[1600px] px-4 py-4 sm:px-6">{children}</main>
      </body>
    </html>
  );
}
