import { rm, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, "..");
const nextBin = path.join(projectRoot, "node_modules", "next", "dist", "bin", "next");

function readArgValue(flagName) {
  const index = process.argv.indexOf(flagName);
  if (index >= 0 && index + 1 < process.argv.length) {
    const value = process.argv[index + 1];
    if (value && !value.startsWith("--")) {
      return value;
    }
  }
  return null;
}

const host = readArgValue("--hostname") || process.env.HOST || "127.0.0.1";
const port = readArgValue("--port") || process.env.PORT || "3000";
const distDir =
  process.env.NEXT_DIST_DIR || (port === "3000" ? ".next-dev" : `.next-dev-${port}`);

async function prepareDevDist() {
  await rm(path.join(projectRoot, ".next"), { force: true, recursive: true });
  await rm(path.join(projectRoot, distDir), { force: true, recursive: true });

  const serverDir = path.join(projectRoot, distDir, "server");
  await mkdir(serverDir, { recursive: true });
  await writeFile(
    path.join(serverDir, "middleware-manifest.json"),
    JSON.stringify(
      {
        version: 3,
        middleware: {},
        functions: {},
        sortedMiddleware: [],
      },
      null,
      2,
    ) + "\n",
    "utf8",
  );
}

async function main() {
  await prepareDevDist();

  const child = spawn(
    process.execPath,
    [nextBin, "dev", "--hostname", host, "--port", port],
    {
      cwd: projectRoot,
      env: {
        ...process.env,
        NEXT_DIST_DIR: distDir,
      },
      stdio: "inherit",
    },
  );

  child.on("exit", (code, signal) => {
    if (signal) {
      process.kill(process.pid, signal);
      return;
    }
    process.exit(code ?? 0);
  });
}

main().catch((error) => {
  console.error("Failed to start Next dev server:", error);
  process.exit(1);
});
