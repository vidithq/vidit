// /palette and components/ui follow the import graph. A components/ui file or a style constant
// (styles.ts / form-styles.ts) is:
// - low level when two or more other components/ui files reuse it, whatever else imports it;
// - high level when a surface (a page in app/ or a component outside components/ui) uses it and
//   at most one other components/ui file reuses it;
// - not a shared primitive when exactly one components/ui file imports it and no surface does:
//   fold it into that file.
// Every high or low level one heads a /palette entry (`entry: "...", tier: "high" | "low"`) of
// its tier. See AGENTS.md ("Palette-first").
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, sep } from "node:path";
import ts from "typescript";

const frontend = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(frontend, "src");
const uiDir = join(src, "components/ui");
const paletteDir = join(src, "app/palette");

const NON_SURFACE_CONSUMER =
  /^(lib|hooks|contexts)\/|^proxy\.ts$|(^|\/)opengraph-image\.tsx?$/;

// Every importer but the palette, the test helpers and the tests.
const importers = readdirSync(src, { recursive: true })
  .map((f) => f.split(sep).join("/"))
  .filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f) && !/^(app\/palette|test)\//.test(f));

function uiModuleOf(spec, fromUi) {
  const mod = spec.startsWith("@/components/ui/")
    ? spec.slice("@/components/ui/".length)
    : fromUi && spec.startsWith("./")
      ? spec.slice(2)
      : null;
  if (!mod || mod.includes("/")) return null;
  return mod;
}

function extractImportNames(clause) {
  const names = [];
  if (clause.name) names.push(clause.name.text);
  const nb = clause.namedBindings;
  if (!nb) return names;
  if (ts.isNamedImports(nb)) {
    for (const el of nb.elements) {
      if (!el.isTypeOnly) names.push((el.propertyName ?? el.name).text);
    }
  } else if (ts.isNamespaceImport(nb)) {
    names.push("*");
  }
  return names;
}

function extractExportNames(clause) {
  if (!clause || !ts.isNamedExports(clause)) return [];
  const names = [];
  for (const el of clause.elements) {
    if (!el.isTypeOnly) names.push((el.propertyName ?? el.name).text);
  }
  return names;
}

// Module -> the files that import it, and module:name -> the files that import that name.
// `import type` puts nothing on a screen.
const byModule = new Map();
const byName = new Map();
const errors = [];
const add = (map, key, file) => map.set(key, (map.get(key) ?? new Set()).add(file));

for (const file of importers) {
  const text = readFileSync(join(src, file), "utf8");
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
  const fromUi = file.startsWith("components/ui/");

  for (const stmt of sf.statements) {
    let mod = null;
    let names = [];
    if (ts.isImportDeclaration(stmt) && stmt.importClause && !stmt.importClause.isTypeOnly) {
      if (ts.isStringLiteral(stmt.moduleSpecifier)) {
        mod = uiModuleOf(stmt.moduleSpecifier.text, fromUi);
        names = extractImportNames(stmt.importClause);
      }
    } else if (
      ts.isExportDeclaration(stmt) &&
      !stmt.isTypeOnly &&
      stmt.moduleSpecifier &&
      ts.isStringLiteral(stmt.moduleSpecifier)
    ) {
      mod = uiModuleOf(stmt.moduleSpecifier.text, fromUi);
      names = extractExportNames(stmt.exportClause);
    }

    if (!mod || names.length === 0) continue;
    if (NON_SURFACE_CONSUMER.test(file)) {
      errors.push(`${mod}: ${file} is not a valid surface consumer of components/ui/`);
      continue;
    }
    add(byModule, mod, file);
    for (const name of names) add(byName, `${mod}:${name}`, file);
  }
}

const tierOf = (users) => {
  const files = [...(users ?? [])];
  const ui = files.filter((f) => f.startsWith("components/ui/"));
  if (ui.length > 1) return "low";
  if (files.length > ui.length) return "high";
  return ui.length === 1 ? `fold:${ui[0]}` : null;
};

const shared = [];
for (const f of readdirSync(uiDir)) {
  if (!f.endsWith(".tsx") || f.endsWith(".test.tsx")) continue;
  const name = f.replace(/\.tsx$/, "");
  shared.push([name, tierOf(byModule.get(name))]);
}
for (const file of ["styles", "form-styles"]) {
  const text = readFileSync(join(uiDir, `${file}.ts`), "utf8");
  const sf = ts.createSourceFile(`${file}.ts`, text, ts.ScriptTarget.Latest, true);
  for (const stmt of sf.statements) {
    if (!ts.isVariableStatement(stmt)) continue;
    const isExported = stmt.modifiers?.some((m) => m.kind === ts.SyntaxKind.ExportKeyword);
    if (!isExported) continue;
    for (const decl of stmt.declarationList.declarations) {
      if (ts.isIdentifier(decl.name) && /^[A-Z0-9_]+$/.test(decl.name.text)) {
        const constName = decl.name.text;
        shared.push([constName, tierOf(byName.get(`${file}:${constName}`))]);
      }
    }
  }
}

// Each palette entry with the tier it declares.
const entries = [];
function collectPaletteEntries(node, file) {
  if (ts.isObjectLiteralExpression(node)) {
    let entryName = null;
    let tier = null;
    for (const prop of node.properties) {
      if (!ts.isPropertyAssignment(prop) || !ts.isIdentifier(prop.name)) continue;
      if (prop.name.text === "entry" && ts.isStringLiteral(prop.initializer)) {
        entryName = prop.initializer.text;
      } else if (prop.name.text === "tier" && ts.isStringLiteral(prop.initializer)) {
        tier = prop.initializer.text;
      }
    }
    if (entryName !== null) {
      entries.push({ name: entryName, tier, file });
    }
  }
  ts.forEachChild(node, (child) => collectPaletteEntries(child, file));
}

for (const f of readdirSync(paletteDir, { recursive: true })) {
  if (!f.endsWith(".tsx")) continue;
  const text = readFileSync(join(paletteDir, f), "utf8");
  const sf = ts.createSourceFile(f, text, ts.ScriptTarget.Latest, true);
  collectPaletteEntries(sf, f);
}

function collectExportedSymbols(sf, out) {
  for (const stmt of sf.statements) {
    const isExported = stmt.modifiers?.some((m) => m.kind === ts.SyntaxKind.ExportKeyword);
    if (isExported) {
      if ((ts.isFunctionDeclaration(stmt) || ts.isClassDeclaration(stmt)) && stmt.name) {
        out.add(stmt.name.text);
      } else if (ts.isVariableStatement(stmt)) {
        for (const decl of stmt.declarationList.declarations) {
          if (ts.isIdentifier(decl.name)) out.add(decl.name.text);
        }
      }
    } else if (ts.isExportDeclaration(stmt) && !stmt.isTypeOnly && stmt.exportClause) {
      if (ts.isNamedExports(stmt.exportClause)) {
        for (const el of stmt.exportClause.elements) {
          if (!el.isTypeOnly) out.add(el.name.text);
        }
      }
    }
  }
}

const componentExports = new Set(shared.map(([name]) => name));
for (const f of readdirSync(join(src, "components"), { recursive: true })) {
  const rel = f.split(sep).join("/");
  if (!/\.tsx?$/.test(rel) || /\.test\.tsx?$/.test(rel)) continue;
  const text = readFileSync(join(src, "components", rel), "utf8");
  const sf = ts.createSourceFile(rel, text, ts.ScriptTarget.Latest, true);
  collectExportedSymbols(sf, componentExports);
}

const entryOf = (name) => entries.find((e) => new RegExp(`\\b${name}\\b`).test(e.name));

for (const entry of entries) {
  const parts = entry.name
    .split("/")
    .map((part) => part.trim())
    .filter(Boolean);
  for (const part of parts) {
    if (!componentExports.has(part)) {
      errors.push(`${entry.name}: "${part}" is not exported from components/ (${entry.file})`);
    }
  }
}

for (const [name, tier] of shared) {
  const entry = entryOf(name);
  if (tier?.startsWith("fold:")) {
    errors.push(`${name}: only ${tier.slice(5)} imports it; fold it into that file`);
  } else if (tier && !entry) {
    errors.push(`${name}: ${tier} level, but heads no /palette entry`);
  } else if (tier && entry.tier !== tier) {
    errors.push(`${name}: ${tier} level, but its entry says ${entry.tier ?? "no tier"} (${entry.file})`);
  } else if (!tier && entry) {
    errors.push(`${name}: nothing imports it, yet it heads a /palette entry`);
  }
}

if (errors.length) {
  console.error("✖ /palette and components/ui disagree with the import graph:");
  for (const e of errors.sort()) console.error("  - " + e);
  console.error("See AGENTS.md (Palette-first).");
  process.exit(1);
}

const count = (t) => shared.filter(([, tier]) => tier === t).length;
console.log(`✓ /palette matches the import graph: ${count("high")} high level, ${count("low")} low level.`);
