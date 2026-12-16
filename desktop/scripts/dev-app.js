// Local builds have no Developer ID team to match Electron's frameworks. Release builds stay hardened/notarized.
const { spawnSync } = require("node:child_process");
const args = [require.resolve("electron-builder/cli.js"), "--dir", "--config.extraMetadata.freehandDevelopment=true"];
if (process.platform === "darwin") args.push("--config.mac.identity=-", "--config.mac.notarize=false",
  "--config.mac.hardenedRuntime=false");
const options = process.argv.slice(2);
if (options.includes("--lab")) {
  if (process.platform !== "darwin" || process.arch !== "arm64") {
    console.error("The Lab build requires an arm64 macOS host.");
    process.exit(1);
  }
  args.push("--arm64", "--publish", "never", "--config.productName=FreeHand-Lab",
    "--config.appId=local.freehand.lab", "--config.extraMetadata.freehandLab=true");
}
const result = spawnSync(process.execPath, [...args, ...options.filter((arg) => arg !== "--lab")], { stdio: "inherit" });
process.exit(result.status ?? 1);
