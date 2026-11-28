import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import "./globals.css";

// Self-hosted Geist fonts (from the `geist` package) remove the build-time
// dependency on fonts.googleapis.com and eliminate the render-blocking request
// to a third-party origin, improving LCP and enabling strict CSPs.
const geistSans = GeistSans;
const geistMono = GeistMono;

export const metadata = {
  title: "Conlatus — AI Technical Interview Platform",
  description: "macOS-style AI Technical Interview Platform",
  icons: {
    icon: "/favicon.ico",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased dark`}
    >
      <body className="min-h-[100dvh] flex flex-col relative selection:bg-white/20 selection:text-white">
        {/* Subtle noise/mesh background layer */}
        <div className="fixed inset-0 pointer-events-none z-[-1] bg-[radial-gradient(ellipse_at_top,_var(--tw-gradient-stops))] from-zinc-900/40 via-[#050505] to-[#050505]" />
        {children}
      </body>
    </html>
  );
}
