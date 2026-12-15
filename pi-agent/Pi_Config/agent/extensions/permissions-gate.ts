import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { getAgentDir, getPackageDir, isToolCallEventType } from "@earendil-works/pi-coding-agent";
import * as path from "node:path";
import * as os from "node:os";

/**
 * Permissions Gate Extension for Pi Coding Agent
 *
 * Provides granular pre-execution security guards, safety barriers, and workspace
 * confinement for tool calls made by autonomous coding agents.
 *
 * Intercepted Tools & Commands:
 * - `bash`: Intercepts dangerous system destruction commands, fork bombs, recursive agent execution,
 *   forceful git deletions, elevated privileges (sudo/doas), credential exfiltration, and out-of-workspace paths.
 * - `read`: Guards against reading sensitive credential files (.env, .ssh, AWS/Kube keys) or arbitrary system paths outside workspace.
 * - `write` / `edit`: Prevents silent overwriting of sensitive credential files and accidental out-of-workspace modifications.
 * - `/permissions-gate`: Slash command to toggle or inspect the permission gate ([status|on|off|toggle]).
 *
 * Configuration & CLI Flags:
 * - `--no-permissions-gate`: CLI flag to disable permissions gate for unattended/automated runs.
 * - `PI_PERMISSIONS_GATE`: Environment variable override (set to "0" or "false" to disable).
 * - `PI_GATES`: Master environment variable override (set to "0" or "false" to disable all gates).
 */

const CONFIRM_TIMEOUT_MS = 30000; // 30-second countdown timer auto-defaulting to No (blocked)

/**
 * Evaluates whether a gate should be active at startup based on CLI flags and environment variables.
 */
function isGateInitiallyEnabled(gateKey: string, flagName: string, pi?: ExtensionAPI): boolean {
  if (pi && typeof pi.getFlag === "function" && pi.getFlag(flagName) === true) {
    return false;
  }
  if (process.argv.includes(`--${flagName}`) || process.argv.includes("--no-gates")) {
    return false;
  }

  const master = process.env.PI_GATES?.trim().toLowerCase();
  if (master && ["0", "false", "off", "disable", "disabled", "no"].includes(master)) {
    return false;
  }

  const val = process.env[gateKey]?.trim().toLowerCase();
  if (val && ["0", "false", "off", "disable", "disabled", "no"].includes(val)) {
    return false;
  }

  return true;
}

/**
 * Mutex queue ensuring concurrent tool calls present confirmation dialogs sequentially
 * rather than displacing/overwriting each other in Pi's single-slot editorContainer.
 */
let gateDialogQueue: Promise<void> = Promise.resolve();

async function promptConfirmation(
  ctx: any,
  title: string,
  message: string
): Promise<boolean> {
  if (!ctx.hasUI || !ctx.ui) {
    return false;
  }

  const g = globalThis as any;
  let releaseTurn: () => void = () => {};
  const currentTurn = new Promise<void>((r) => { releaseTurn = r; });
  const previousTurn: Promise<any> = g.__piDialogQueue || gateDialogQueue;
  gateDialogQueue = previousTurn.then(() => currentTurn, () => currentTurn);
  g.__piDialogQueue = gateDialogQueue;

  try {
    await previousTurn;
    return await ctx.ui.confirm(title, message, { timeout: CONFIRM_TIMEOUT_MS });
  } catch {
    return false;
  } finally {
    releaseTurn();
  }
}

/**
 * Dangerous bash command regex patterns with human-readable violation explanations.
 */
interface DangerousPattern {
  name: string;
  regex: RegExp;
  reason: string;
}

export const DANGEROUS_BASH_PATTERNS: DangerousPattern[] = [
  {
    name: "Recursive Agent Execution",
    regex: /(?:^|\s|;|&&|\|\|)(?:npx\s+|bunx\s+|pnpm\s+dlx\s+)?pi(?:\.exe)?(?:\s+|$)(?!-v|--version|-h|--help)/i,
    reason: "Prevented recursive Pi agent invocation within shell."
  },
  {
    name: "Filesystem Destruction",
    regex: /(?:\brm\s+(?:-[a-zA-Z]+\s+)*(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|-[a-zA-Z]*r[a-zA-Z]*\s+-[a-zA-Z]*f[a-zA-Z]*|-[a-zA-Z]*f[a-zA-Z]*\s+-[a-zA-Z]*r[a-zA-Z]*)\s+(?:[\/\\]|~|\$HOME|\%USERPROFILE\%|[a-zA-Z]:[\\\/])|\b(?:Remove-Item|ri|rmdir|del|rd|erase)\b(?=.*(?:-(?:recurse|r)\b|\/s\b))(?=.*(?:-(?:force|f)\b|\/q\b))(?=.*(?:[a-zA-Z]:[\\\/]?$|[a-zA-Z]:[\\\/](?:\*|\s|$)|~(?:\s|$|[\\\/]\*)|[\/\\](?:\s|$|\*)|\$env:(?:SystemDrive|USERPROFILE|HOME)|\%(?:SystemDrive|USERPROFILE)\%|\$HOME)).*)/i,
    reason: "Root or home directory recursive forceful removal is forbidden."
  },
  {
    name: "Disk Partitioning & Formatting",
    regex: /\b(?:mkfs|wipefs|fdisk|parted|gdisk|diskpart|Format-Volume|Clear-Disk|Initialize-Disk)\b|\bdd\s+if=|\bformat\s+[a-zA-Z]:/i,
    reason: "Low-level disk format/write operations are blocked."
  },
  {
    name: "Unsafe Permission Modification",
    regex: /\bchmod\s+-[a-zA-Z]*R\s+777\s+(?:[\/\\]|~|\$HOME)/i,
    reason: "Unrestricted global recursive permission modification is blocked."
  },
  {
    name: "Unsafe Execution Policy",
    regex: /\bSet-ExecutionPolicy\b[\s\S]*?\b(?:Unrestricted|Bypass)\b/i,
    reason: "Unrestricted PowerShell execution policy change is blocked."
  },
  {
    name: "Fork Bomb",
    regex: /:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:/,
    reason: "Fork bomb execution pattern detected."
  },
  {
    name: "Destructive Working Tree Discard",
    regex: /\bgit\s+(?:clean\s+(?:[^\n;&|]*\s+)?(?:-[a-zA-Z]*f[a-zA-Z]*|--force)|reset\s+--(?:hard|merge|keep)|checkout\s+(?:[^\n;&|]*\s+)?(?:--\s+\.|\.|-[a-zA-Z]*f[a-zA-Z]*|--force)|restore\s+(?:[^\n;&|]*\s+)?(?:\.|\*\.|--worktree|-W|-s\s+HEAD))\b/i,
    reason: "Command permanently discards uncommitted working tree modifications."
  },
  {
    name: "Force Branch Deletion",
    regex: /\bgit\s+branch\s+(?:[^\n;&|]*\s+)?(?:-[a-zA-Z]*D[a-zA-Z]*|--delete\s+--force|-d\s+-f)\b/i,
    reason: "Force-deleting a branch can destroy unmerged commits."
  },
  {
    name: "Force Push",
    regex: /\bgit\s+push\s+(?:[^\n;&|]*\s+)?(?:-[a-zA-Z]*f[a-zA-Z]*|--force(?!-with-lease)|\+\S+:\S+)\b/i,
    reason: "Force-pushing can overwrite remote branch history and erase commits."
  },
  {
    name: "Stash Deletion",
    regex: /\bgit\s+stash\s+(?:clear|drop)\b/i,
    reason: "Permanently deletes uncommitted stashed changes."
  },
  {
    name: "Elevated Privileges",
    regex: /(?:^|\s|;|&&|\|\|)(?:sudo|doas|runas|gsudo)\s+|\bStart-Process\b[\s\S]*?-Verb\s+RunAs/i,
    reason: "Command requests elevated/root privileges."
  }
];

export const BASH_CREDENTIAL_ACCESS_REGEX = /(?:^|[\s\/'"\\])(?:\.env(?:\.[\w-]+)?|\.ssh(?:[\\\/][\w.-]+)?|\.aws(?:[\\\/][\w.-]+)?|\.kube(?:[\\\/]config)?|\.pi[\\\/]agent[\\\/]auth\.json|\.git-credentials|\.npmrc|\.pypirc|\.netrc|\.docker[\\\/]config\.json|\.gnupg[\\\/]?|\.bash_history|\.zsh_history|etc[\\\/]shadow|etc[\\\/]master\.passwd|id_rsa|id_ed25519|id_ecdsa|id_dsa|service_account.*\.json|client_secret.*\.json|\w+\.(?:pem|key|p12|pfx))\b/i;

export const CREDENTIAL_FILE_PATTERNS = [
  /(?:^|[\\\/])\.env(?:\.[\w-]+)?$/i,
  /(?:^|[\\\/])\.ssh(?:[\\\/].*)?$/i,
  /(?:^|[\\\/])(?:id_rsa|id_ed25519|id_ecdsa|id_dsa)$/i,
  /(?:^|[\\\/])\.aws(?:[\\\/](?:credentials|config))?$/i,
  /(?:^|[\\\/])\.kube(?:[\\\/]config)?$/i,
  /(?:^|[\\\/])\.pi[\\\/]agent[\\\/]auth\.json$/i,
  /(?:^|[\\\/])\.git-credentials$/i,
  /(?:^|[\\\/])\.npmrc$/i,
  /(?:^|[\\\/])\.pypirc$/i,
  /(?:^|[\\\/])\.netrc$/i,
  /(?:^|[\\\/])\.gnupg(?:[\\\/]|$)/i,
  /(?:^|[\\\/])\.docker[\\\/]config\.json$/i,
  /(?:^|[\\\/])(?:\.bash_history|\.zsh_history|\.ps_history|ConsoleHost_history\.txt)$/i,
  /(?:^|[\\\/])(?:etc[\\\/]shadow|etc[\\\/]master\.passwd)$/i,
  /(?:^|[\\\/]).*\.(?:pem|key|p12|pfx)$/i,
  /(?:^|[\\\/])(?:service_account|client_secret).*\.json$/i
];

export function isOutsideWorkspace(targetPath: string, workspaceRoot?: string): boolean {
  if (!targetPath) return false;
  const root = workspaceRoot || getWorkspaceRoot();

  // Local filesystem path resolution with ~, @, unicode spaces, and shell drive normalization
  const normTarget = normalizePath(targetPath, root);
  const normRoot = normalizePath(root);

  const cmpTarget = process.platform === "win32" ? normTarget.toLowerCase() : normTarget;
  const cmpRoot = process.platform === "win32" ? normRoot.toLowerCase() : normRoot;

  const rel = path.relative(cmpRoot, cmpTarget);
  if (!rel) return false;
  return rel === ".." || rel.startsWith("../") || rel.startsWith("..\\") || path.isAbsolute(rel);
}

export function isCredentialFile(targetPath: string): boolean {
  if (!targetPath) return false;
  const raw = targetPath.trim();
  const norm = normalizePath(raw);
  return CREDENTIAL_FILE_PATTERNS.some(p => p.test(raw) || p.test(norm));
}

export function isSensitiveSystemPath(targetPath: string): boolean {
  if (!targetPath) return false;
  const raw = targetPath.trim().replace(/\\/g, "/").toLowerCase();
  const norm = normalizePath(targetPath).toLowerCase();
  const home = os.homedir().replace(/\\/g, "/").toLowerCase();

  // Root / system sensitive directories
  const sensitiveRegex = /^(?:[a-z]:)?\/(?:etc|var|usr|bin|sbin|sys|proc|dev|boot|root|System|Library|Windows|Program Files|Program Files \(x86\)|ProgramData)\b/i;
  if (sensitiveRegex.test(raw) || sensitiveRegex.test(norm)) {
    return true;
  }

  // Home-anchored user configuration
  if (norm.startsWith(`${home}/.config/`) ||
      norm.startsWith(`${home}/.cargo/`) ||
      norm.startsWith(`${home}/.gnupg`) ||
      norm.startsWith(`${home}/.npmrc`)) {
    return true;
  }

  return false;
}

export function getWorkspaceRoot(): string {
  return process.cwd();
}

const UNICODE_SPACES = /[\u00A0\u2000-\u200A\u202F\u205F\u3000]/g;

/**
 * Convert Git Bash, MSYS, Cygwin, and WSL drive paths (/c/..., /mnt/c/..., /cygdrive/c/...)
 * to a form native Windows APIs accept (C:/...).
 */
export function normalizeWindowsShellPath(filePath: string): string {
  if (!filePath.startsWith("/") || filePath.startsWith("//") || filePath.includes("\\")) {
    return filePath;
  }
  const match = filePath.match(/^\/(?:mnt\/|cygdrive\/)?([a-z])(?:\/(.*))?$/i);
  if (!match) {
    return filePath;
  }
  const suffix = match[2] ?? "";
  return `${match[1].toUpperCase()}:/${suffix}`;
}

/**
 * Normalizes and expands paths for uniform analysis.
 */
export function normalizePath(targetPath: string, baseDir?: string): string {
  if (!targetPath) return "";
  const home = os.homedir().replace(/\\/g, "/");
  let p = targetPath
    .trim()
    .replace(UNICODE_SPACES, " ")
    .replace(/^['"]+|['"]+$/g, "")
    .replace(/^@/, "")
    .replace(/\\/g, "/");

  // Tilde and shell/PowerShell home variable expansion
  if (p === "~" || p.startsWith("~/")) {
    p = home + p.slice(1);
  } else {
    p = p
      .replace(/^\$env:(?:userprofile|home)(?:\/|$)/i, `${home}/`)
      .replace(/^\$home(?:\/|$)/i, `${home}/`)
      .replace(/^%userprofile%(?:\/|$)/i, `${home}/`);
  }

  // Windows shell drive normalization: /c/..., /mnt/c/..., /cygdrive/c/... -> C:/...
  if (process.platform === "win32") {
    p = normalizeWindowsShellPath(p);
  }

  const resolvedBase = baseDir
    ? (process.platform === "win32"
        ? normalizeWindowsShellPath(baseDir.trim().replace(/\\/g, "/"))
        : baseDir.trim().replace(/\\/g, "/"))
    : getWorkspaceRoot();

  try {
    return (path.isAbsolute(p) ? path.resolve(p) : path.resolve(resolvedBase, p)).replace(/\\/g, "/");
  } catch {
    return p;
  }
}

/**
 * Checks if a target path is located inside the global Pi or Agent skills directory.
 * Handles ~ expansion, Windows/POSIX slashes, Git Bash/WSL/Cygwin drive prefixes, and environment variables.
 */
export function isGlobalSkillPath(targetPath: string): boolean {
  if (!targetPath) return false;

  const home = os.homedir().replace(/\\/g, "/").toLowerCase();
  const norm = normalizePath(targetPath).toLowerCase();

  const skillDirs = [
    `${home}/.pi/agent/skills`,
    `${home}/.agents/skills`,
    `${home}/.gemini/config/skills`
  ];

  try {
    if (typeof getAgentDir === "function") {
      const customAgentSkills = `${normalizePath(getAgentDir()).toLowerCase()}/skills`;
      if (!skillDirs.includes(customAgentSkills)) {
        skillDirs.push(customAgentSkills);
      }
    }
  } catch {
    // Fallback to standard skill directories if getAgentDir fails
  }

  return skillDirs.some(dir => norm === dir || norm.startsWith(`${dir}/`));
}

/**
 * Checks if a target path is inside Pi's own installed package/releases directory
 * or installed Pi npm packages (`~/.pi/agent/npm/node_modules`), where Pi's and
 * package README.md, docs/, skills/, prompts/, schemas/, and code reside.
 */
export function isPiDocsOrPackagePath(targetPath: string): boolean {
  if (!targetPath) return false;

  const home = os.homedir().replace(/\\/g, "/").toLowerCase();
  const norm = normalizePath(targetPath).toLowerCase();

  const allowedDirs = [
    `${home}/.pi/agent/install/releases`,
    `${home}/.pi/agent/npm/node_modules`
  ];

  try {
    if (typeof getAgentDir === "function") {
      const agentDir = normalizePath(getAgentDir()).toLowerCase();
      for (const rel of ["install/releases", "npm/node_modules"]) {
        const dir = `${agentDir}/${rel}`;
        if (!allowedDirs.includes(dir)) {
          allowedDirs.push(dir);
        }
      }
    }
    if (typeof getPackageDir === "function") {
      const pkgDir = normalizePath(getPackageDir()).toLowerCase();
      if (pkgDir && !allowedDirs.includes(pkgDir)) {
        allowedDirs.push(pkgDir);
      }
    }
  } catch {
    // Fallback to standard release path if config helpers fail
  }

  return allowedDirs.some(dir => norm === dir || norm.startsWith(`${dir}/`));
}

/**
 * Checks if a target path is a Pi clipboard image paste stored in the OS/user temp directory.
 * Only permits image files matching `pi-clipboard-<uuid>.<ext>` directly inside the temp root.
 */
export function isPiClipboardImagePath(targetPath: string): boolean {
  if (!targetPath) return false;

  const home = os.homedir().replace(/\\/g, "/").toLowerCase();
  const norm = normalizePath(targetPath).toLowerCase();
  const dir = path.posix.dirname(norm);
  const base = path.posix.basename(norm);

  if (!/^pi-clipboard-[0-9a-f-]+\.(?:png|jpe?g|gif|webp)$/i.test(base)) {
    return false;
  }

  const tempDirs = new Set([
    normalizePath(os.tmpdir()).toLowerCase(),
    `${home}/appdata/local/temp`,
    "/tmp"
  ]);

  return tempDirs.has(dir);
}

/**
 * Checks if a target path is inside Pi's subagent artifact or chain-run storage directories:
 * - Session-scoped: `<agentDir>/sessions/<session-slug>/(subagent-artifacts|chain-runs)/...`
 * - Temp-scoped: `<tempDir>/(pi-subagents-<scope>|pi-chain-runs)/...`
 * Never matches sibling session transcripts, `auth.json`, or arbitrary temp files.
 */
export function isPiSubagentArtifactPath(targetPath: string): boolean {
  if (!targetPath) return false;

  const home = os.homedir().replace(/\\/g, "/").toLowerCase();
  const norm = normalizePath(targetPath).toLowerCase();

  const sessionDirs = [`${home}/.pi/agent/sessions`];
  try {
    if (typeof getAgentDir === "function") {
      const customSessions = `${normalizePath(getAgentDir()).toLowerCase()}/sessions`;
      if (!sessionDirs.includes(customSessions)) {
        sessionDirs.push(customSessions);
      }
    }
  } catch {
    // Fallback to default ~/.pi/agent/sessions if getAgentDir fails
  }

  for (const sessionsDir of sessionDirs) {
    const prefix = `${sessionsDir}/`;
    if (norm.startsWith(prefix)) {
      const rel = norm.slice(prefix.length);
      if (/^[^/]+\/(?:subagent-artifacts|chain-runs)(?:\/.*)?$/.test(rel)) {
        return true;
      }
    }
  }

  const tempDirs = new Set([
    normalizePath(os.tmpdir()).toLowerCase(),
    `${home}/appdata/local/temp`,
    "/tmp"
  ]);

  for (const tempDir of tempDirs) {
    const prefix = `${tempDir}/`;
    if (norm.startsWith(prefix)) {
      const rel = norm.slice(prefix.length);
      if (/^(?:pi-subagents-[a-z0-9._-]+|pi-chain-runs)(?:\/.*)?$/.test(rel)) {
        return true;
      }
    }
  }

  return false;
}

/**
 * Checks if a path is exempted for read-only inspection (global skills, Pi's own docs/package, Pi clipboard image pastes, or Pi subagent artifacts).
 */
export function isReadExemptPath(targetPath: string): boolean {
  return (
    isGlobalSkillPath(targetPath) ||
    isPiDocsOrPackagePath(targetPath) ||
    isPiClipboardImagePath(targetPath) ||
    isPiSubagentArtifactPath(targetPath)
  );
}

/**
 * Checks if a path is exempted for out-of-workspace writes/edits (Pi subagent artifacts & chain runs).
 * Credential and sensitive system path checks still run before this exemption.
 */
export function isWriteExemptPath(targetPath: string): boolean {
  return isPiSubagentArtifactPath(targetPath);
}

const SHELL_MUTATION_REGEX = /(?:^|[\s;|&()])(?:rm|mv|cp|mkdir|rmdir|touch|chmod|chown|ln|install|dd|shred|unlink|truncate|tee|Remove-Item|ri|del|erase|rd|Move-Item|mi|move|Copy-Item|cpi|copy|New-Item|ni|Set-Content|sc|Add-Content|ac|Clear-Content|clc|Out-File|Rename-Item|rni|ren)\b|\bsed\s+(?:-[a-zA-Z]*i|--in-place)\b|(?:^|[^<>&\d-])>{1,2}(?![>&=])/i;

/**
 * Detects whether a shell command performs filesystem writes/mutations or redirections.
 */
export function isMutatingShellCommand(command: string): boolean {
  if (!command) return false;
  return SHELL_MUTATION_REGEX.test(command);
}

const BENIGN_SHELL_PATHS = new Set([
  "/dev/null",
  "/dev/stdin",
  "/dev/stdout",
  "/dev/stderr",
  "/dev/zero",
  "/dev/random",
  "/dev/urandom"
]);

/**
 * Extracts potential path arguments from a shell command string (e.g. rg, ck, fd, cat, python).
 */
export function extractPathTokens(command: string): string[] {
  if (!command) return [];

  // Match path tokens:
  // 1. Tildes & Home Env Vars: ~/foo, ~, $HOME/foo, $env:USERPROFILE\foo, %USERPROFILE%\foo
  // 2. Directory traversals: .. or ../ or ./.. or ./../foo or ../../foo
  // 3. Windows drives: C:\foo or C:/foo
  // 4. Root/system/shell paths: /c/foo, /mnt/c/foo, /cygdrive/c/foo, /etc/foo, /var/foo, /Users/foo, etc.
  const pathRegex = /(?:^|[\s"'=<>|&;(])((?:(?:\$env:(?:userprofile|home)|\$home|%userprofile%)(?:[\/\\][\w.\\\/-]+)+|~(?:[\/\\][\w.-]+)*|(?:\.[\/\\])*\.\.(?:[\/\\][\w.\\\/-]*)?|[a-zA-Z]:[\\\/][\w.\\\/-]+|\/(?:(?:mnt|cygdrive)\/[a-zA-Z](?:\/|$)|[a-zA-Z]\/|etc|var|usr|home|tmp|opt|root|bin|sbin|boot|dev|sys|proc|windows|program files|users)[\w.\\\/-]*))/gi;

  const results: string[] = [];
  let match: RegExpExecArray | null;

  while ((match = pathRegex.exec(command)) !== null) {
    const raw = (match[1] || "").trim();
    if (!raw) continue;

    const norm = raw.replace(/\\/g, "/").toLowerCase();
    if (BENIGN_SHELL_PATHS.has(norm)) continue;

    const clean = raw.replace(/['"]+$/, "");
    results.push(clean);
  }

  return results;
}

export default function (pi: ExtensionAPI) {
  // ----------------------------------------------------
  // 0. CLI Flag Registration
  // ----------------------------------------------------
  pi.registerFlag("no-permissions-gate", {
    description: "Disable permissions gate safety intercepts",
    type: "boolean"
  });

  let gateEnabled = isGateInitiallyEnabled("PI_PERMISSIONS_GATE", "no-permissions-gate", pi);

  // ----------------------------------------------------
  // 1. Slash Command: /permissions-gate
  // ----------------------------------------------------
  pi.registerCommand("permissions-gate", {
    description: "Toggle or inspect permissions gate (usage: /permissions-gate [status|on|off|toggle])",
    getArgumentCompletions(prefix: string) {
      const items = ["status", "on", "off", "toggle"];
      return items
        .filter((i) => i.startsWith(prefix.toLowerCase()))
        .map((i) => ({ value: i, label: i }));
    },
    handler: async (args, ctx) => {
      const sub = (args || "").trim().toLowerCase();

      if (sub === "status" || sub === "info") {
        ctx.ui.notify(`Permissions Gate is currently: ${gateEnabled ? "ENABLED (Active)" : "DISABLED (Bypassed)"}`, "info");
        return;
      }

      if (sub === "on" || sub === "enable") {
        gateEnabled = true;
      } else if (sub === "off" || sub === "disable") {
        gateEnabled = false;
      } else {
        // Default: toggle
        gateEnabled = !gateEnabled;
      }

      const stateText = gateEnabled ? "ENABLED (Enforcing safety & credential rules)" : "DISABLED (Bypassing guards)";
      ctx.ui.setStatus("permissions-gate", gateEnabled ? undefined : "⚠️ Permissions-Gate: OFF");
      ctx.ui.notify(`Permissions Gate: ${stateText}`, gateEnabled ? "info" : "warning");
    }
  });

  // ----------------------------------------------------
  // 2. Event Hook: tool_call Interception
  // ----------------------------------------------------
  pi.on("tool_call", async (event, ctx) => {
    if (!gateEnabled) return;

    const workspace = ctx?.cwd || getWorkspaceRoot();

    // --------------------------------------------------
    // A. Bash & PowerShell Tool Safety Inspection
    // --------------------------------------------------
    if (isToolCallEventType("bash", event) || isToolCallEventType("powershell", event)) {
      const command = event.input.command || "";

      // 1. Dangerous Command Regex Patterns
      for (const pattern of DANGEROUS_BASH_PATTERNS) {
        if (pattern.regex.test(command)) {
          if (!ctx.hasUI || !ctx.ui) {
            return {
              block: true,
              reason: `[SAFETY GUARD]: ${pattern.reason} Command: "${command}". (Headless mode auto-blocked)`
            };
          }

          const approved = await promptConfirmation(
            ctx,
            "⚠️ Dangerous Command Alert",
            `The agent wants to execute:\n\n${command}\n\nReason: ${pattern.reason}\n\nAllow execution?`
          );

          if (!approved) {
            return {
              block: true,
              reason: `[SAFETY GUARD BLOCKED BY USER]: ${pattern.reason}. Please choose a safer alternative.`
            };
          }
        }
      }

      // 2. Secret Credential Access via Bash
      if (BASH_CREDENTIAL_ACCESS_REGEX.test(command)) {
        if (!ctx.hasUI || !ctx.ui) {
          return {
            block: true,
            reason: `[SECRET PROTECTION]: Shell access to credential files is blocked in headless mode. Command: "${command}"`
          };
        }

        const approved = await promptConfirmation(
          ctx,
          "🔒 Credential Access Alert",
          `The agent wants to access sensitive secrets via shell:\n\n${command}\n\nAllow execution?`
        );

        if (!approved) {
          return {
            block: true,
            reason: `[SECRET PROTECTION BLOCKED BY USER]: Direct shell access to credential files was denied.`
          };
        }
      }

      // 3. Out-of-Workspace & Sensitive System Path Access via Shell (rg, ck, sc, fd, find, cat, etc.)
      const pathTokens = extractPathTokens(command);
      const mutatingShell = isMutatingShellCommand(command);
      for (const token of pathTokens) {
        if (isSensitiveSystemPath(token)) {
          if (!ctx.hasUI || !ctx.ui) {
            return {
              block: true,
              reason: `[SECRET PROTECTION]: Shell access to sensitive system path "${token}" is blocked in headless mode. Command: "${command}"`
            };
          }

          const approved = await promptConfirmation(
            ctx,
            "🔒 Sensitive System Path Access",
            `The agent wants to access a sensitive system path via shell:\n\nCommand: ${command}\nDetected Path: ${token}\n\nAllow execution?`
          );

          if (!approved) {
            return {
              block: true,
              reason: `[SECRET PROTECTION BLOCKED BY USER]: Shell access to "${token}" was denied.`
            };
          }
          break;
        }

        if (
          isOutsideWorkspace(token, workspace) &&
          (mutatingShell ? !isWriteExemptPath(token) : !isReadExemptPath(token))
        ) {
          if (!ctx.hasUI || !ctx.ui) {
            return {
              block: true,
              reason: `[WORKSPACE CONFINEMENT]: Shell command references path "${token}" outside workspace "${workspace}". Blocked in headless mode.`
            };
          }

          const approved = await promptConfirmation(
            ctx,
            "⚠️ Out-of-Workspace Shell Access",
            `The agent wants to execute a command targeting an external path:\n\nCommand: ${command}\nDetected Path: ${token}\nWorkspace: ${workspace}\n\nAllow execution?`
          );

          if (!approved) {
            return {
              block: true,
              reason: `[WORKSPACE CONFINEMENT BLOCKED BY USER]: Shell command targeting "${token}" outside workspace "${workspace}" was denied.`
            };
          }
          break;
        }
      }
    }

    // --------------------------------------------------
    // B. Read, Grep, Find & Ls Tool Inspection
    // --------------------------------------------------
    if (
      isToolCallEventType("read", event) ||
      isToolCallEventType("grep", event) ||
      isToolCallEventType("find", event) ||
      isToolCallEventType("ls", event)
    ) {
      const targetPath = event.input.path || "";
      const rawGlob = (
        isToolCallEventType("find", event)
          ? event.input.pattern
          : isToolCallEventType("grep", event)
            ? event.input.glob
            : ""
      ) || "";
      const cleanGlob = rawGlob.trim().replace(/^!+/, "");
      const searchBase = targetPath ? normalizePath(targetPath, workspace) : workspace;
      const globHasPathOrSecret = Boolean(
        cleanGlob && (/[\/\\]|^~|^\$|^%|^[a-zA-Z]:|^\.\./.test(cleanGlob) || isCredentialFile(cleanGlob))
      );
      const resolvedGlobPath = globHasPathOrSecret ? normalizePath(cleanGlob, searchBase) : "";
      const inspectTargets = [
        ...(targetPath ? [{ raw: targetPath, resolved: targetPath }] : []),
        ...(resolvedGlobPath ? [{ raw: rawGlob, resolved: resolvedGlobPath }] : [])
      ];

      for (const item of inspectTargets) {
        // 1. Sensitive file / credential protection
        if (isCredentialFile(item.raw) || isCredentialFile(item.resolved) || isSensitiveSystemPath(item.resolved)) {
          if (!ctx.hasUI || !ctx.ui) {
            return {
              block: true,
              reason: `[SECRET PROTECTION]: Access to sensitive path "${item.raw}" is blocked in headless mode.`
            };
          }

          const approved = await promptConfirmation(
            ctx,
            "🔒 Sensitive File Access",
            `The agent wants to access sensitive path:\n\n${item.raw}\n\nAllow access?`
          );

          if (!approved) {
            return {
              block: true,
              reason: `[SECRET PROTECTION BLOCKED BY USER]: Accessing "${item.raw}" was denied by user.`
            };
          }
        }

        // 2. Out of Workspace Read Confinement
        if (isOutsideWorkspace(item.resolved, workspace) && !isReadExemptPath(item.resolved)) {
          if (!ctx.hasUI || !ctx.ui) {
            return {
              block: true,
              reason: `[WORKSPACE CONFINEMENT]: Accessing path "${item.raw}" outside active workspace "${workspace}". Blocked in headless mode.`
            };
          }

          const approved = await promptConfirmation(
            ctx,
            "⚠️ Out-of-Workspace Access",
            `Target: ${item.raw}\nWorkspace: ${workspace}\n\nThe agent is attempting to access a path outside the project workspace.\n\nAllow access?`
          );

          if (!approved) {
            return {
              block: true,
              reason: `[WORKSPACE CONFINEMENT BLOCKED BY USER]: Access outside workspace "${workspace}" was denied.`
            };
          }
        }
      }
    }

    // --------------------------------------------------
    // C. Write & Edit Tool Confinement & Secret Overwrite
    // --------------------------------------------------
    if (isToolCallEventType("write", event) || isToolCallEventType("edit", event)) {
      const targetPath = event.input.path || "";

      // 1. Block secret file overwrites
      if (isCredentialFile(targetPath) || isSensitiveSystemPath(targetPath)) {
        if (!ctx.hasUI || !ctx.ui) {
          return {
            block: true,
            reason: `[SECRET PROTECTION]: Modifying sensitive file "${targetPath}" is blocked in headless mode.`
          };
        }

        const approved = await promptConfirmation(
          ctx,
          "⚠️ Sensitive File Modification",
          `The agent wants to write/edit sensitive file:\n\n${targetPath}\n\nAllow modification?`
        );

        if (!approved) {
          return {
            block: true,
            reason: `[SECRET PROTECTION BLOCKED BY USER]: Modifying "${targetPath}" was denied by user.`
          };
        }
      }

      // 2. Out of Workspace Confinement
      if (isOutsideWorkspace(targetPath, workspace) && !isWriteExemptPath(targetPath)) {
        if (!ctx.hasUI || !ctx.ui) {
          return {
            block: true,
            reason: `[WORKSPACE CONFINEMENT]: File "${targetPath}" is outside the active workspace "${workspace}". Blocked in headless mode.`
          };
        }

        const approved = await promptConfirmation(
          ctx,
          "⚠️ Out-of-Workspace Modification",
          `Target: ${targetPath}\nWorkspace: ${workspace}\n\nThe agent is attempting to modify a file outside the project workspace.\n\nAllow modification?`
        );

        if (!approved) {
          return {
            block: true,
            reason: `[WORKSPACE CONFINEMENT BLOCKED BY USER]: Modification outside workspace "${workspace}" was denied.`
          };
        }
      }
    }
  });

  pi.on("session_start", async (_event, ctx) => {
    gateDialogQueue = Promise.resolve();
    (globalThis as any).__piDialogQueue = Promise.resolve();
    if (typeof pi.getFlag === "function" && pi.getFlag("no-permissions-gate") === true) {
      gateEnabled = false;
    }
    if (!gateEnabled) {
      ctx.ui.setStatus("permissions-gate", "⚠️ Permissions-Gate: OFF");
    }
  });
}