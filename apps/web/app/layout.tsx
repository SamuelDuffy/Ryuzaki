import type { ReactNode } from "react";
import "./globals.css";
import { ReaderProvider } from "@/components/reader/Reader";
import { ShortcutProvider } from "@/components/ui/Shortcuts";
import { PREFS_SCRIPT } from "@/lib/prefs";

export const metadata = {
  title: "Ryuzaki",
  description: "Case review and writing-style examination, on this computer.",
};

/** Root: theme and density before first paint, keyboard shortcuts, and the message reader (it
 *  stays open across the case pages). Route groups supply the app shell and <main id="main">. */
export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" data-theme="light" data-density="compact" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: PREFS_SCRIPT }} />
      </head>
      <body>
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        <ShortcutProvider>
          <ReaderProvider>{children}</ReaderProvider>
        </ShortcutProvider>
      </body>
    </html>
  );
}
