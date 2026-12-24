# dsh-harness2-upstream

把 Google 原版 **Harness²**（[`google-research/harness2`](https://github.com/google-research/harness2)，commit `68688175`）接进 **DeepSeek Harness（DSH）** 的插件：
**原版 Python 代码一字不改，外面加一层 DSH 适配层**。

An unofficial DeepSeek Harness (DSH) port of Google's Harness²: the original Python
package is kept unmodified under `upstream/`, and a thin adapter layer (`harness2_dsh/` +
`index.js`) makes DSH its substrate (rollouts + proposer/selector sessions all run through
`dsh --profile <name> --json`) and exposes it as DSH tools.

## 为什么有这个仓库

- Google 官方的 `google-research/harness2` 是一个独立的 Python 框架：它自带核心方法（harness 树、
  recursive refinement、proposer / selection、harness library），但只带了 `opencode` / `codex`
  两个 substrate 和三套 benchmark，**本身不是 DSH 插件**，默认也只支持 OpenCode / Claude CLI 通道和 GCP 凭据。
- DSH 插件市场里的 `dsh-harness2`（社区作者 Asiu-x）不是 Google 官方代码，且针对 DSH 0.1.x 写的，
  在 DSH 0.3.0-rc.4 上存在 API 漂移，已卸载。
- 本仓库因此改为**直接用原版**：`upstream/` 是原版仓库的原样拷贝（Apache-2.0，未改动），
  `harness2_dsh/` + `index.js` 是新增的适配层，把 substrate、模型通道和入口都接到 DSH 上。

## 目录

```
dsh-harness2-upstream/
├── upstream/           # google-research/harness2 原版（未修改，Apache-2.0）
├── harness2_dsh/       # DSH 适配层（本仓库新增）
│   ├── win_compat.py   #   Windows 垫片：fcntl.flock → msvcrt.locking；read_tree/write_tree 路径统一为 /
│   ├── surface.py      #   DSH 可编辑面：AGENTS.md + .agents/skills + scripts，及对应提示词块
│   ├── channel.py      #   DshProposer：用 `dsh --profile harness2 --json` 跑 proposer/selector 会话
│   ├── adapter.py      #   DshTaskAdapter：通用单任务 adapter + 轨迹渲染 + 交付物收集
│   └── cli.py          #   doctor / run --job / status 三个子命令
├── index.js            # DSH 插件外壳：注册工具 harness2_refine / harness2_status 和 /harness2 命令
├── cordis.patch.yml    # 插件行与默认配置
├── package.json
├── LICENSE             # Apache-2.0（与原版一致）
└── NOTICE              # 来源与改动声明
```

## 它是怎么工作的

1. 工具 `harness2_refine` 收到任务后，把参数写成 job JSON，调用 `python -m harness2_dsh.cli run`。
2. `DshTaskAdapter` 把 `workspace` 复制到隔离的运行目录（原目录不动），物化当前 harness
   （`AGENTS.md`、`.agents/skills/…`、`scripts/…`）并写 `TASK.md`，然后起一次
   `dsh --profile harness2 --json` 会话作为 rollout。
3. 原版 `schedule.run_task` 照常调度：k 次 base rollout → 每个 mode（`parallel` / `sequential`）里
   proposer 读轨迹、改 `context/harness/` → 用新 harness 再 rollout → 选优（k≥2 时有 selector 会话）→
   写入按 domain 沉淀的 harness 库。
4. 所有模型会话都是 DSH headless 会话（`dsh --profile harness2 --json`），用的是 **DSH 当前模型**
   （dsh-base 默认 provider `deepseek-official` / 模型 `deepseek-flash`），不经过 OpenCode / Claude CLI，也不需要 GCP 凭据。

## 安装

前置：DeepSeek Harness 0.3.0-rc.1 及以上（`engines.dsh` 为 `>=0.3.0-rc.1 <0.5.0-0`，含 0.4.0-alpha.1 等 0.4 预发布版）、Python 3.12（用于 `.venv`）、DSH 桌面端已存好 DeepSeek API Key。

```powershell
# 1. 把本仓库克隆到 DSH 的插件目录（或任意位置）
git clone <this-repo-url> "$HOME\.dsh\plugins\dsh-harness2-upstream"
cd "$HOME\.dsh\plugins\dsh-harness2-upstream"

# 2. 建 Python 3.12 虚拟环境（原版零第三方依赖，pytest 仅测试用）
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe pytest

# 3. 建一个 headless profile 给 harness2 子会话用（从官方 headless 模板复制）
dsh --profile harness2 --from-default-profile headless --dump-config

# 4. 编辑 %USERPROFILE%\.dsh\profiles\harness2\cordis.patch.yml，打开凭据存储
#    （headless 默认禁用，不打开会报 MISSING_CREDENTIAL）：
#      - id: credentials
#        disabled: false
#      - id: authorization
#        disabled: false

# 5. 把插件 link 进 desktop profile
dsh plugin --profile desktop add "link:$HOME/.dsh/plugins/dsh-harness2-upstream"
```

重启 DeepSeek Harness 后新工具才会出现在会话里（desktop profile 由桌面端独占）。
卸载：`dsh plugin --profile desktop remove dsh-harness2-upstream`。

## 用法

在 DSH 会话里让模型调用工具，或在终端直接跑 CLI：

```powershell
$py = ".venv\Scripts\python.exe"
$env:PYTHONPATH = (Get-Location).Path
& $py -m harness2_dsh.cli doctor            # 环境自检
& $py -m harness2_dsh.cli status            # 查看历史运行
& $py -m harness2_dsh.cli run --job job.json
```

`job.json` 字段：`task`（必填）、`workspace`、`task_id`、`domain`、`mode`（`parallel|sequential|both`）、
`k`（每条链路的 rollout 数，1–4）、`timeout`（单次 rollout 秒数）、`dsh_profile`（默认 `harness2`）、
`runs_root`（默认 `~/.dsh/harness2/runs`）、`work_desc`、`base_agents`。

工具参数（`harness2_refine`）：`task`（必填）、`workspace`（默认当前会话工作目录）、`domain`、`task_id`、
`mode`、`k`、`timeout`。`harness2_status` 接受可选 `runs_root`。

运行结果在 `runs_root/` 下：

```
runs/
├── base/AGENTS.md                       base harness
├── executions/task-dsh-agg1/<task>/<label>/  每次 rollout 的工作区副本、stream.jsonl、answer.md、deliverables.json、done.json
├── runs/task-dsh-agg1/<task>/summary.json    汇总（modes / selections / errors）
│                        └── harnesses/<label>/  各步产出的 harness 树
└── library/<mode>/                      按 domain 沉淀的 harness 库
```

## 配置（`cordis.patch.yml` 的 `config`）

| 键 | 默认 | 说明 |
|---|---|---|
| `python` | 插件内 `.venv\Scripts\python.exe` | 跑 `harness2_dsh.cli` 的解释器（需 Python 3.12） |
| `dshCli` | 空（自动探测：DSH 可执行文件同级的 `resources\runtime\cli\bin\dsh.cmd`、`DSH_CLI` 环境变量、`PATH`） | DSH CLI 路径 |
| `dshProfile` | `harness2` | harness2 会话用的 DSH profile |
| `runsRoot` | `~/.dsh/harness2/runs` | 运行与 harness 库根目录 |
| `defaultMode` | `parallel` | 默认调度模式 |
| `defaultK` | `1` | 默认 rollout 数 |
| `defaultTimeout` | `1800` | 默认单次 rollout 超时（秒） |

## 已知边界

- **没有改原版代码**。Windows 兼容全部在 `harness2_dsh/win_compat.py` 的猴子补丁里：
  `fcntl.flock` 垫片 + `read_tree` / `write_tree` 的路径分隔符统一（原版用 `str(relative_to)`，
  在 Windows 上是 `\`，会与 `SurfaceSpec` 里的 `/` 模式失配）。用原版自带测试在 Windows 上跑：
  44 passed / 44 failed / 1 skipped，失败项全部属于 `jobbench` / `lab` / `runner_seed` 三个 benchmark
  测试（不在本次移植范围，核心方法相关测试全部通过）。
- DSH 工作区级可编辑面只有 `AGENTS.md` 与 `.agents/skills`；原版的 `sub_agents/`、hooks 在此 surface 上被拒绝/不存在。
- 没有自动 judge：`DshTaskAdapter.score()` 返回 `None`，选优靠原版 selection prompt（由模型盲评）。
- 每次模型会话都是完整 DSH 会话，会把基础系统提示一起带进去，因此 token 消耗按"会话数 × 基础上下文"估算。
- 兼容性：在 Windows 11 + DSH 0.3.0-rc.4 与 DSH 0.4.0-alpha.1 上实测（0.4.0-alpha.1 验证了 `dsh plugin add` 安装、bundle patch 生效和 `harness2_status` 工具调用）；POSIX 上 `win_compat` 自动跳过（no-op），但未实测。

## 致谢与许可

- 原版 Harness²：[`google-research/harness2`](https://github.com/google-research/harness2)，Copyright Google LLC，**Apache License 2.0**（`upstream/` 为 commit `68688175` 的原样拷贝，含原版 `LICENSE`）。原版不是 MIT 协议，所以本仓库同样沿用 Apache-2.0。
- 本仓库新增的适配层（`harness2_dsh/`、`index.js` 等）同样以 Apache-2.0 发布，详见 `LICENSE` 与 `NOTICE`。
- 欢迎提 Issue 和 PR，见 `CONTRIBUTING.md`。