import type { ReactNode } from "react";
import "./globals.css";
import { ReaderProvider } from "@/components/reader/Reader";

export const metadata = {
  title: "Ryuzaki",
  description: "Writing-style consistency comparison",
};

/** Root shell only, plus the message reader (it stays open across the case pages). Each route
 *  group supplies its own header and <main id="main">. */
export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        <ReaderProvider>{children}</ReaderProvider>
      </body>
    </html>
  );
}
