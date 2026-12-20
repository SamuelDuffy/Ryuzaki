// Retired by the case-first redesign: every route now sits in the app shell
// (components/shell/AppShell.tsx), whose global bar replaces this one. Kept as a no-op so pages
// not yet migrated still compile; delete the <SiteNav /> call when migrating a page.
export function SiteNav() {
  return null;
}
