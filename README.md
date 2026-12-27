# CS Project Management

**Your local Git projects, in one place.**

[![Version](https://img.shields.io/badge/version-1.0.0-blue)](pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](pyproject.toml)

<img src="docs/demo.png" alt="CS Project Management project overview" width="600">

## Highlights

- **Check repository status at a glance:** See branches, working-tree changes, remotes, and commits awaiting synchronization from the project overview.
- **Compare before pulling:** Fetch a remote and review its commits alongside your local ones before pulling.
- **Know what you're committing:** Review changed files, enter a commit message, and push when you need to.
- **Make commit history easier to review:** Browse commits and code changes by project and date range, then export the results as CSV.
- **Rebuild without losing the previous output:** Existing artifacts are moved to a `历史版本` (History) directory. Build commands and output are visible in the app.
- **Keep project data on your machine:** The project catalog, commit records, and build settings are stored in a local SQLite database.

## Introduction

When you work with several local Git repositories, checking branches, working-tree changes, remote status, commit history, and build output can mean switching between folders and terminals. **CS Project Management** brings those everyday tasks into one desktop app: keep a catalog of repositories, review and manage changes, browse commit statistics, and configure builds for Flet projects.

This is not a code-hosting service or a replacement for Git. Repositories stay in their existing local directories, and Git operations use the Git installation on your machine. The app stores its project catalog, commit statistics, and build settings locally.

## Architecture

### Overview

```text
Flet / cs-ui interface
       ↓
view (UI) ↔ viewmodel (interface state and interactions)
                         ↓
                    service (application workflows)
                         ↓
infra (Git CLI, filesystem, SQLite / SQLModel, desktop integration)
```

### Technology stack

| Area | Technology | Purpose |
| --- | --- | --- |
| UI | Python, cs-ui (built on Flet) | Desktop interface and interactions |
| Application logic | Python 3.12+ | View models and application services |
| Data storage | SQLite, SQLModel | Local projects, commit records, and settings |
| Repository integration | Git CLI | Inspect status, commit, push, fetch, and pull |
| Project packaging | Flet CLI | Build artifacts for cataloged Flet projects |
| Linting | Ruff | Check Python code using the project configuration |

## Core Features

### Project overview

- Add, edit, or remove local Git repositories from the catalog. Removing a project does not delete its repository directory.
- Search by project name or path, and filter or sort the list.
- Review the current branch, remote configuration, changed-file count, working-tree status, `.gitignore` status, and local/remote commit divergence.
- Refresh one repository or all repositories. Open a project directory in your file manager or VS Code.

### Version management

- **Pull:** Manage remote configuration, fetch and compare local and remote commits, then pull from a selected remote branch.
- **Commit:** Preview pending changes, enter a commit message, and commit. Pushing is optional.
- **Reports:** Review commit totals, code-change trends, and commit details by project and date range. Sort the details and export them as CSV.

### Build and settings

- Configure the output directory, target platform, app metadata, and build options for cataloged Flet projects.
- Check project and template readiness before building, review the commands that will run, and follow or stop build output.
- Before rebuilding, move existing artifacts to a sibling `历史版本` (History) directory. Choose whether to clean the source project's `build/` directory.

## Quick Start

### Requirements

- Python **3.12 or later**.
- Git installed and the `git` command available in your terminal.
- To use the build feature, an available Flet CLI is also required. Depending on the target platform, you may need the Flutter SDK and other platform-specific toolchains.

### Install and run

After obtaining or unpacking the source, run the commands below from the project root.

**Windows (PowerShell):**

```powershell
python -m venv .venv 
.\.venv\Scripts\activate
python -m pip install -e .
.\.venv\Scripts\cs-pm.exe
```

**macOS / Linux:**

```bash
python -m venv .venv
./.venv/bin/python -m pip install -e .
./.venv/bin/cs-pm
```

The `cs-pm` command launches the desktop app. To get started, add an existing local Git repository from **项目一览** (Project Overview).

You can also run the entry point directly from the source directory:

```powershell
.\.venv\Scripts\python.exe main.py
```

```bash
./.venv/bin/python main.py
```

## Installation

The repository currently provides source installation only; it does not include a container deployment setup or prebuilt installers.

### Editable install

For development or running directly from a source checkout, run this from the project root:

```bash
python -m pip install -e .
```

### Install from the local source tree

Install the current source into the active Python environment:

```bash
python -m pip install .
```

Both options install the runtime dependencies declared in `pyproject.toml` and register the `cs-pm` command. Run `cs-pm` to start the app. To uninstall it, run `python -m pip uninstall cs-project-management`.

## Usage Guide

### Common workflows

1. **Add a repository:** In **项目一览** (Project Overview), add a local Git repository. The app checks that the directory exists and contains `.git`.
2. **Check status:** Use **刷新状态** (Refresh Status) or **刷新全部** (Refresh All) to review branches, pending changes, and remote divergence.
3. **Pull changes:** Open **版本管理 → 拉取** (Version Management → Pull), select a project, and review the remote comparison. Choose a remote and branch to pull.
4. **Commit changes:** Open **版本管理 → 提交** (Version Management → Commit), review the changed files, and enter a commit message. Enable push if needed.
5. **Review reports:** Open **版本管理 → 统计** (Version Management → Reports), select a project and a 7-day, 30-day, 90-day, or all-time range. Sync Git history before exporting a CSV if needed.
6. **Build a Flet project:** Select a project and review the command preview. Adjust options in **设置** (Settings), then run the build from **打包发布** (Build).

### Settings and local data

Build options can be edited and saved in **设置** (Settings). They include the output root, Flet template, target platform, Python version, app metadata, and options for cleanup, compilation, and included or excluded files. Settings are stored in the local database.

| Item | Location |
| --- | --- |
| Development database | `data/app.db` in the project directory |
| Packaged-app database | `%LOCALAPPDATA%\cs-project-management\app.db`; if `LOCALAPPDATA` is unset, the user's home directory is used |
| Logs | `logs/` under the data directory |
| Default build output | `D:\Softwares` on Windows; `~/Softwares` on other platforms |

These environment variables provide defaults for build settings. Values saved in **设置** (Settings) take precedence.

| Environment variable | Purpose |
| --- | --- |
| `CSPM_BUILD_OUTPUT` | Build output root |
| `CSPM_FLET_EXECUTABLE` | Flet CLI executable |
| `CSPM_BUILD_COMPANY` | Company metadata |
| `CSPM_BUILD_COPYRIGHT` | Copyright metadata |
| `CSPM_BUILD_PYTHON_VERSION` | Python version used for builds |
| `CSPM_LOG_LEVEL` | Log level |

## Contributing

Bug reports, suggestions, and pull requests are welcome.

1. Fork this repository and clone it locally.
2. Create a feature branch, for example, `feat/project-filter`.
3. Install the development and test dependencies, make your changes, and run the checks.
4. Commit and push your branch, then open a pull request against the upstream repository.

The project uses Ruff for Python linting and pytest for tests. Install the development and test tools in your virtual environment, then run:

```bash
python -m pip install -e ".[dev]" pytest
ruff check .
python -m pytest
```

Keep changes focused, add tests for behavior changes, and describe your changes and validation results in the pull request. The project does not mandate a commit-message format.

## License

This project is licensed under the [MIT License](LICENSE).

## FAQ

**The app cannot find Git.**  
Install Git and make sure `git --version` returns a version in the terminal you use to launch the app.

**The build feature cannot find the Flet command.**  
Make sure the Flet CLI is installed and available in the active environment. You can also set its executable in **设置** (Settings) or provide a default with `CSPM_FLET_EXECUTABLE`.
