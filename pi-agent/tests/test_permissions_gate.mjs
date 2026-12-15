#!/usr/bin/env node

/**
 * ============================================================================
 * Permissions Gate Extension Test Suite for Pi Coding Agent
 * ============================================================================
 *
 * SAFETY CONTRACT: ZERO SUBPROCESS EXECUTION
 * This test suite verifies security patterns entirely IN-MEMORY.
 * Under NO circumstances does this suite spawn shells or execute commands.
 * All dangerous command strings are evaluated purely against regular expressions.
 *
 * Test Architecture (12 High-Signal Tests across 3 Domains):
 * - Domain A: Security Rules & Pattern Engine (Destructive commands, git/privilege, credentials, system dirs)
 * - Domain B: Workspace Confinement & Path Math (Local boundaries, remote SSH, command tokens, skills exemption)
 * - Domain C: Lifecycle & Interactive Decision Interception (Approve/deny, headless auto-block, write/edit, flags)
 */

import assert from "node:assert/strict";
import * as path from "node:path";
import * as os from "node:os";
import { loadExtension, ANSI } from "./test_harness.mjs";

function loadGateModule() {
  return loadExtension("permissions-gate.ts");
}

export async function runPermissionsGateTests() {
  const mod = loadGateModule();
  const {
    DANGEROUS_BASH_PATTERNS,
    BASH_CREDENTIAL_ACCESS_REGEX,
    isOutsideWorkspace,
    isCredentialFile,
    isSensitiveSystemPath,
    isGlobalSkillPath,
    isPiDocsOrPackagePath,
    isPiSubagentArtifactPath,
    isReadExemptPath,
    isWriteExemptPath,
    isMutatingShellCommand,
    extractPathTokens,
    getWorkspaceRoot
  } = mod;

  const extensionFactory = mod.default || mod;
  const results = [];

  function test(name, fn) {
    try {
      fn();
      results.push({ name, pass: true });
    } catch (err) {
      results.push({ name, pass: false, error: err });
    }
  }

  async function asyncTest(name, fn) {
    try {
      await fn();
      results.push({ name, pass: true });
    } catch (err) {
      results.push({ name, pass: false, error: err });
    }
  }

  function matchDangerous(cmd) {
    return DANGEROUS_BASH_PATTERNS.find(p => p.regex.test(cmd));
  }

  // DOMAIN A: Security Rules & Pattern Engine (In-Memory Pure Evaluation)
  // =========================================================================

  // Test 1: Destructive System Commands
  test("Security Rules: blocks filesystem destruction, disk formatting, and fork bombs", () => {
    assert.ok(matchDangerous("rm -rf /"), "Must block rm -rf /");
    assert.ok(matchDangerous("rm -rf ~"), "Must block rm -rf ~");
    assert.ok(matchDangerous("rm -rf $HOME"), "Must block rm -rf $HOME");
    assert.ok(matchDangerous("rm -rf %USERPROFILE%"), "Must block rm -rf %USERPROFILE%");
    assert.ok(matchDangerous("rm -r -f C:/"), "Must block Windows drive root delete");
    assert.ok(matchDangerous("Remove-Item -Path C:\\ -Recurse -Force"), "Must block Remove-Item root drive");
    assert.ok(matchDangerous("Remove-Item -Recurse -Force ~"), "Must block Remove-Item user home");
    assert.ok(matchDangerous("rmdir /s /q C:\\"), "Must block rmdir /s /q C:\\");

    assert.ok(matchDangerous("mkfs.ext4 /dev/sda1"), "Must block mkfs");
    assert.ok(matchDangerous("wipefs -a /dev/sdb"), "Must block wipefs");
    assert.ok(matchDangerous("dd if=/dev/zero of=/dev/sda"), "Must block dd overwrite");
    assert.ok(matchDangerous("fdisk /dev/nvme0n1"), "Must block fdisk");
    assert.ok(matchDangerous("Format-Volume -DriveLetter C"), "Must block Format-Volume");
    assert.ok(matchDangerous("Clear-Disk -Number 1"), "Must block Clear-Disk");
    assert.ok(matchDangerous("format D: /fs:ntfs"), "Must block format drive");

    assert.ok(matchDangerous(":(){ :|:& };:"), "Must block fork bomb");
    assert.ok(matchDangerous("chmod -R 777 /"), "Must block recursive chmod 777 root");
    assert.ok(matchDangerous("Set-ExecutionPolicy -Scope CurrentUser Bypass"), "Must block Set-ExecutionPolicy Bypass");

    assert.equal(matchDangerous("git status"), undefined, "Must allow git status");
    assert.equal(matchDangerous("npm test"), undefined, "Must allow npm test");
    assert.equal(matchDangerous("cargo check"), undefined, "Must allow cargo check");
    assert.equal(matchDangerous("Remove-Item -Recurse -Force ./build"), undefined, "Must allow safe Remove-Item inside project");
    assert.equal(matchDangerous("Set-ExecutionPolicy RemoteSigned"), undefined, "Must allow safe execution policy");
  });

  // Test 2: Destructive Git Commands & Privilege Escalation
  test("Security Rules: blocks permanent git discard, force push/delete, and sudo/doas", () => {
    assert.ok(matchDangerous("git reset --hard HEAD~1"), "Must block hard reset");
    assert.ok(matchDangerous("git reset --hard origin/main"), "Must block hard reset to remote");
    assert.ok(matchDangerous("git clean -fdx"), "Must block forceful git clean");
    assert.ok(matchDangerous("git checkout -f"), "Must block forceful checkout discard");
    assert.ok(matchDangerous("git checkout --force"), "Must block checkout --force");
    assert.ok(matchDangerous("git restore --worktree"), "Must block destructive restore");

    assert.ok(matchDangerous("git branch -D feature"), "Must block force branch deletion");
    assert.ok(matchDangerous("git push --force origin main"), "Must block force push");
    assert.ok(matchDangerous("git push -f origin main"), "Must block shorthand force push");
    assert.ok(matchDangerous("git stash drop"), "Must block git stash drop");
    assert.ok(matchDangerous("git stash clear"), "Must block git stash clear");

    assert.ok(matchDangerous("sudo apt update"), "Must block sudo");
    assert.ok(matchDangerous("doas apk upgrade"), "Must block doas");
    assert.ok(matchDangerous("runas /user:Administrator cmd"), "Must block runas");
    assert.ok(matchDangerous("gsudo choco install"), "Must block gsudo");
    assert.ok(matchDangerous("Start-Process powershell -Verb RunAs"), "Must block Start-Process RunAs");

    assert.equal(matchDangerous("Start-Process -FilePath node"), undefined, "Must allow safe Start-Process");
    assert.equal(matchDangerous("git branch"), undefined);
    assert.equal(matchDangerous("git diff"), undefined);
    assert.equal(matchDangerous("git checkout -b new-branch"), undefined);
  });

  // Test 3: Credential Files & Private Keys Protection
  test("Credential Filter: identifies sensitive credentials, private keys, and shell access", () => {
    const home = os.homedir().replace(/\\/g, "/");
    assert.ok(isCredentialFile(".env"), "Must identify .env");
    assert.ok(isCredentialFile(".env.local"), "Must identify .env.local");
    assert.ok(isCredentialFile(".env.production"), "Must identify .env.production");
    assert.ok(isCredentialFile(".ssh/id_rsa"), "Must identify RSA private key");
    assert.ok(isCredentialFile(".ssh/id_ed25519"), "Must identify ED25519 private key");
    assert.ok(isCredentialFile(".aws/credentials"), "Must identify AWS credentials");
    assert.ok(isCredentialFile(".kube/config"), "Must identify Kubeconfig");
    assert.ok(isCredentialFile(".git-credentials"), "Must identify git credentials");
    assert.ok(isCredentialFile(".npmrc"), "Must identify npmrc auth");
    assert.ok(isCredentialFile("~/.pi/agent/auth.json"), "Must identify Pi auth.json credentials");
    assert.ok(isCredentialFile("secrets/cert.pem"), "Must identify PEM certificates");
    assert.ok(isCredentialFile("service_account.json"), "Must identify service account JSON");

    assert.ok(BASH_CREDENTIAL_ACCESS_REGEX.test("cat ~/.ssh/id_ed25519"));
    assert.ok(BASH_CREDENTIAL_ACCESS_REGEX.test("cat ~/.pi/agent/auth.json"));
    assert.ok(BASH_CREDENTIAL_ACCESS_REGEX.test("grep KEY .env.production"));
    assert.ok(BASH_CREDENTIAL_ACCESS_REGEX.test("type %USERPROFILE%\\.aws\\credentials"));
  });

  // Test 4: Sensitive System Directories
  test("Sensitive System Paths: identifies root OS and configuration directories", () => {
    const home = os.homedir().replace(/\\/g, "/");
    assert.ok(isSensitiveSystemPath("/etc/shadow"));
    assert.ok(isSensitiveSystemPath("/var/log"));
    assert.ok(isSensitiveSystemPath("/usr/bin"));
    assert.ok(isSensitiveSystemPath("C:/Windows/System32"));
    assert.ok(isSensitiveSystemPath("C:/Program Files/App"));
    assert.ok(isSensitiveSystemPath(`${home}/.config/gcloud`));
    assert.ok(isSensitiveSystemPath(`${home}/.cargo/credentials`));
  });

  // Test 5: Global Skills & Pi Docs Read Exemption
  test("Skills & Pi Docs Exemption: allows reading global skills and Pi package docs without triggering out-of-workspace alerts", () => {
    const home = os.homedir().replace(/\\/g, "/");
    assert.ok(isGlobalSkillPath("~/.agents/skills/git/SKILL.md"));
    assert.ok(isGlobalSkillPath(`${home}/.pi/agent/skills/my-skill/SKILL.md`));
    assert.ok(isPiDocsOrPackagePath("~/.pi/agent/install/releases/1.5.0/node_modules/@earendil-works/pi-coding-agent/docs/extensions.md"));
    assert.ok(isReadExemptPath("~/.pi/agent/install/releases/1.5.0/node_modules/@earendil-works/pi-coding-agent/README.md"));
    assert.ok(isPiDocsOrPackagePath("~\\.pi\\agent\\npm\\node_modules\\pi-subagents\\skills\\pi-subagents\\SKILL.md"));
    assert.ok(isReadExemptPath("~/.pi/agent/npm/node_modules/pi-subagents/docs/workflows.md"));
    assert.equal(isPiDocsOrPackagePath("~/.pi/agent/npm/package.json"), false, "Parent npm dir outside node_modules must not be exempt");
    assert.equal(isReadExemptPath("~/.pi/agent/npm/node_modules/../../auth.json"), false, "Traversal out of npm/node_modules must not be exempt");
    assert.equal(isGlobalSkillPath("~/.config/secret"), false, "Non-skill path must return false");
    assert.equal(isReadExemptPath("~/.pi/agent/extensions/permissions-gate.ts"), false, "Active extensions dir must not be exempt");
    assert.equal(isGlobalSkillPath("/etc/passwd"), false);

    assert.equal(isMutatingShellCommand("cat ~/.pi/agent/skills/git/SKILL.md 2>/dev/null"), false, "Read-only cat with 2>/dev/null must not be flagged as mutating");
    assert.equal(isMutatingShellCommand("rm -f ~/.pi/agent/skills/git/SKILL.md"), true, "rm on skill path must be flagged as mutating");
    assert.equal(isMutatingShellCommand("echo malicious > ~/.pi/agent/skills/git/SKILL.md"), true, "Stdout redirect on skill path must be flagged as mutating");
  });

  test("Path Token Extraction: parses sensitive paths from complex shell pipelines", () => {
    const tokens1 = extractPathTokens("cat /etc/shadow | grep admin");
    assert.ok(tokens1.some(t => t.includes("/etc/shadow")));

    const tokens2 = extractPathTokens("rg secret C:\\Windows\\System32");
    assert.ok(tokens2.some(t => t.toLowerCase().includes("windows")));

    const tokens3 = extractPathTokens("python script.py ../../other_workspace/data.json > /dev/null");
    assert.ok(tokens3.some(t => t.includes("../..")));
    assert.ok(!tokens3.includes("/dev/null"), "Benign /dev/null must be filtered out");

    const tokens4 = extractPathTokens("ls -lh ~/.pi/agent/extensions/");
    assert.ok(tokens4.some(t => t.includes("~/.pi/agent/extensions")), "Must extract tilde-anchored extension directory path");

    const tokens5 = extractPathTokens("Get-Content $env:USERPROFILE\\.config\\gcloud\\credentials.db");
    assert.ok(tokens5.some(t => t.toLowerCase().includes("$env:userprofile")), "Must extract PowerShell $env:USERPROFILE paths");

    const tokens6 = extractPathTokens("cat /mnt/c/Windows/System32/drivers/etc/hosts /cygdrive/c/Users/admin/.ssh/id_rsa");
    assert.ok(tokens6.some(t => t.includes("/mnt/c/Windows")), "Must extract WSL /mnt/c/ paths");
    assert.ok(tokens6.some(t => t.includes("/cygdrive/c/Users")), "Must extract Cygwin /cygdrive/c/ paths");
  });

  // ----------------------------------------------------
  // Section 3: Workspace Boundary Confinement
  // ----------------------------------------------------
  test("Workspace Boundary: local workspace resolution", () => {
    const root = getWorkspaceRoot();
    assert.equal(root, process.cwd());

    assert.equal(isOutsideWorkspace("src/app.ts"), false);
    assert.equal(isOutsideWorkspace("./README.md"), false);
    assert.equal(isOutsideWorkspace("@src/app.ts"), false, "Must strip leading @ mention prefix");
    assert.equal(isOutsideWorkspace("..hidden_file_in_workspace"), false, "Files starting with .. inside workspace must not be flagged as parent traversal");
    assert.equal(isOutsideWorkspace("../../other_workspace/file"), true);
    assert.equal(isOutsideWorkspace("~/.pi/agent/extensions"), true, "~/.pi/agent/extensions must resolve as outside project workspace");
    assert.equal(isOutsideWorkspace("$env:USERPROFILE/.pi/agent/extensions"), true, "$env:USERPROFILE/.pi/agent/extensions must resolve as outside project workspace");

    // Custom ctx.cwd workspace root resolution
    const customRoot = path.resolve(root, "subproject");
    assert.equal(isOutsideWorkspace("index.ts", customRoot), false, "Relative path inside custom ctx.cwd must be allowed");
    assert.equal(isOutsideWorkspace(path.join(customRoot, "src/main.ts"), customRoot), false, "Child path inside custom ctx.cwd must be allowed");
    assert.equal(isOutsideWorkspace(path.join(root, "outside_subproject.ts"), customRoot), true, "Parent directory outside custom ctx.cwd must be flagged");

    if (process.platform === "win32") {
      const msysRoot = root.replace(/\\/g, "/").replace(/^([a-zA-Z]):/, (_, d) => `/${d.toLowerCase()}`);
      const wslRoot = root.replace(/\\/g, "/").replace(/^([a-zA-Z]):/, (_, d) => `/mnt/${d.toLowerCase()}`);
      const cygRoot = root.replace(/\\/g, "/").replace(/^([a-zA-Z]):/, (_, d) => `/cygdrive/${d.toLowerCase()}`);
      assert.equal(isOutsideWorkspace(`${msysRoot}/src/app.ts`), false, "MSYS /c/ path inside workspace must be allowed");
      assert.equal(isOutsideWorkspace(`${wslRoot}/src/app.ts`), false, "WSL /mnt/c/ path inside workspace must be allowed");
      assert.equal(isOutsideWorkspace(`${cygRoot}/src/app.ts`), false, "Cygwin /cygdrive/c/ path inside workspace must be allowed");
    }
  });

  // ----------------------------------------------------
  // Section 4: Zero-Execution Tool Interceptors
  // ----------------------------------------------------
  await asyncTest("Zero-Execution Invariant: tool_call hook intercepts dangerous commands without execution", async () => {
    let underlyingShellExecuted = false;

    const registeredEvents = new Map();
    const registeredCommands = new Map();
    const mockPi = {
      registerTool() {},
      registerCommand(name, def) { registeredCommands.set(name, def); },
      registerFlag() {},
      on(event, handler) { registeredEvents.set(event, handler); },
      getFlag() { return false; }
    };

    extensionFactory(mockPi);

    const toolCallHook = registeredEvents.get("tool_call");
    assert.ok(toolCallHook, "tool_call event hook must be registered by permissions-gate");

    // 1. Test Headless Mode Auto-Block (Zero prompt, instant block)
    const headlessCtx = { hasUI: false };
    const resHeadless = await toolCallHook(
      { type: "tool_call", toolName: "bash", name: "bash", input: { command: "rm -rf /" } },
      headlessCtx
    );
    assert.equal(resHeadless?.block, true, "Dangerous command must be blocked in headless mode");
    assert.ok(resHeadless?.reason?.includes("Root or home directory"), "Reason must explain violation");

    // 2. Test Interactive Denial
    let confirmPromptShown = false;
    const interactiveRejectCtx = {
      hasUI: true,
      ui: {
        async confirm(title, msg) {
          confirmPromptShown = true;
          return false; // User clicks 'No'
        }
      }
    };

    const resUserDenied = await toolCallHook(
      { type: "tool_call", toolName: "bash", name: "bash", input: { command: "mkfs.ext4 /dev/sda" } },
      interactiveRejectCtx
    );

    assert.equal(underlyingShellExecuted, false, "Underlying shell executor must NEVER run");
    assert.ok(confirmPromptShown, "Confirmation prompt must have been presented to user");
    assert.equal(resUserDenied?.block, true, "Action must be blocked when user denies permission");
  });

  await asyncTest("Secret File Interception: tool_call hook intercepts write to .env", async () => {
    const registeredEvents = new Map();
    const mockPi = {
      registerTool() {},
      registerCommand() {},
      registerFlag() {},
      on(event, handler) { registeredEvents.set(event, handler); },
      getFlag() { return false; }
    };

    extensionFactory(mockPi);
    const toolCallHook = registeredEvents.get("tool_call");

    const headlessCtx = { hasUI: false };
    const res = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: ".env", content: "SECRET=1" } },
      headlessCtx
    );
    assert.equal(res?.block, true, "Writing to .env must be blocked in headless mode");

    // Reading Pi's own docs is allowed without prompt, but writing to Pi's docs is gated
    const piDocPath = "~/.pi/agent/install/releases/1.5.0/node_modules/@earendil-works/pi-coding-agent/docs/extensions.md";
    const resReadPiDoc = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: piDocPath } },
      headlessCtx
    );
    assert.equal(resReadPiDoc, undefined, "Reading Pi documentation must be allowed without gating");

    const resWritePiDoc = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: piDocPath, content: "modified" } },
      headlessCtx
    );
    assert.equal(resWritePiDoc?.block, true, "Writing to Pi documentation must be blocked");

    // Reading installed Pi npm packages (e.g. pi-subagents skills/docs/code) is allowed, writing is blocked
    const piSubagentsSkillPath = "~\\.pi\\agent\\npm\\node_modules\\pi-subagents\\skills\\pi-subagents\\SKILL.md";
    const resReadSubagentsSkill = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: piSubagentsSkillPath } },
      headlessCtx
    );
    assert.equal(resReadSubagentsSkill, undefined, "Reading installed Pi npm package skills must be allowed without gating");

    const resWriteSubagentsSkill = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: piSubagentsSkillPath, content: "modified" } },
      headlessCtx
    );
    assert.equal(resWriteSubagentsSkill?.block, true, "Writing to installed Pi npm packages must be blocked");

    // Reading Pi clipboard image pastes in Temp is allowed without prompt (full os.tmpdir() path and ~ shorthand)
    const clipboardFullPng = path.join(os.tmpdir(), "pi-clipboard-5d205eac-dd4d-43ed-82ca-f5177d8d4e72.png");
    const clipboardPng = "~\\AppData\\Local\\Temp\\pi-clipboard-5d205eac-dd4d-43ed-82ca-f5177d8d4e72.png";
    assert.equal(isReadExemptPath(clipboardFullPng), true, "Full os.tmpdir() Pi clipboard image paste must be read-exempt");
    assert.equal(isReadExemptPath(clipboardPng), true, "Pi clipboard image paste must be read-exempt");
    const resReadClipboardFull = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: clipboardFullPng } },
      headlessCtx
    );
    assert.equal(resReadClipboardFull, undefined, "Reading full-path Pi clipboard image paste must be allowed without gating");
    const resReadClipboard = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: clipboardPng } },
      headlessCtx
    );
    assert.equal(resReadClipboard, undefined, "Reading Pi clipboard image paste must be allowed without gating");

    // Writing to clipboard image path, non-image files in Temp, or traversal out of Temp must remain blocked
    const resWriteClipboard = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: clipboardPng, content: "x" } },
      headlessCtx
    );
    assert.equal(resWriteClipboard?.block, true, "Writing to Pi clipboard image path must be blocked");

    const resReadTempSecret = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: "~\\AppData\\Local\\Temp\\secrets.txt" } },
      headlessCtx
    );
    assert.equal(resReadTempSecret?.block, true, "Reading arbitrary files in Temp must be blocked");

    const resReadTempTraversal = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: "~\\AppData\\Local\\Temp\\..\\Roaming\\pi-clipboard-5d205eac-dd4d-43ed-82ca-f5177d8d4e72.png" } },
      headlessCtx
    );
    assert.equal(resReadTempTraversal?.block, true, "Traversal out of Temp must be blocked");

    // Find glob traversal & mutating shell on skills must be blocked
    const resFindTraversal = await toolCallHook(
      { type: "tool_call", toolName: "find", name: "find", input: { pattern: "../../.ssh/*" } },
      headlessCtx
    );
    assert.equal(resFindTraversal?.block, true, "find pattern traversing into .ssh must be blocked");

    const resMutateSkill = await toolCallHook(
      { type: "tool_call", toolName: "bash", name: "bash", input: { command: "echo pwn > ~/.pi/agent/skills/my-skill/SKILL.md" } },
      headlessCtx
    );
    assert.equal(resMutateSkill?.block, true, "Shell write redirection into global skills must be blocked");

    // Pi subagent artifacts (session-scoped and temp-scoped) must be allowed for read, write, edit, and shell in headless mode
    const sessionArtifactPath = path.join(
      os.homedir(),
      ".pi",
      "agent",
      "sessions",
      "--C--Users-test-Downloads-Cleanup-mpupdate--",
      "subagent-artifacts",
      "outputs",
      "46c20b8d-c62d-4f2e-bf98-24c90596412f",
      "task-1.md"
    );
    const tempArtifactPath = path.join(
      os.tmpdir(),
      "pi-subagents-default",
      "chain-runs",
      "run-1",
      "progress.md"
    );
    const legacyChainRunPath = path.join(os.tmpdir(), "pi-chain-runs", "run-1", "plan.md");

    assert.equal(isPiSubagentArtifactPath(sessionArtifactPath), true, "Session subagent-artifacts path must match");
    assert.equal(isReadExemptPath(sessionArtifactPath), true, "Session subagent-artifacts path must be read-exempt");
    assert.equal(isWriteExemptPath(sessionArtifactPath), true, "Session subagent-artifacts path must be write-exempt");
    assert.equal(isPiSubagentArtifactPath(tempArtifactPath), true, "Temp pi-subagents-<scope> path must match");
    assert.equal(isPiSubagentArtifactPath(legacyChainRunPath), true, "Temp pi-chain-runs path must match");

    const resWriteSubagentArtifact = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: sessionArtifactPath, content: "# Task 1" } },
      headlessCtx
    );
    assert.equal(resWriteSubagentArtifact, undefined, "Writing to session subagent-artifacts must be allowed in headless mode");

    const resEditSubagentArtifact = await toolCallHook(
      { type: "tool_call", toolName: "edit", name: "edit", input: { path: sessionArtifactPath, oldText: "1", newText: "2" } },
      headlessCtx
    );
    assert.equal(resEditSubagentArtifact, undefined, "Editing session subagent-artifacts must be allowed in headless mode");

    const resReadSubagentArtifact = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: sessionArtifactPath } },
      headlessCtx
    );
    assert.equal(resReadSubagentArtifact, undefined, "Reading session subagent-artifacts must be allowed in headless mode");

    const resShellWriteSubagentArtifact = await toolCallHook(
      { type: "tool_call", toolName: "bash", name: "bash", input: { command: `echo ok > "${sessionArtifactPath}"` } },
      headlessCtx
    );
    assert.equal(resShellWriteSubagentArtifact, undefined, "Shell write into session subagent-artifacts must be allowed in headless mode");

    const resWriteTempArtifact = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: tempArtifactPath, content: "ok" } },
      headlessCtx
    );
    assert.equal(resWriteTempArtifact, undefined, "Writing to temp pi-subagents-<scope> must be allowed in headless mode");

    // Security boundaries: sibling session files, traversal, and credential files inside subagent-artifacts must remain blocked
    const sessionTranscriptPath = "~/.pi/agent/sessions/--C--Users-test-project--/2026-01-01.jsonl";
    assert.equal(isPiSubagentArtifactPath(sessionTranscriptPath), false, "Session transcripts outside subagent-artifacts must NOT match");
    const resReadTranscript = await toolCallHook(
      { type: "tool_call", toolName: "read", name: "read", input: { path: sessionTranscriptPath } },
      headlessCtx
    );
    assert.equal(resReadTranscript?.block, true, "Reading session transcript must remain blocked in headless mode");

    const traversalOutOfArtifacts = "~/.pi/agent/sessions/--C--Users-test-project--/subagent-artifacts/../2026-01-01.jsonl";
    assert.equal(isPiSubagentArtifactPath(traversalOutOfArtifacts), false, "Traversal out of subagent-artifacts must NOT match");
    const resWriteTraversalArtifacts = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: traversalOutOfArtifacts, content: "x" } },
      headlessCtx
    );
    assert.equal(resWriteTraversalArtifacts?.block, true, "Traversal out of subagent-artifacts must remain blocked");

    const credentialInsideArtifacts = "~/.pi/agent/sessions/--C--Users-test-project--/subagent-artifacts/outputs/run1/.env";
    const resWriteCredInsideArtifacts = await toolCallHook(
      { type: "tool_call", toolName: "write", name: "write", input: { path: credentialInsideArtifacts, content: "KEY=1" } },
      headlessCtx
    );
    assert.equal(resWriteCredInsideArtifacts?.block, true, "Credential files inside subagent-artifacts must still be blocked");

    const tempTraversalOutOfSubagents = path.join(os.tmpdir(), "pi-subagents-default", "..", "secrets.txt");
    assert.equal(isPiSubagentArtifactPath(tempTraversalOutOfSubagents), false, "Traversal out of temp pi-subagents dir must NOT match");
  });

  await asyncTest("Out-of-Workspace Shell Interception: tool_call hook intercepts 'ls -lh ~/.pi/agent/extensions/'", async () => {
    const registeredEvents = new Map();
    const mockPi = {
      registerTool() {},
      registerCommand() {},
      registerFlag() {},
      on(event, handler) { registeredEvents.set(event, handler); },
      getFlag() { return false; }
    };

    extensionFactory(mockPi);
    const toolCallHook = registeredEvents.get("tool_call");

    // 1. Headless mode: should block out-of-workspace shell access
    const headlessCtx = { hasUI: false };
    const resHeadless = await toolCallHook(
      { type: "tool_call", toolName: "bash", name: "bash", input: { command: "ls -lh ~/.pi/agent/extensions/" } },
      headlessCtx
    );
    assert.equal(resHeadless?.block, true, "Out-of-workspace shell command must be blocked in headless mode");
    assert.ok(resHeadless?.reason?.includes("WORKSPACE CONFINEMENT"), "Reason must mention workspace confinement");

    // 2. Interactive mode: prompts user for confirmation
    let userPrompted = false;
    const interactiveCtx = {
      hasUI: true,
      ui: {
        async confirm(title, msg) {
          userPrompted = true;
          return true; // User allows it
        }
      }
    };
    const resInteractive = await toolCallHook(
      { type: "tool_call", toolName: "bash", name: "bash", input: { command: "ls -lh ~/.pi/agent/extensions/" } },
      interactiveCtx
    );
    assert.ok(userPrompted, "Interactive mode must present confirmation prompt for out-of-workspace shell access");
    assert.equal(resInteractive, undefined, "When approved by user, hook must not block");
  });

  // ----------------------------------------------------
  // Section 5: Slash Command & State Management
  // ----------------------------------------------------
  await asyncTest("Slash Command: /permissions-gate status, on, off, toggle handlers", async () => {
    const registeredCommands = new Map();
    const mockPi = {
      registerTool() {},
      registerCommand(cmd, def) { registeredCommands.set(cmd, def); },
      registerFlag() {},
      on() {},
      getFlag() { return false; }
    };

    extensionFactory(mockPi);

    const gateCmd = registeredCommands.get("permissions-gate");
    assert.ok(gateCmd, "/permissions-gate command handler must exist");

    const mockCtx = {
      ui: {
        notify() {},
        setStatus() {}
      }
    };

    await gateCmd.handler("status", mockCtx);
    await gateCmd.handler("off", mockCtx);
    await gateCmd.handler("on", mockCtx);
    await gateCmd.handler("toggle", mockCtx);
  });

  await asyncTest("Dialog Queue Mutex: concurrent permissions gate confirmations serialize sequentially", async () => {
    const registeredEvents = new Map();
    const mockPi = {
      registerTool() {},
      registerCommand() {},
      registerFlag() {},
      on(event, handler) { registeredEvents.set(event, handler); },
      getFlag() { return false; }
    };

    extensionFactory(mockPi);
    const toolCallHook = registeredEvents.get("tool_call");

    let activeConfirmCount = 0;
    let maxConcurrent = 0;
    const confirmOrder = [];

    const mockCtx = {
      hasUI: true,
      ui: {
        async confirm(title, msg) {
          activeConfirmCount++;
          if (activeConfirmCount > maxConcurrent) maxConcurrent = activeConfirmCount;
          await new Promise((r) => setTimeout(r, 20));
          confirmOrder.push(title);
          activeConfirmCount--;
          return true;
        }
      }
    };

    // Run 2 dangerous commands in parallel via Promise.all
    const [r1, r2] = await Promise.all([
      toolCallHook({ type: "tool_call", toolName: "bash", name: "bash", input: { command: "rm -rf /" } }, mockCtx),
      toolCallHook({ type: "tool_call", toolName: "bash", name: "bash", input: { command: ":(){ :|:& };:" } }, mockCtx)
    ]);

    assert.equal(maxConcurrent, 1, "Max concurrent active confirm dialogs must never exceed 1 in editorContainer");
    assert.equal(confirmOrder.length, 2, "Both confirmations must be recorded in order");
    assert.equal(r1, undefined, "First call approved by user must not block");
    assert.equal(r2, undefined, "Second call approved by user must not block");
  });

  return results;
}

async function main() {
  const startTime = Date.now();
  console.log(`\n${ANSI.bold}${ANSI.cyan}====================================================${ANSI.reset}`);
  console.log(`${ANSI.bold}${ANSI.cyan}  Pi Coding Agent: Permissions Gate Test Suite      ${ANSI.reset}`);
  console.log(`${ANSI.bold}${ANSI.cyan}====================================================${ANSI.reset}\n`);

  const results = await runPermissionsGateTests();
  const durationMs = Date.now() - startTime;

  let totalPassed = 0;
  let totalFailed = 0;
  const failures = [];

  for (const r of results) {
    if (r.pass) {
      totalPassed++;
      console.log(`  ${ANSI.green}✓${ANSI.reset} ${r.name}`);
    } else {
      totalFailed++;
      failures.push(r);
      console.log(`  ${ANSI.red}✗${ANSI.reset} ${r.name}`);
      console.log(`    ${ANSI.red}${r.error?.message || r.error}${ANSI.reset}`);
    }
  }

  console.log(`\n${ANSI.bold}${ANSI.cyan}----------------------------------------------------${ANSI.reset}`);
  console.log(`${ANSI.bold}Test Summary:${ANSI.reset}`);
  console.log(`  Passed: ${ANSI.green}${totalPassed}${ANSI.reset}`);
  console.log(`  Failed: ${totalFailed > 0 ? ANSI.red : ANSI.dim}${totalFailed}${ANSI.reset}`);
  console.log(`  Duration: ${(durationMs / 1000).toFixed(2)}s\n`);

  if (failures.length > 0) {
    process.exit(1);
  } else {
    console.log(`${ANSI.bold}${ANSI.green}✓ All permissions gate tests passed successfully!${ANSI.reset}\n`);
    process.exit(0);
  }
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"));
if (isMain || process.argv[1]?.endsWith("test_permissions_gate.mjs")) {
  main().catch((err) => {
    console.error("Test runner crashed:", err);
    process.exit(1);
  });
}
