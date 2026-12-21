# 参与贡献

欢迎提 Issue 和 Pull Request。

- **Issue**：bug 报告、兼容性问题（DSH 版本 / 系统 / Python 版本）、想法建议都可以直接开。
- **Pull Request**：从本仓库 fork，在你自己分支改完后向 `main` 提 PR，说明动机、改了哪里、怎么验证的即可。

## 改动放哪里

- `upstream/` 是 [`google-research/harness2`](https://github.com/google-research/harness2) 的原样拷贝，**请不要直接改它**——保持原版不动是本项目的前提。
- 适配层的改动放在 `harness2_dsh/`（Python 侧：surface / channel / adapter / cli / win_compat）或 `index.js`、`cordis.patch.yml`（DSH 插件外壳）。
- 如果确实需要绕开原版某个行为，优先在适配层里用补丁 / 子类 / 包装解决，并在 PR 里写清楚原因。

## 提 PR 前

- 至少说明你实际跑过什么（例如 `python -m harness2_dsh.cli doctor`，或一次 `run --job job.json`）。
- 不要提交密钥、token、个人路径或 `.venv/`。
- 提交的代码视为以 Apache-2.0 协议贡献（与本仓库一致）。

## 许可

本仓库包含 Google LLC 以 Apache License 2.0 发布的 Harness² 原版代码（见 `LICENSE`、`NOTICE` 与 `upstream/LICENSE`），新增适配层同样以 Apache-2.0 发布。