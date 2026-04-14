import { rm, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, "..");
const distDir = process.env.NEXT_DIST_DIR || ".next-dev";
const nextBin = path.join(projectRoot, "node_modules", "next", "dist", "bin", "next");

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
    [nextBin, "dev", "--hostname", "127.0.0.1", "--port", "3000"],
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
