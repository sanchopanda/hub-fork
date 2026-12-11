# Uninstall ownership

The uninstall plan targets the instance selected by its state directory. It stops that instance before removing files. The plan lists preserved paths when the installer cannot establish ownership. Dry-run only prints the plan. Purge retains the existing explicit confirmation.

| Resource | Uninstall | With purge | Evidence |
| --- | --- | --- | --- |
| Service and terminal commands | Remove this instance's entries | Same | The service resolves to this instance. The generated command points to its state. |
| Launcher and runtime pointers | Remove installer entries for this instance | Same | The launcher identifies the instance. Pointer removal leaves its target intact. |
| Packaged Python, Node, Git, Git LFS, GCM, FFmpeg and other tools | Remove only a documented exclusive runtime | Same | The installer records what it created, and update and uninstall serialize ownership changes. Shared and legacy runtimes stay. |
| System packages, separate CLI installations, system settings and shared engine profiles | Preserve | Preserve | A service dependency or an engine setting does not establish ownership. |
| Journal, logs, code layers and other files inside the state root | Preserve | Remove the verified instance root | A Hub state marker identifies a dedicated root. A symlink or another instance nested within it prevents recursive removal. |
| Config outside the state root | Preserve | Remove a verified dedicated directory | An instance anchor, an installer record or the default config pointer explicitly associates it with the state. A file named `hub.json` alone is insufficient. |
| Other hubs, external credentials and repository copies | Preserve | Preserve | Never traverse external links. Worktree cleanup continues to honor its separate ownership and clean-tree checks. |

```mermaid
flowchart LR
    A[Select instance] --> B[Check ownership and sharing]
    B --> C[Show removal and preservation plan]
    C --> D[Stop instance after confirmation]
    D --> E[Remove owned installation entries]
    E --> F{Purge selected?}
    F -->|Yes| G[Remove verified data roots]
    F -->|No| H[Preserve data]
```

For example, a legacy install and a second hub can both point into the same runtime store. Removing the first hub leaves the store intact, including versions staged for rollback. A config directory selected through an environment variable is kept if the only evidence is a `hub.json`. A Codex sign-in linked to a separate profile is left alone.

For migration, an existing installation gains evidence only for paths the installer creates and verifies during a subsequent install or update. A legacy path remains unclaimed unless existing metadata already shows its owner. The proposed writer belongs in installer setup under the install lock. An exclusive runtime requires both a writer and a reader that agree on the ownership record and its lifecycle through updates and rollback.

The version 1 receipt is `<state>/layers/install-ownership.json`. It contains `version: 1`, canonical `state` and `config` paths, a `state_id` object with `dev` and `ino`, and an `owned` list. Each entry contains a canonical `path`, a `kind` of `file` or `tree`, and its own `dev` and `ino`. The writer uses `lstat` after creating a path. A reused path gets no claim. An atomic replacement can renew a claim if it matched the old path before replacement. A file claim requires a regular, singly linked file. A tree claim requires a private directory without a symlink or junction at its root.

The receipt covers dedicated Claude Code, Chrome and browser MCP artifacts within state and a newly created config tree. For Codex, the only eligible paths are the regular files named by `codexinstall.own_place`, `helper_of` and `bwrap_of`. The config claim applies only with purge. The receipt leaves the shared environment store, its downloads and installer log, and system-wide settings such as linger outside its scope.

The speech installer can claim a single version tree under `runtime/voice`, individual files under `runtime/voice-models`, and `runtime/voice.json`. A tunnel installation can claim only its binary, `cloudflared/<version>/cloudflared[.exe]`, inside the instance's state. Shared parent directories and separately installed binaries are outside these claims.

For a fork installed over an existing state directory, a service or command may identify the instance while using an unrelated external settings directory. A service environment variable shows which settings are in use. Ownership of the settings directory needs its own evidence.

New open installations on macOS and Linux can claim `<state>/runtime-store` as a dedicated tree. Install, update, rollback, pruning and uninstall take the same nonblocking portable lock at `<oneline_data>/runtime-store.lock`. Uninstall preserves the tree if the receipt fails validation, another hub's app or update refers to it, or a process is still running from it after the target service stops. A staged or active update blocks removal. Every POSIX purge of a state directory takes the lock, even when the plan found no private store. A store created after planning makes the old plan stop before service or data changes. Windows continues to use shared environments.
