import type { ReactNode } from "react";

export const metadata = {
  title: "TextStyle",
  description: "Writing-style consistency comparison",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
