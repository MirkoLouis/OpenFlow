import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

// Flat ESLint config: TypeScript recommended rules plus the React hooks rules.
export default tseslint.config(
    { ignores: ["dist", "node_modules"] },
    js.configs.recommended,
    ...tseslint.configs.recommended,
    reactHooks.configs.flat["recommended-latest"],
    {
        files: ["**/*.{ts,tsx}"],
        languageOptions: { globals: { ...globals.browser } },
    },
    {
        files: ["*.config.{js,ts}"],
        languageOptions: { globals: { ...globals.node } },
    },
);
