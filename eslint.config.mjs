import { stripTypeScriptTypes } from "node:module";
import regexp from "eslint-plugin-regexp";

const restricted = [
  {
    selector:
      "CallExpression[callee.property.name=/^trim(Start|End|Left|Right)?$/]",
    message: "trim() drops Unicode whitespace. Use readCookie for cookies.",
  },
  {
    selector:
      "CallExpression[callee.property.name=/^to(Locale)?(Lower|Upper)Case$/]",
    message: "Case folding follows Unicode. Compare the exact ASCII spelling.",
  },
  {
    selector: "Literal[regex.pattern=/\\\\[sS]/]",
    message:
      "\\s matches Unicode whitespace. List the characters, such as [ \\t].",
  },
  {
    selector:
      "CallExpression[callee.property.name='get'][arguments.0.value=/^cookie$/i]:not(CallExpression[callee.name='readCookie'] > *):not(CallExpression[callee.property.name='bindCallbackFromCookies'] > *)",
    message:
      "Pass the Cookie header straight to readCookie or bindCallbackFromCookies; Rust parses it.",
  },
  {
    selector:
      "MemberExpression[property.name='cookie'][object.property.name='headers']",
    message:
      "Pass the Cookie header straight to readCookie or bindCallbackFromCookies; Rust parses it.",
  },
  {
    selector:
      "NewExpression[callee.name='URL'][arguments.length=2][arguments.0.property.name='url']",
    message:
      "new URL(target, base) reads //x as a host and \\ as /, so the proxy and the app see different paths.",
  },
];

const types = {
  processors: {
    // Replaces types with spaces, so reported positions match the source.
    strip: {
      preprocess: (text) => [stripTypeScriptTypes(text)],
      postprocess: (messages) => messages.flat(),
    },
  },
};

export default [
  {
    ignores: [
      "**/node_modules/",
      "target/",
      "dist/",
      ".amp/",
      "sdk-js/binding.cjs",
      "sdk-js/fetch.js",
      "**/*.d.ts",
    ],
  },
  {
    files: ["**/*.js", "**/*.mjs", "sdk-js/fetch.ts"],
    languageOptions: { ecmaVersion: "latest", sourceType: "module" },
    linterOptions: { reportUnusedDisableDirectives: "error" },
    plugins: { regexp },
    rules: {
      "no-restricted-syntax": ["error", ...restricted],
      "regexp/no-super-linear-backtracking": "error",
      "regexp/no-super-linear-move": "error",
    },
  },
  { files: ["sdk-js/fetch.ts"], plugins: { types }, processor: "types/strip" },
];
