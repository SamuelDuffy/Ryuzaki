import { expect, test } from "@playwright/test";
import { aliasReason, linked, suggestAliases, type AliasLink } from "../lib/aliases";

// A6 suggestion rules: deterministic, names only. All names are synthetic.
test.describe("alias suggestion rules", () => {
  test("matches", () => {
    expect(aliasReason("Bob", "bob")).toBe("Same name apart from capital letters");
    expect(aliasReason("bob", "bob_")).toBe("Same name apart from a trailing _ or digits");
    expect(aliasReason("mothlight", "mothlight_99")).toBe("Same name apart from a trailing _ or digits");
    expect(aliasReason("kofi.osei@example.org", "Kofi Osei")).toBe("Email address matches the name");
    expect(aliasReason("kofi.osei@example.org", "kofi_osei")).toBe("Email address matches the name");
    expect(aliasReason("anavale@example.org", "Ana Vale")).toBe("Email address matches the name");
    expect(aliasReason("k_osei", "kofi.osei@example.org")).toBe("Email address matches the initial and surname");
    expect(aliasReason("K Osei", "Kofi Osei")).toBe("Same initial and surname");
    expect(aliasReason("kosei", "Kofi Osei")).toBe("Same initial and surname");
    expect(aliasReason("Ana Vale", "ana-vale")).toBe("Same name written with different separators");
    expect(aliasReason("Ana Vale", "Ana Vale")).toBe("Same name");
  });

  test("does not match", () => {
    expect(aliasReason("M", "m")).toBeNull(); // too short to mean anything
    expect(aliasReason("Dee", "Dean")).toBeNull();
    expect(aliasReason("Kofi Osei", "Kwame Osei")).toBeNull(); // two full first names
    expect(aliasReason("k_os", "kofi.os@example.org")).toBeNull(); // surname too short
    expect(aliasReason("pip", "olu")).toBeNull();
  });

  test("suggests across files only, skipping linked and dismissed pairs", () => {
    const files = [
      { id: "E1", accounts: [{ name: "bob" }, { name: "bob_" }, { name: "dee" }] },
      { id: "E2", accounts: [{ name: "Bob" }, { name: "dee1" }] },
      { id: "E3", accounts: [{ name: "BOB_2" }] },
    ];
    const pairs = (links: AliasLink[], dismissed: string[] = []) =>
      suggestAliases(files, links, new Set(dismissed)).map((x) => `${x.a.fileId}:${x.a.account}|${x.b.fileId}:${x.b.account}`);
    const all = pairs([]);
    expect(all).not.toContain("E1:bob|E1:bob_"); // same file
    expect(all).toEqual(
      expect.arrayContaining(["E1:bob|E2:Bob", "E1:dee|E2:dee1", "E2:Bob|E3:BOB_2", "E1:bob|E3:BOB_2"]),
    );
    // Linking E1 bob with E2 Bob and E2 Bob with E3 BOB_2 also joins E1 bob and E3 BOB_2.
    const links: AliasLink[] = [
      { a: { fileId: "E1", account: "bob" }, b: { fileId: "E2", account: "Bob" }, source: "suggestion" },
      { a: { fileId: "E2", account: "Bob" }, b: { fileId: "E3", account: "BOB_2" }, source: "examiner" },
    ];
    expect(linked(links, { fileId: "E1", account: "bob" }, { fileId: "E3", account: "BOB_2" })).toBe(true);
    const after = pairs(links);
    expect(after).not.toContain("E1:bob|E2:Bob");
    expect(after).not.toContain("E1:bob|E3:BOB_2");
    expect(after).toContain("E1:dee|E2:dee1");
    const dismissed = suggestAliases(files, [], new Set()).find((x) => x.a.account === "dee")!;
    const key = [`${dismissed.a.fileId}\u0000dee`, `${dismissed.b.fileId}\u0000dee1`].sort().join("\u0001");
    expect(pairs(links, [key])).not.toContain("E1:dee|E2:dee1");
  });
});
