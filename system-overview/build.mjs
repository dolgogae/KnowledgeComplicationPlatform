import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import postcss from "postcss";
import tailwindcss from "@tailwindcss/postcss";

const directory = dirname(fileURLToPath(import.meta.url));
const input = join(directory, "tailwind.input.css");
const output = join(directory, "tailwind.css");
const source = await readFile(input, "utf8");
const result = await postcss([tailwindcss()]).process(source, {
  from: input,
  to: output,
});

await writeFile(output, result.css, "utf8");
console.log(`Tailwind CSS built: ${output}`);
