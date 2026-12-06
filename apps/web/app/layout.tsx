import type { ReactNode } from "react";
import "./globals.css";

export const metadata = {
  title: "Ryuzaki",
  description: "Writing-style consistency comparison",
};

/** Root shell only. Each route group supplies its own header and <main id="main">. */
export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        {children}
      </body>
    </html>
  );
}
