# EntropicMem in Orca ADE

Orca ADE installs EntropicMem as a plugin that adds the existing
`entropicmem-mcp` server to the agents Orca launches. The plugin declares one
MCP server in [`../orca-plugin.json`](../orca-plugin.json); it ships no panel
and no new memory code.

## Install

One prerequisite: [uv](https://docs.astral.sh/uv/getting-started/installation/),
because the package is not on PyPI and `uvx` builds it from this repository.

```bash
brew install uv                 # macOS
# curl -LsSf https://astral.sh/uv/install.sh | sh   # Linux, or use your package manager
```

Then, in Orca:

1. **Settings → Plugins → Add plugin → From Git URL**.
2. Paste `https://github.com/Ufonik88/EntropicMem` and install.
3. Enable the plugin when Orca asks. A plugin with only an MCP server is
   declarative, so there is no background code and no capability approval.
4. Open **Settings → MCP servers → From plugins**, select EntropicMem, and
   choose the agents and workspaces that should share memory.

The server appears to those agents as `entropicmem`, with the same nine tools
the OpenBot bridge exposes: `entropicmem_remember`, `entropicmem_search`,
`entropicmem_update`, `entropicmem_forget`, `entropicmem_timeline`,
`entropicmem_entity`, `entropicmem_profile`, `entropicmem_review` and
`entropicmem_stats`.

Orca labels plugins installed from a Git URL **Unverified**. That is Orca's
trust label for every repository install, not an error; the plugin and the
server's behaviour are covered by this repository's tests.

## What happens on first launch

The manifest runs:

```bash
uvx --from "git+https://github.com/Ufonik88/EntropicMem@v3.0.5" entropicmem-mcp
```

`uvx` builds the package once, caches it, and reuses the cache afterwards. To
pre-warm it (so the first agent launch is instant), run the same command with
`--version` once in a terminal:

```bash
uvx --from "git+https://github.com/Ufonik88/EntropicMem@v3.0.5" entropicmem-mcp --version
```

The server is standard-library only, makes no network call, and creates a new
v3 store under `~/.entropicmem` on first use. An existing store is served as it
is and is never migrated automatically. All Orca workspaces and agents on the
same machine share that one store.

## Updating

Orca updates a Git-URL plugin from the same repository. A new plugin version
that only changes package code installs without a second approval; a change to
the MCP server definition asks again, because the command Orca runs changed.
The manifest pins each release tag, so an update is reproducible.

## Manual fallback

If you would rather manage the server yourself, install it once:

```bash
uv tool install "git+https://github.com/Ufonik88/EntropicMem@v3.0.5"
```

Then add a custom MCP server in Orca with the command `entropicmem-mcp` and no
arguments. Do not enable both the plugin and the manual entry: agents would
see two servers with the same tools.

## Uninstalling

Disabling or removing the plugin removes the MCP server from Orca. The memory
store at `~/.entropicmem` stays where it is; delete it by hand only if you want
to remove the memories too.

## Validating the manifest

With the Orca CLI available:

```bash
orca plugin validate .
```

The repository also keeps a structural guard in
[`tests/unit/test_orca_plugin.py`](../tests/unit/test_orca_plugin.py), so the
manifest version, the pinned tag and the icon cannot drift from the release.
