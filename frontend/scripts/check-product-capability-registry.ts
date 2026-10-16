import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

import {
  PRODUCT_CAPABILITIES,
  capabilityHasReachableEntry,
} from "../src/lib/product-capabilities";
import { FEATURE_FLAG_POLICIES } from "../src/lib/feature-flag-policies";

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = execFileSync("git", ["rev-parse", "--show-toplevel"], { cwd: frontendRoot, encoding: "utf8" }).trim();
const appRoot = join(frontendRoot, "src", "app");

function walkPages(directory: string): string[] {
  const pages: string[] = [];
  for (const item of readdirSync(directory, { withFileTypes: true })) {
    const absolute = join(directory, item.name);
    if (item.isDirectory()) pages.push(...walkPages(absolute));
    if (item.isFile() && item.name === "page.tsx") {
      pages.push(relative(frontendRoot, absolute).split(sep).join("/"));
    }
  }
  return pages.sort();
}

function routeFromSourceFile(sourceFile: string): string {
  const parts = sourceFile.split("/");
  const appIndex = parts.indexOf("app");
  if (appIndex < 0 || parts.at(-1) !== "page.tsx") {
    throw new Error(`invalid App Router page source: ${sourceFile}`);
  }
  const routeParts = parts.slice(appIndex + 1, -1).filter((part) => (
    !(part.startsWith("(") && part.endsWith(")")) && !part.startsWith("@")
  ));
  return routeParts.length ? `/${routeParts.join("/")}` : "/";
}

function gitTrackedPages(): string[] {
  return execFileSync("git", ["ls-files", "--cached", "--", "frontend/src/app"], {
    cwd: repoRoot,
    encoding: "utf8",
  }).split("\n")
    .filter((line) => line.endsWith("/page.tsx") && existsSync(join(repoRoot, line)))
    .map((line) => line.replace(/^frontend\//, ""))
    .sort();
}

function routeSourceKeys(sources: string[]): string[] {
  return sources.map((sourceFile) => `${routeFromSourceFile(sourceFile)}\t${sourceFile}`).sort();
}

function registryKeys(): string[] {
  return PRODUCT_CAPABILITIES.map((entry) => `${entry.route}\t${entry.sourceFile}`).sort();
}

function duplicates(values: string[]): string[] {
  const seen = new Set<string>();
  const duplicate = new Set<string>();
  for (const value of values) {
    if (seen.has(value)) duplicate.add(value);
    seen.add(value);
  }
  return [...duplicate].sort();
}

function difference(left: string[], right: string[]): string[] {
  const rightSet = new Set(right);
  return left.filter((value) => !rightSet.has(value));
}

function fail(message: string, details: string[] = []): never {
  console.error(`\nPhase 0 capability registry gate failed: ${message}`);
  for (const detail of details) console.error(`  - ${detail}`);
  process.exit(1);
}

const physicalSources = walkPages(appRoot);
const trackedSources = gitTrackedPages();
const physical = routeSourceKeys(physicalSources);
const tracked = routeSourceKeys(trackedSources);
const registered = registryKeys();
const capabilityIds = new Set(PRODUCT_CAPABILITIES.map((entry) => entry.id));
const capabilityRoutes = new Set(PRODUCT_CAPABILITIES.map((entry) => entry.route));

const invalidMetadata = PRODUCT_CAPABILITIES.flatMap((entry) => {
  const issues: string[] = [];
  if (!/^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$/.test(entry.id)) issues.push("unstable capability id");
  if (!entry.label.trim()) issues.push("missing label");
  if (!entry.description.trim()) issues.push("missing description");
  if (entry.backendPolicyRef !== "public" && entry.audience.length === 0) issues.push("missing audience");
  if (entry.parentId && !capabilityIds.has(entry.parentId)) issues.push(`unknown parent ${entry.parentId}`);
  if (entry.fallbackRoute && !capabilityRoutes.has(entry.fallbackRoute)) issues.push(`unknown fallback ${entry.fallbackRoute}`);
  return issues.map((issue) => `${entry.id}: ${issue}`);
});
if (invalidMetadata.length) fail("invalid capability metadata", invalidMetadata);

for (const [label, values] of [
  ["physical route keys", physical.map((value) => value.split("\t")[0])],
  ["tracked route keys", tracked.map((value) => value.split("\t")[0])],
  ["registry route keys", PRODUCT_CAPABILITIES.map((entry) => entry.route)],
  ["capability ids", PRODUCT_CAPABILITIES.map((entry) => entry.id)],
] as const) {
  const duplicate = duplicates(values);
  if (duplicate.length) fail(`duplicate ${label}`, duplicate);
}

for (const [leftLabel, left, rightLabel, right] of [
  ["physical pages", physical, "tracked pages", tracked],
  ["physical pages", physical, "registry", registered],
] as const) {
  const missingFromRight = difference(left, right);
  const missingFromLeft = difference(right, left);
  if (missingFromRight.length || missingFromLeft.length) {
    fail(`${leftLabel} != ${rightLabel}`, [
      ...missingFromRight.map((value) => `${leftLabel} only: ${value}`),
      ...missingFromLeft.map((value) => `${rightLabel} only: ${value}`),
    ]);
  }
}

const ignoredReleaseRoute = spawnSync("git", ["check-ignore", "-q", "--no-index", "frontend/src/app/(admin)/releases/page.tsx"], { cwd: repoRoot });
if (ignoredReleaseRoute.status === 0) fail("frontend /releases page is still matched by an ignore rule");
const ignoredRootRelease = spawnSync("git", ["check-ignore", "-q", "--no-index", "releases/phase0-probe"], { cwd: repoRoot });
if (ignoredRootRelease.status !== 0) fail("root build artifact directory /releases is no longer ignored");

const invalidFlags = PRODUCT_CAPABILITIES
  .filter((entry) => entry.featureFlag && !(entry.featureFlag in FEATURE_FLAG_POLICIES))
  .map((entry) => `${entry.id}: ${entry.featureFlag}`);
if (invalidFlags.length) fail("registry references unaudited feature flags", invalidFlags);

const backendFeatureSource = readFileSync(join(repoRoot, "backend", "app", "api", "v1", "features.py"), "utf8");
const backendContractBody = backendFeatureSource.match(/AUDITED_FEATURE_FLAG_KEYS[^=]*=\s*\(([\s\S]*?)\n\)/)?.[1];
if (!backendContractBody) fail("cannot parse backend audited feature flag contract");
const backendFeatureFlags = [...backendContractBody.matchAll(/^\s*"([^"]+)",?$/gm)]
  .map((match) => match[1])
  .sort();
const auditedFeatureFlags = Object.keys(FEATURE_FLAG_POLICIES).sort();
const unauditedBackendFlags = difference(backendFeatureFlags, auditedFeatureFlags);
const missingBackendFlags = difference(auditedFeatureFlags, backendFeatureFlags);
if (unauditedBackendFlags.length || missingBackendFlags.length) {
  fail("backend /features flags != audited failure policies", [
    ...unauditedBackendFlags.map((key) => `backend only: ${key}`),
    ...missingBackendFlags.map((key) => `audit only: ${key}`),
  ]);
}

const policyMismatches = PRODUCT_CAPABILITIES
  .filter((entry) => entry.featureFlag)
  .filter((entry) => FEATURE_FLAG_POLICIES[entry.featureFlag as keyof typeof FEATURE_FLAG_POLICIES].failurePolicy !== entry.featureFlagFailurePolicy)
  .map((entry) => `${entry.id}: registry=${entry.featureFlagFailurePolicy} audit=${FEATURE_FLAG_POLICIES[entry.featureFlag as keyof typeof FEATURE_FLAG_POLICIES].failurePolicy}`);
if (policyMismatches.length) fail("feature flag failure policy mismatch", policyMismatches);

const unreachable = PRODUCT_CAPABILITIES.filter((entry) => !capabilityHasReachableEntry(entry)).map((entry) => entry.id);
if (unreachable.length) fail("capabilities without a visible or contextual entry", unreachable);

const releaseEntry = PRODUCT_CAPABILITIES.find((entry) => entry.route === "/releases");
if (!releaseEntry) fail("/releases is missing from the registry");

console.log(`Phase 0 capability registry gate passed: ${physical.length} physical = ${tracked.length} tracked = ${registered.length} registered routes.`);
