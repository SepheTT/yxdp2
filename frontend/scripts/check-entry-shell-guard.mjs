import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

const root = process.cwd();
const sentinelPath = path.join(root, "tests/ci-sentinels/entry-shell-guard-sentinel.txt");
const scanRoots = [
  path.join(root, "src/app"),
  path.join(root, "src/components"),
  path.join(root, "src/lib"),
];
const ignoredPrefixes = [
  path.join(root, "src/lib/api.ts"),
  path.join(root, "src/components/skill-editor"),
  path.join(root, "src/app/(admin)/skill-studio"),
];
const blockedPattern = /launchContract\.mode|launch_contract\.mode|entryShellPolicy|entry_shell_policy/;

function shouldIgnore(filePath) {
  return ignoredPrefixes.some((prefix) => filePath === prefix || filePath.startsWith(`${prefix}${path.sep}`));
}

function collectFiles(currentPath, output) {
  const stats = statSync(currentPath);
  if (stats.isDirectory()) {
    for (const entry of readdirSync(currentPath)) {
      collectFiles(path.join(currentPath, entry), output);
    }
    return;
  }
  if (!currentPath.endsWith(".ts") && !currentPath.endsWith(".tsx")) {
    return;
  }
  output.push(currentPath);
}

const sentinelContents = readFileSync(sentinelPath, "utf8");
if (!blockedPattern.test(sentinelContents)) {
  console.error(`entry-shell guard sentinel does not contain expected pattern: ${sentinelPath}`);
  process.exit(1);
}

const matches = [];
for (const scanRoot of scanRoots) {
  const files = [];
  collectFiles(scanRoot, files);
  for (const filePath of files) {
    if (shouldIgnore(filePath)) {
      continue;
    }
    const contents = readFileSync(filePath, "utf8");
    const lines = contents.split(/\r?\n/);
    lines.forEach((line, index) => {
      if (blockedPattern.test(line)) {
        matches.push({
          filePath,
          lineNumber: index + 1,
          line: line.trim(),
        });
      }
    });
  }
}

if (matches.length > 0) {
  console.error("entry-shell guard failed. Runtime entry routing must not read legacy launch/shell fields directly.");
  for (const match of matches) {
    const relativePath = path.relative(root, match.filePath);
    console.error(`${relativePath}:${match.lineNumber} ${match.line}`);
  }
  process.exit(1);
}

console.log("entry-shell guard passed");
