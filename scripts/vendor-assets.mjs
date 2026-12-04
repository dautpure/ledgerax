// Copy self-hosted fonts and htmx into static/build so no third-party CDN is
// contacted at runtime (GDPR: no Google Fonts or CDN requests from the browser).
import { cpSync, mkdirSync } from "node:fs";

const out = "static/build";
mkdirSync(`${out}/fonts`, { recursive: true });
cpSync("node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2", `${out}/fonts/inter-latin-wght-normal.woff2`);
cpSync("node_modules/@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2", `${out}/fonts/jetbrains-mono-latin-wght-normal.woff2`);
cpSync("node_modules/htmx.org/dist/htmx.min.js", `${out}/htmx.min.js`);
console.log("vendored fonts and htmx into", out);
