# Repository collaboration rules

These rules apply to every agent working in this repository.
The user approved this revision on 2026-12-02.

## Communication

- Lead with the result, then cite file lines, command output, commits, or CI runs.
- Use direct language and concrete evidence.
- State an unknown once and identify the check and its owner.
- Change a conclusion only when new evidence supports the change.
- State the data coverage directly in product text.
- Write user documentation in English `README.md` and Chinese files under `docs/`.
- Keep build, test, CI, signing, and acceptance notes in `docs/development.md`.

## Commits and pull requests

- Commit each completed change separately.
- Inspect `git status` before staging.
- Stage only the files owned by the current change.
- Preserve other agents' changes.
- Use Conventional Commits with an English imperative subject.
- Keep the subject at most 72 characters.
- Omit AI attribution from commits and PR descriptions.
- Push each completed commit to GitHub.
- Publish code and workflow changes on a branch and open a PR to `main`.
- Merge only after every PR CI workflow concludes `success`.
- Documentation and Trellis-only changes may go directly to `main`.
- Add `pull_request` triggers to build and test workflows when absent.
- Track every push through GitHub Actions and fix failing jobs.
- Read results with `gh run list`, `gh run view`, and GitHub API calls.
- Report the exact commit, run ID, and conclusion.
- Run builds, tests, lint, analysis, installs, and packaging only on GitHub-hosted runners.

## Temporary paths and branch closure

- Create temporary worktrees, repository copies, and temporary files only under
  `E:/MyNewProjects/Temp/<repository>-<purpose>-<YYYYMMDD>`.
- Keep temporary files out of repository roots, workspace roots, and user directories.
- After validation and merge, move temporary material to
  `E:/MyNewProjects/Temp/ARecyclerBin/`.
- Run `git switch --detach` inside a worktree before moving it.
- Use `git worktree move` to preserve the worktree registration.
- Never delete files yourself. The user empties the recycling directory.
- Keep only the `main` branch after closure.
- After merge, move the worktree, then delete its local and remote branches.
- Finish and merge an unmerged branch when its work is still needed.
- For obsolete unmerged work, push an `archive/<branch-name>` tag before deleting its branches.
- At closure, inspect all local and remote branches, worktrees, and open PRs.
- Verify that `git branch -a` shows only `main` and its origin refs.
- Verify that `gh pr list` is empty.
- Verify that every workflow on the latest `main` commit concludes `success`.
- Keep runtime state, caches, logs, downloads, and secrets out of commits.

## Herdr coordination

- Use `gpt-6-astra` with `ultra` or `xhigh` reasoning for the main agent.
- Use `newapi/gpt-6.1-sol` with thinking `max` for same-workspace Pi agents.
- Send `/model newapi/gpt-6.1-sol`, then `/thinking max`, before assignment.
- After a broken stream, HTTP 429, disconnect, or more than 100 turns,
  send `/new` and redispatch the complete task.
- After three failed fresh-session retries for HTTP 429, Too Many Requests,
  or a concurrency limit, switch the affected Pi to `newapi/deepseek-v4.1-flash`.
- Redispatch the complete task after that switch.
- Switch back to `newapi/gpt-6.1-sol` before starting its next task.
- Include the repository, objective, acceptance criteria, and these rules in each assignment.
- Use PowerShell for Herdr slash commands, or set `MSYS_NO_PATHCONV=1` in Git Bash.
- This applies to `/new`, `/model`, and `/thinking`.
- Without that setting, Git Bash rewrites `/new` to `D:/ProgramFiles/Git/new`.
- Coordinate ownership and handoffs through Herdr.

<!-- TRELLIS:START -->
# Trellis Instructions

These instructions are for AI assistants working in this project.

This project is managed by Trellis. The working knowledge you need lives under `.trellis/`:

- `.trellis/workflow.md` — development phases, when to create tasks, skill routing
- `.trellis/spec/` — package- and layer-scoped coding guidelines (read before writing code in a given layer)
- `.trellis/workspace/` — per-developer journals and session traces
- `.trellis/tasks/` — active and archived tasks (PRDs, research, jsonl context)

If a Trellis command is available on your platform (e.g. `/trellis:finish-work`, `/trellis:continue`), prefer it over manual steps. Not every platform exposes every command.

If you're using Codex or another agent-capable tool, additional project-scoped helpers may live in:
- `.agents/skills/` — reusable Trellis skills
- `.codex/agents/` — optional custom subagents

Managed by Trellis. Edits outside this block are preserved; edits inside may be overwritten by a future `trellis update`.

<!-- TRELLIS:END -->

# QFLI product workspace rules

These rules apply to every agent and every repository under this directory.
The user requires all builds and tests to run on GitHub-hosted runners.

- Do not run local builds, tests, benchmarks, emulators, or native compilation.
- Do not run dependency installation, SDK installation, or dependency restore.
- Do not download build artifacts, installers, SDKs, or build caches to this workspace.
- Do not run Flutter, Dart, Gradle, CMake, Ninja, Xcode, Hvigor, or package-manager commands that generate output.
- Read and edit source locally. Inspect Git metadata and text without creating build or test outputs.
- Run validation through the repository's GitHub Actions workflows. Read results through GitHub API or log output.
- Keep artifacts on GitHub. Record immutable source revisions, run IDs, job conclusions, checksums, and signing limitations in Trellis.
- Keep durable Trellis tasks, specs, research, journals, and project instructions in version control. Keep local runtime/session state and secrets ignored.
- Use GitHub as the sole remote for migrated clones. Check both fetch and push URLs.
- Preserve another agent's work. Coordinate repository ownership and handoff through Herdr.
- Do not delete shared WSL distributions or old source workspaces without the owning coordinators' preservation decision.
- Folder names follow GitHub repository names. Shared core is `qflistudio-core`; its Dart package name remains `qfli_studio_core`.

Each repository must also commit these restrictions in its own AGENTS.md or project policy so fresh clones on another PC retain the rules. This parent file is a convenience copy, not a substitute for versioned repository policy.

Initial coordinated writer: SQL coordinator, Herdr w62:p1, 2026-11-26.

## Execution precedence

The cloud-only rules override local validation examples in Trellis templates,
agent definitions, skills, historical research, and source documentation.
Do not run local analysis, lint, or text-check commands, including
`scripts/ste-lint-zh.py`. Perform those checks only on GitHub-hosted runners.
Local work is limited to source/document edits, read-only file and Git metadata
inspection, and Herdr coordination within the assigned ownership.

## 仅云端构建

本节优先于工作流模板的本地检查指令。
本仓库为 `azurekiln2333/qflistudio-cpp`。

- 只在 GitHub 托管 runner 运行构建、测试和 lint。
- 禁止本地基准测试、模拟器和原生编译。
- 禁止本地依赖安装、依赖还原和 SDK 安装。
- 禁止本地运行会产生产物的工具命令。
- 工具包括 `flutter`、`dart`、`gradle`、`cmake`、`ninja`、`xcodebuild`、`hvigor`、`ohpm`、`npm`、`pip` 和 `pytest`。
- 禁止下载构建产物、安装包、SDK 和构建缓存。
- 本地只允许源码编辑和只读检查。
- 禁止本地分析、lint 和文本检查。
- 中文文本检查只在云端运行。

- 应用工作流为 `.github/workflows/app-installers.yml`。
- 原生工作流为 `.github/workflows/native-artifacts.yml`。
- 产物只留在 GitHub。
- 将提交、run ID、job 结果、摘要和签名状态写入 Trellis。
- 迁移克隆只绑定 GitHub 远端。
- 检查远端的 fetch 和 push URL。
- core 目标目录为 `../qflistudio-core`。
- Dart 包名仍为 `qfli_studio_core`。
- 证书文件只留本地。
- 证书扩展名包括 `.p12`、`.cer` 和 `.p7b`。
- 禁止提交 `D:/Keystore` 和 `~/.ohos/config/material`。
- `ohos/build-profile.json5` 照常跟踪。
- 该文件的 DevEco 密码字段是加密密文。
- 将任务、研究、规范、工作日志和工作流定义纳入版本控制。
- 忽略身份、会话、缓存和密钥文件。
- agent 协作只走 Herdr。
- 未经所有者批准，不得删除旧目录或共享 WSL。

## 受控中文

- 一句只写一个动作。
- 使用主动语态。
- 同一概念全篇使用同一个词。
- 不用分号连接动作。
- 指令句不超过 25 字。
- 说明句不超过 40 字。
- 禁用虚动词结构，如 `进行 / 加以 + 名词`。
- 禁用套话，如 `需要注意的是`、`在一定程度上`。
- 禁用营销形容词，如 `无缝`、`强大`、`赋能`、`闭环`。
- 禁用含糊词，如 `若干`、`一些`、`相关`。
- 不得改动情态，如 `可能`、`也许`。
- 置信度属于内容。
- 只在云端运行中文文本检查。

## 协作规则（用户 2026-12-02 批准）

- 回答先给结论，再给证据（file:line、命令输出、SHA、run ID）。不写防御性、含糊的话。真不知道的事只说一句，并写明用什么检查解决。
- 界面文案直接陈述事实和数据范围，例如"统计从 {date} 开始"。不写"可能未包含……"这类提醒。
- 每完成一处改动就提交。提交信息用 Conventional Commits，英文祈使句。不加 AI 署名。
- 临时 worktree、仓库副本和临时文件只建在 `E:\MyNewProjects\Temp\<仓库>-<用途>-<YYYYMMDD>`。
- 校验通过并合入 main 后，把它们移到 `E:\MyNewProjects\Temp\ARecyclerBin\`。worktree 用 `git worktree move` 移动。不要自行删除任何文件，回收目录由用户清空。
- 不在仓库和工作区目录放临时文件。不提交缓存、日志、下载产物和密钥。
- 本机不跑构建、测试、分析和依赖安装。全部在 GitHub Actions 跑。gh 已登录，直接读 run 状态和日志。
- 每次推送后修到 CI 全绿再汇报。
- 仓库不放签名密钥。正式签名由私有仓 `qflistudio-release` 统一完成。仓库 CI 只产出未签名或 debug 签名的包。
- 改代码或工作流：先推到分支并开 PR。PR 上的 CI 全部 success 后才能合入 main。只改文档和 Trellis 记录可以直接推 main。
- 构建和测试工作流必须有 `pull_request` 触发，保证 PR 上能跑 CI。
- 只保留 `main` 一个分支。分支合入 main 后，删除本地分支和远端分支，把对应的 worktree 移到 `E:\MyNewProjects\Temp\ARecyclerBin\`。
- CI 状态用 gh 读：`gh run list --branch main`。main 最新提交的全部工作流都要是 success。
- 在 Git Bash 里用 herdr 发 `/new`、`/model`、`/thinking` 这类斜杠命令时，先设 `MSYS_NO_PATHCONV=1`，或改用 PowerShell。否则 Git Bash 会把 `/new` 改写成 `D:/ProgramFiles/Git/new`。
- README 只写给用户：英文 README.md，简繁中文放 docs/。构建、测试、CI、签名和验收记录写进 docs/development.md。
