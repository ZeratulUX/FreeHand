// Local builds have no Developer ID team to match Electron's frameworks. Release builds stay hardened/notarized.
const { spawnSync } = require("node:child_process");
const args = [require.resolve("electron-builder/cli.js"), "--dir", "--config.extraMetadata.freehandDevelopment=true"];
if (process.platform === "darwin") args.push("--config.mac.identity=-", "--config.mac.notarize=false",
  "--config.mac.hardenedRuntime=false");
const options = process.argv.slice(2);
const lab = options.includes("--lab"), compatible = options.includes("--compatible");
if (lab && compatible) {
  console.error("Choose one build: Lab or compatible.");
  process.exit(1);
}
if (lab || compatible) {
  if (process.platform !== "darwin" || process.arch !== "arm64") {
    console.error("These builds require an arm64 macOS host.");
    process.exit(1);
  }
  args.push("--arm64", "--publish", "never");
  if (lab) args.push("--config.productName=FreeHand-Lab", "--config.appId=local.freehand.lab",
    "--config.extraMetadata.freehandLab=true");
  else args.push("--config.directories.output=dist/compatible", "--config.extraMetadata.freehandCompatible=true");
}
const passthrough = options.filter((arg) => !["--lab", "--compatible"].includes(arg));
const result = spawnSync(process.execPath, [...args, ...passthrough], { stdio: "inherit" });
process.exit(result.status ?? 1);
