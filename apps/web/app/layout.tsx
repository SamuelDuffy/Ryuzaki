import type { ReactNode } from "react";
import Link from "next/link";
import "./globals.css";

export const metadata = {
  title: "TextStyle",
  description: "Writing-style consistency comparison",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        <header className="site-header">
          <Link href="/">TextStyle</Link>
        </header>
        <main id="main">{children}</main>
      </body>
    </html>
  );
}
