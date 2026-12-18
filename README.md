# Shepherd

[![license: AGPL v3](https://img.shields.io/badge/license-AGPL%20v3-blue)](LICENSE)
[![Commercial License Available](https://img.shields.io/badge/license-Commercial-orange)](LICENSE-COMMERCIAL)
[![codecov](https://codecov.io/gh/MoonyFringers/shepherd/branch/main/graph/badge.svg)](https://codecov.io/gh/MoonyFringers/shepherd)

Shepherd is a specialized orchestration platform designed to streamline
the provisioning of reproducible development platforms.

It helps define, start, inspect, and manage structured development
environments with `shepctl`, while providing a flexible foundation that
can be extended to support new workflows, platforms, and operational
patterns.

> 📌 **Note:** Should a bug be found and not expected to be related with
> [known issues][issues], one
> should feel encouraged to file a new issue.

## Extensibility

Shepherd is built as an **extensible platform**, not a fixed tool.

Core capabilities can be expanded through plugins that integrate
directly into the runtime and CLI, allowing teams to tailor Shepherd to
their infrastructure, workflows, and domain-specific needs.

Plugins can:

- Add new CLI scopes and commands
- Provide dynamic command completions
- Contribute reusable environment templates
- Define custom service and environment factories
- Register custom remote storage backends (S3, Azure Blob, and other transports)
- Extend provisioning logic without modifying core code

This design allows Shepherd to evolve alongside the systems it manages,
supporting organization-specific conventions while keeping the core
runtime stable and predictable.

See the [plugin documentation](docs/plugins.md) for details on how
plugins integrate with Shepherd.

## Getting Started

Follow the [installation guide](docs/install.md) to install from source,
use a published binary, or install a bundle that includes plugins.

Then:

1. Pick a sample configuration from [`examples/configurations`](examples/configurations).
2. Pick a sample plugin from [`examples/plugins`](examples/plugins).
3. Review the available commands with `shepctl --help`.

## Key Concepts

Shepherd works with two image concepts:

1. **Docker Images**
2. **Environment Images**

### Docker Images

Regular stateless container images that run application or utility code.

### Environment Images

Environment images capture a reusable snapshot of a reference platform
at a specific point in time.

Once an environment image is pulled and imported into Shepherd, that
local environment evolves independently for each developer.

### Remote Storage

Environment images can be pushed to and pulled from remote storage using a
content-deduplicated chunk store — only data that changed since the last push
is transferred. See [ADR-0006](docs/decisions/0006-remote-storage-deduplication.md)
for the design rationale and the full list of remote operations.

## Requirements

### OS & System Services

- **Linux:** Debian or Ubuntu for automated system dependency setup.
- **macOS:** source installs with Homebrew and Docker Desktop. The GitHub
  release workflow builds Linux binaries only.

## Documentation

- [Installation guide][install]
- [Consuming Environment Images][Consuming Environment Images]
- [Authoring Environment Images][Authoring Environment Images]
- [Remote storage guide][remote]
- [shepctl command reference][shepctl]
- [Development guide][development]

## Develop Shepherd

See our [development][development] documentation.

## License

Shepherd Core Stack is dual-licensed:

- **Open Source (AGPL v3):** Free to use, modify, and distribute under the
  terms of the [GNU Affero General Public License v3](LICENSE). Any
  modifications used in network-accessible services must be made available
  under the same license.
- **Commercial:** A proprietary license is available for organizations that
  require closed-source use, SaaS deployment without AGPL obligations, or
  redistribution without source disclosure. See [LICENSE-COMMERCIAL](LICENSE-COMMERCIAL)
  for details and contact information.

All contributions require signing the [Contributor License Agreement](CLA.md).

[issues]: https://github.com/MoonyFringers/shepherd/issues
[Consuming Environment Images]: docs/env-consume.md
[Authoring Environment Images]: docs/env-auth.md
[remote]: docs/remote.md
[shepctl]: docs/shepctl.md
[development]: docs/development.md
[install]: docs/install.md
