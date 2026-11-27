import type { Metadata } from "next";
import { IBM_Plex_Sans } from "next/font/google";
import Providers from "./providers";
import "./globals.css";

const plex = IBM_Plex_Sans({ subsets: ["latin"], weight: ["400", "500", "600", "700"], variable: "--font-plex", display: "swap" });

export const metadata: Metadata = {
  title: "PropDesk · Property Helpdesk",
  description: "Log resident calls, track every ticket to resolution and see what is happening across your properties.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en-GB" className={plex.variable}><body><Providers>{children}</Providers></body></html>;
}
