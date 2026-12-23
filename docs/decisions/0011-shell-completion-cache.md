---
status: "proposed"
date: 2026-12-23
decision-makers:
  - '@giubacc'
---

# Shell Completion Cache

## Context and Problem Statement

Bash completion runs `shepctl` on every TAB. Even with a fast cold start
this costs well over 100 ms of Python startup, which is noticeable at a
prompt. How can completion feel instant without giving up the Python
completion model of ADR-0004, which plugins extend?

## Decision Drivers

- A repeated TAB should cost about as much as a native bash completion.
- Completion logic lives in one place.
- Suggestions must not be stale after a config, plugin or core change.
- Existing plugins keep working without changes.
- Candidates can come from untrusted sources, such as a remote's
  environment names, and must never run as shell code.

## Considered Options

- A. Cache answers in files that bash validates and reads itself.
- B. Rewrite core in a language with a faster startup.
- C. Keep a background daemon that answers completion requests.
- D. Reimplement the completion logic in bash.

## Decision Outcome

Chosen option: "A". B would still need Python for plugins, C adds a process
to manage and state that can go stale, and D duplicates logic and cannot
call plugin providers.

- **Entries**: one file per command position under
  `$XDG_CACHE_HOME/shepctl/completion/<config>/`. An entry holds the
  candidates and the paths they depend on. The partly typed word is not
  part of the key; bash filters by prefix.
- **Validity**: bash compares modification times using builtins only. An
  entry is stale when a listed path is newer or missing, or when a path
  recorded as absent now exists. Entries carry the time from before the
  config was read, so a change during computation makes them stale.
- **Inputs**: the values files, the config and its directory, plugin
  sources, and the installed core. The installer stamps the version file,
  because copied files keep their old modification times.
- **Miss**: bash runs the hidden `__complete_cached` command, which prints
  the answer, stores it, and starts a background process that fills the
  common entries. Commands that store the config start the same fill. Only
  one fill runs at a time, and it is killed after 20 seconds.
- **Never cached for bash**: answers that asked a remote, that used a
  `${VAR}` other than `HOME` from the process environment, or that involved
  a plugin provider that did not set `cacheable=True` on its
  `PluginCompletionSpec`. The same holds after a word that completion would
  not have suggested: file names contain the earlier words, and a freely
  typed one can be a password.
- **Remotes**: environment names and snapshot ids of the default remote are
  kept separately, by Python only. A prompt gets the last known listing at
  once; one older than a minute is refreshed by a background process, which
  is stopped after 30 seconds. Only the first lookup waits, for at most
  3 seconds. Without a usable cache every lookup waits that long at most.
  The remote is asked in a child process, because only killing a process
  reliably ends a DNS lookup or a plugin's thread. Files are named by a hash
  of the remote's settings except its credentials, so another remote never
  shows them, and no credentials are stored.
- **Opt-out**: `SHEPCTL_COMPLETION_CACHE=0`. Any cache problem falls back to
  the live answer.

### Consequences

- Good, because a repeated TAB takes about 1 ms and starts no process.
- Good, because Python remains the only source of completion logic.
- Bad, because the file format is implemented in both Python and bash;
  tests run the real script against entries written by Python.
- Bad, because modification times cannot reveal everything: a values file
  replaced by an older one, or a workspace directory or symlink switched to
  one with only older files, is not noticed until another input changes.
- Bad, because installations sharing a config and home share the cache. After
  switching between checkouts, suggestions can come from the other one until
  an input changes; developers can disable the cache.
- Bad, because remote suggestions can be one TAB behind the remote, also
  after switching credentials.
- Bad, because snapshot ids are never suggested for an environment whose
  snapshot manifests take longer than 30 seconds to read.
- Neutral, because the partial word is not passed to cached providers, so a
  word that is already complete is still offered.
- Neutral, because providers that do not opt in cost a full startup, as
  before.
