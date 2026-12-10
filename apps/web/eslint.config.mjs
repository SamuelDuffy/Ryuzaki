import { dirname } from "path";
import { fileURLToPath } from "url";
import { FlatCompat } from "@eslint/eslintrc";

const root = dirname(fileURLToPath(import.meta.url));
const compat = new FlatCompat({ baseDirectory: root });

// Guardrails against the usual failure modes of generated code: deep branching, giant
// components, unchecked unions, escape hatches out of the type system, dead code.
const config = [
  { ignores: [".next/**", "node_modules/**", "next-env.d.ts", "lib/api/schema.d.ts", "test-results/**", "playwright-report/**"] },
  ...compat.extends("next/core-web-vitals", "next/typescript"),
  {
    files: ["**/*.ts", "**/*.tsx"],
    languageOptions: { parserOptions: { projectService: true, tsconfigRootDir: root } },
    rules: {
      // Types
      "@typescript-eslint/no-explicit-any": "error",
      "@typescript-eslint/no-non-null-assertion": "error",
      "@typescript-eslint/switch-exhaustiveness-check": [
        "error",
        { considerDefaultExhaustiveForUnions: false, requireDefaultForNonUnion: true },
      ],
      "@typescript-eslint/no-unnecessary-condition": "error",
      "@typescript-eslint/no-floating-promises": "error",
      "@typescript-eslint/consistent-type-imports": "error",
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
      // Shape
      "no-nested-ternary": "error",
      "max-depth": ["error", 3],
      "max-params": ["error", 4],
      complexity: ["warn", { max: 12, variant: "modified" }],
      "max-lines-per-function": ["warn", { max: 120, skipBlankLines: true, skipComments: true }],
      "max-lines": ["warn", { max: 400, skipBlankLines: true, skipComments: true }],
    },
  },
  // Tests: a non-null assertion is a test assertion (it fails loudly), and stubs mirror the API.
  { files: ["e2e/**"], rules: { "@typescript-eslint/no-non-null-assertion": "off", "max-params": "off" } },
];

export default config;
