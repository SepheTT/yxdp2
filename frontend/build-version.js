/**
 * 院内：前端内部版本号（构建时间 + 提交号），显示在“系统设置”，便于核对院内跑的是哪一版。
 *
 * - 生产构建：取 BUILD_GIT_SHA，没有就在仓库里读 git HEAD（build_frontend.sh 在 git 工作区里构建，无需改脚本）；
 *   拿不到提交号时返回空串，页面不显示，不让构建失败。
 * - Next 的构建子进程会重新加载配置：首次算出的值写回环境变量，子进程继承同一个值。
 * - 开发服务器和测试显示“开发版本”。
 */
const { execFileSync } = require("node:child_process");

const PATTERN = /^\d{14}-[0-9a-f]{7}$/;

function shanghaiStamp(now = new Date()) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  }).formatToParts(now).map(({ type, value }) => [type, value]));
  return ["year", "month", "day", "hour", "minute", "second"].map((key) => parts[key]).join("");
}

function gitSha(env, cwd) {
  const supplied = String(env.BUILD_GIT_SHA || "").trim();
  if (supplied) return supplied;
  try {
    return execFileSync("git", ["rev-parse", "--verify", "HEAD"], {
      cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"],
    }).trim();
  } catch {
    return "";
  }
}

function buildVersion({ env = process.env, cwd = __dirname, now } = {}) {
  // `next build` 以 production 运行；`next dev` 与测试里读配置都不是。
  // 院内部署用 standalone 产物，启动时不再读本文件，不会生成新版本号。
  if (env.NODE_ENV !== "production") return "开发版本";
  if (PATTERN.test(env.NEXT_PUBLIC_BUILD_VERSION || "")) return env.NEXT_PUBLIC_BUILD_VERSION;
  const sha = gitSha(env, cwd);
  if (!/^[0-9a-f]{7,64}$/i.test(sha)) return "";
  const version = `${shanghaiStamp(now)}-${sha.slice(0, 7).toLowerCase()}`;
  env.NEXT_PUBLIC_BUILD_VERSION = version;
  return version;
}

module.exports = { buildVersion, PATTERN };
