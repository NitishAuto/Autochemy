// Copies the ORCA, TURBOMOLE and Gaussian guides of the AutoChemy website into the Python app,
// so that both say the same. A guide that the website does not have yet keeps its text here.
//   node tools/export_program_guides.mjs ../new_brand/autochemy-web-new-brand
import fs from "node:fs"
import path from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

const site = path.resolve(process.argv[2] ?? "../new_brand/autochemy-web-new-brand")
const out = path.join(path.dirname(fileURLToPath(import.meta.url)), "../modules/data/program_guides.json")
const guides = fs.existsSync(out) ? JSON.parse(fs.readFileSync(out, "utf8")) : {}
for (const key of ["turbomole", "orca", "gaussian"]) {
  const guide = (await import(pathToFileURL(path.join(site, "src/guides", key + ".ts"))))[key.toUpperCase()]
  // On the website the computers are tabs below the text, in the app they are buttons above it.
  if (guide) guides[key] = JSON.parse(JSON.stringify(guide).replaceAll("**Cluster** below", "**Cluster**"))
  console.log(key + ":", guide ? "copied from the website" : guides[key] ? "website has none yet, kept" : "MISSING")
}
fs.writeFileSync(out, JSON.stringify(guides, null, 1) + "\n")
