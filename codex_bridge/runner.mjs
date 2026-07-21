import { Codex } from "@openai/codex-sdk";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const repo = path.resolve(process.env.CODEX_RESEARCH_REPO || "/repo");
const output = path.resolve(process.env.CODEX_RESEARCH_OUTPUT || "/output");
const requestPath = path.resolve(process.env.CODEX_RESEARCH_REQUEST || path.join(output, "research_request.json"));
const baseRef = process.env.CODEX_RESEARCH_BASE_REF || "codex/crypto-shadow-control-plane";
const dryRun = (process.env.CODEX_RESEARCH_DRY_RUN || "true").toLowerCase() === "true";
const stamp = new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14);
const candidateId = `candidate-${stamp}`;
const branch = `codex/research-${stamp}`;
const candidateRepo = path.join(output, "candidates", candidateId);
const manifestPath = path.join(output, `${candidateId}.json`);

function git(args, cwd = repo) {
  // The repository is checked out by Git for Windows (autocrlf=true) and then
  // bind-mounted into this Linux container. Keep Git's normalization aligned
  // with the host so CRLF working-tree files are not reported as 148 changes.
  return execFileSync("git", ["-c", "core.autocrlf=true", ...args], {
    cwd,
    encoding: "utf8"
  }).trim();
}

function writeManifest(update) {
  const prior = fs.existsSync(manifestPath) ? JSON.parse(fs.readFileSync(manifestPath, "utf8")) : {};
  fs.mkdirSync(output, { recursive: true });
  fs.writeFileSync(manifestPath, JSON.stringify({ ...prior, ...update }, null, 2) + "\n");
}

if (!fs.existsSync(path.join(repo, ".git"))) throw new Error("CODEX_RESEARCH_REPO must be a Git repository");
if (!fs.existsSync(requestPath)) throw new Error(`Missing research request: ${requestPath}`);
const request = JSON.parse(fs.readFileSync(requestPath, "utf8"));
const status = git(["status", "--porcelain"]);
if (status) throw new Error("Base repository must be clean before creating an isolated Codex clone");

writeManifest({
  candidate_id: candidateId,
  branch,
  base_ref: baseRef,
  created_at_utc: new Date().toISOString(),
  dry_run: dryRun,
  pr_required: true,
  pull_request_url: null,
  promotion_allowed: false,
  status: "prepared"
});

if (dryRun) {
  writeManifest({ status: "dry_run_complete", note: "No files changed and no model call made." });
  process.stdout.write(JSON.stringify({ candidateId, status: "dry_run_complete", manifestPath }) + "\n");
  process.exit(0);
}
if (!process.env.CODEX_API_KEY) throw new Error("CODEX_API_KEY is required when dry-run is false");

fs.mkdirSync(path.dirname(candidateRepo), { recursive: true });
git(["clone", "--no-hardlinks", "--branch", baseRef, repo, candidateRepo]);
git(["checkout", "-b", branch], candidateRepo);
const prompt = [
  "You are the coding specialist in a crypto strategy research pipeline.",
  "Work only in this disposable Git clone. Evidence under /workspace is read-only. Do not access exchange credentials, place orders, enable live trading, modify V8_DYNAMIC_EXECUTION_POLICY, weaken any risk gate, commit, push, or open a PR.",
  "Implement the smallest research-only change requested below. Preserve causality and available_at_utc semantics. Add focused tests.",
  "The candidate will be rejected unless fixed validation commands pass and a human later opens and approves a PR.",
  `RESEARCH_REQUEST_JSON=${JSON.stringify(request)}`
].join("\n\n");

try {
  const codex = new Codex();
  const thread = codex.startThread({
    workingDirectory: candidateRepo,
    sandboxMode: "workspace-write",
    approvalPolicy: "never",
    networkAccessEnabled: false,
    webSearchMode: "disabled",
    modelReasoningEffort: "high"
  });
  const turn = await thread.run(prompt);
  const commands = [
    ["python3", ["-m", "compileall", "-q", "tradingagents/crypto_shadow"]],
    ["python3", ["-m", "pytest", "-q", "tests/test_crypto_shadow.py"]]
  ];
  const validation = [];
  for (const [command, args] of commands) {
    try {
      const stdout = execFileSync(command, args, { cwd: candidateRepo, encoding: "utf8", timeout: 300000 });
      validation.push({ command: [command, ...args], passed: true, output_tail: stdout.slice(-2000) });
    } catch (error) {
      validation.push({ command: [command, ...args], passed: false, output_tail: String(error.stdout || error.message).slice(-2000) });
    }
  }
  const patchText = git(["diff", "--binary"], candidateRepo);
  const patchPath = path.join(output, `${candidateId}.patch`);
  fs.writeFileSync(patchPath, patchText, "utf8");
  const passed = validation.every((item) => item.passed) && patchText.length > 0;
  writeManifest({
    status: passed ? "validation_passed_pr_required" : "validation_failed",
    codex_final_response: turn.finalResponse,
    validation,
    patch_path: patchPath,
    promotion_allowed: false
  });
  process.stdout.write(JSON.stringify({ candidateId, status: passed ? "validation_passed_pr_required" : "validation_failed", manifestPath }) + "\n");
  process.exit(passed ? 0 : 2);
} catch (error) {
  writeManifest({ status: "codex_failed", error: String(error), promotion_allowed: false });
  throw error;
}
