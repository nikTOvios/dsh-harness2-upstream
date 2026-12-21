/**
 * dsh-harness2-upstream — DSH port of Google's Harness² (google-research/harness2).
 *
 * Thin DSH plugin shell around the Python adapter in ./harness2_dsh:
 *   - tool  harness2_refine : run Harness² expert refinement (proposer / selector /
 *                             recursion + harness library) on a coding task in an
 *                             isolated copy of a workspace;
 *   - tool  harness2_status : inspect the recorded runs under the runs root;
 *   - cmd   /harness2       : one-line status summary.
 *
 * Zero npm dependencies. The original Python package lives unmodified in
 * ./upstream; the adapter in ./harness2_dsh adds the DSH surface (AGENTS.md +
 * .agents/skills + scripts), the DshProposer channel (`dsh --profile <p> --json`)
 * and the generic DshTaskAdapter; the interpreter is ./.venv (Python 3.12).
 */
import { spawn } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const PLUGIN_ROOT = path.dirname(fileURLToPath(import.meta.url))
const DEFAULT_PYTHON = process.platform === 'win32'
  ? path.join(PLUGIN_ROOT, '.venv', 'Scripts', 'python.exe')
  : path.join(PLUGIN_ROOT, '.venv', 'bin', 'python')
const DSH_HOME = process.env.DSH_HOME || path.join(os.homedir(), '.dsh')
const DEFAULT_RUNS = path.join(DSH_HOME, 'harness2', 'runs')

export const name = 'harness2'

/** The DSH CLI shipped beside the running DSH executable, if it is there. */
function guessDshCli() {
  try {
    const cand = path.join(path.dirname(process.execPath), 'resources', 'runtime', 'cli', 'bin', 'dsh.cmd')
    if (existsSync(cand)) return cand
  } catch {}
  return ''
}

function normalizeConfig(raw) {
  const c = raw && typeof raw === 'object' ? raw : {}
  const s = (v) => (typeof v === 'string' ? v.trim() : '')
  return {
    python: s(c.python) || DEFAULT_PYTHON,
    dshCli: s(c.dshCli) || guessDshCli(),
    dshProfile: s(c.dshProfile) || 'harness2',
    runsRoot: s(c.runsRoot) || DEFAULT_RUNS,
    defaultMode: ['parallel', 'sequential', 'both'].includes(c.defaultMode) ? c.defaultMode : 'parallel',
    defaultK: Number.isInteger(c.defaultK) && c.defaultK >= 1 ? Math.min(c.defaultK, 4) : 1,
    defaultTimeout: Number.isFinite(c.defaultTimeout) && c.defaultTimeout >= 60 ? Math.floor(c.defaultTimeout) : 1800,
  }
}

function sessionCwd(exec) {
  const cwd = exec?.agent?.session?.header?.cwd
  return typeof cwd === 'string' && cwd ? cwd : process.cwd()
}

function text(value) {
  return [{ type: 'text', text: String(value) }]
}

function runPython(config, args, { signal, cwd = PLUGIN_ROOT } = {}) {
  return new Promise((resolve) => {
    if (!existsSync(config.python)) {
      resolve({
        code: -1,
        stdout: '',
        stderr: `Python interpreter not found: ${config.python} (expected the plugin .venv with Python 3.12)`,
      })
      return
    }
    const env = { ...process.env, PYTHONPATH: PLUGIN_ROOT, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' }
    if (config.dshCli) env.DSH_CLI = config.dshCli
    const child = spawn(config.python, ['-m', 'harness2_dsh.cli', ...args], {
      cwd,
      env,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    let stdout = ''
    let stderr = ''
    let settled = false
    const finish = (value) => {
      if (settled) return
      settled = true
      if (signal) {
        try { signal.removeEventListener?.('abort', onAbort) } catch {}
      }
      resolve(value)
    }
    const onAbort = () => {
      try { child.kill() } catch {}
    }
    child.stdout.setEncoding('utf8')
    child.stdout.on('data', (d) => { stdout += d })
    child.stderr.setEncoding('utf8')
    child.stderr.on('data', (d) => { stderr += d })
    if (signal) {
      if (signal.aborted) onAbort()
      else signal.addEventListener?.('abort', onAbort, { once: true })
    }
    child.on('error', (err) => finish({ code: -1, stdout, stderr: `${stderr}\nspawn error: ${err?.message ?? err}` }))
    child.on('close', (code) => finish({ code: code ?? -1, stdout, stderr }))
  })
}

function parseLastJsonLine(stdout) {
  const lines = String(stdout || '').split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    try { return JSON.parse(lines[i]) } catch {}
  }
  return null
}

function failure(error, extra = {}) {
  return { ok: false, error, ...extra }
}

function cliFailure(res, label) {
  const parsed = parseLastJsonLine(res.stdout)
  if (parsed && typeof parsed === 'object') return parsed
  const tail = (res.stderr || res.stdout || '').trim().slice(-2000)
  return failure(`${label} produced no JSON result (exit code ${res.code})`, { detail: tail })
}

function makeRefineTool(config) {
  return {
    name: 'harness2_refine',
    description:
      'Run Google Harness² (harness2) expert refinement on a coding task. Harness² spawns a DeepSeek Harness '
      + 'rollout that works on an isolated copy of the workspace under an editable surface (AGENTS.md, '
      + '.agents/skills, scripts), writes deliverables plus a reusable context/harness (prompt + reflection), '
      + 'then a selector picks the best harness, re-runs under it and recursively refines (schedule: k rollouts '
      + 'per step, harness library shared per domain). Every model session runs through DSH headless with the '
      + 'current DSH model. Use it for non-trivial coding tasks; it can take several minutes per rollout.',
    parameters: {
      type: 'object',
      properties: {
        task: {
          type: 'string',
          description: 'The task / requirement description handed to the Harness² rollouts (what to build or change).',
        },
        workspace: {
          type: 'string',
          description:
            'Absolute path of the project directory to work on. It is copied into an isolated run directory '
            + '(the original is left untouched). Defaults to the current session working directory.',
        },
        domain: {
          type: 'string',
          description: 'Domain label used to pool the harness library across runs (e.g. "web-game", "cli"). Default: general.',
        },
        task_id: {
          type: 'string',
          description: 'Identifier grouping the runs under the runs root. Default: derived from the task text.',
        },
        mode: {
          type: 'string',
          enum: ['parallel', 'sequential', 'both'],
          description:
            'Schedule arm: "parallel" (official schedule: k rollouts, select, re-run, recurse), '
            + '"sequential" (one rollout per step), "both" (run both arms). Default: parallel.',
        },
        k: {
          type: 'integer',
          description: 'Rollouts per step, 1..4 (higher = better coverage but slower and more tokens). Default: 1.',
        },
        timeout: {
          type: 'integer',
          description: 'Per-rollout wall-clock timeout in seconds (default 1800).',
        },
      },
      required: ['task'],
      additionalProperties: false,
    },
    output: {
      schema: { type: 'object', additionalProperties: true },
      render: (_args, value) => text(JSON.stringify(value, null, 2)),
    },
    async execute(args, exec) {
      const k = Number.isInteger(args?.k) ? Math.max(1, Math.min(4, args.k)) : config.defaultK
      const timeout = Number.isInteger(args?.timeout) ? Math.max(60, args.timeout) : config.defaultTimeout
      const workspace = (typeof args?.workspace === 'string' && args.workspace.trim()) || sessionCwd(exec)
      if (typeof args?.task !== 'string' || !args.task.trim()) return failure('harness2_refine: "task" is required')
      const job = {
        task: args.task,
        workspace,
        domain: typeof args.domain === 'string' && args.domain.trim() ? args.domain.trim() : 'general',
        mode: args.mode || config.defaultMode,
        k,
        timeout,
        dsh_profile: config.dshProfile,
        dsh_cli: config.dshCli,
        runs_root: config.runsRoot,
      }
      if (typeof args.task_id === 'string' && args.task_id.trim()) job.task_id = args.task_id.trim()

      const tmp = mkdtempSync(path.join(os.tmpdir(), 'h2-job-'))
      const jobFile = path.join(tmp, 'job.json')
      try {
        writeFileSync(jobFile, JSON.stringify(job, null, 2), 'utf8')
        const res = await runPython(config, ['run', '--job', jobFile], { signal: exec?.signal })
        const parsed = parseLastJsonLine(res.stdout)
        if (!parsed || typeof parsed !== 'object') return cliFailure(res, 'harness2 CLI run')
        if (res.code !== 0 && parsed.ok !== false) {
          parsed.ok = false
          if (!parsed.error) parsed.error = `harness2 CLI exited with code ${res.code}`
        }
        return parsed
      } finally {
        try { rmSync(tmp, { recursive: true, force: true }) } catch {}
      }
    },
  }
}

function makeStatusTool(config) {
  return {
    name: 'harness2_status',
    description: 'List the Harness² runs recorded under the runs root (task ids, status, per-mode selections, errors).',
    parameters: {
      type: 'object',
      properties: {
        runs_root: {
          type: 'string',
          description: 'Runs root directory to inspect. Default: the configured runs root (~/.dsh/harness2/runs).',
        },
      },
      additionalProperties: false,
    },
    output: {
      schema: { type: 'object', additionalProperties: true },
      render: (_args, value) => text(JSON.stringify(value, null, 2)),
    },
    async execute(args, exec) {
      const root = (typeof args?.runs_root === 'string' && args.runs_root.trim()) || config.runsRoot
      const res = await runPython(config, ['status', '--root', root], { signal: exec?.signal })
      const parsed = parseLastJsonLine(res.stdout)
      if (!parsed || typeof parsed !== 'object') return cliFailure(res, 'harness2 CLI status')
      return parsed
    },
  }
}

/** Exposed for offline self-checks only; not part of the DSH plugin surface. */
export const __internal = { normalizeConfig, makeRefineTool, makeStatusTool }

export function apply(ctx, rawConfig = {}) {
  const config = normalizeConfig(rawConfig)

  ctx.inject(['tools'], (tctx) => {
    tctx.tools.register(makeRefineTool(config))
    tctx.tools.register(makeStatusTool(config))
  })

  ctx.inject(['commands'], (cctx) => {
    cctx.commands.register({
      name: 'harness2',
      description: 'Harness² 运行状态',
      input: { hint: '[status]' },
      handler: async () => {
        const res = await runPython(config, ['status', '--root', config.runsRoot])
        const parsed = parseLastJsonLine(res.stdout)
        if (!parsed || typeof parsed !== 'object' || parsed.ok === false) {
          const msg = parsed?.error || (res.stderr || res.stdout || '').trim().slice(-600) || `exit code ${res.code}`
          return { kind: 'error', text: `Harness² 状态查询失败：${msg}` }
        }
        const items = Array.isArray(parsed.items) ? parsed.items : []
        const lines = [`Harness² runs_root: ${parsed.runs_root}（共 ${parsed.count ?? items.length} 条）`]
        if (items.length === 0) lines.push('还没有运行记录；用 harness2_refine 工具发起一次任务。')
        for (const it of items.slice(0, 8)) {
          const sel = Object.entries(it.selections || {})
            .map(([m, s]) => `${m}:${s.ok ? 'ok' : 'fail'}${s.chosen_label ? `(${s.chosen_label})` : ''}`)
            .join(' ')
          lines.push(`- ${it.mtime} ${it.task_id ?? '-'} [${it.status ?? '?'}] ${sel}`)
        }
        return { kind: 'success', text: lines.join('\n') }
      },
    })
  })
}