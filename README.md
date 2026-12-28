# PageReflex · 识途

**English** · [简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [How it compares](#how-it-compares) · [Evidence](#evidence)

**Give your agent a memory for how websites work.** PageReflex is an open-source browser runtime. It learns as your agent browses through its CLI or MCP tools. On a later visit, it can use a route that worked before and read the answer from the live page.

Imagine asking your coding agent every Monday, *“What changed in the latest release?”* The first time, it follows **Documentation → Releases → Stable**. Next Monday, PageReflex can check those same links and fetch the new release notes.

Your agent decides what to look for. PageReflex runs the browser, checks what happened after each action, and keeps reusable steps locally. Learning happens without retraining a model. You don’t need to start a recording or name a workflow.

## How it compares

| If your priority is… | A useful starting point |
|---|---|
| Generating a test you can edit and check into source control | [Playwright Codegen](https://playwright.dev/docs/codegen) turns browser actions into test code and helps choose locators. |
| Giving an existing agent fine-grained browser commands | [agent-browser](https://agent-browser.dev/quick-start) provides snapshots, element references, clicks, form input, and screenshots. |
| Delegating a complete browsing task to a model | [Browser Use Agent](https://docs.browser-use.com/open-source/agent) plans and executes steps. [Browser Use Cloud](https://docs.browser-use.com/cloud/agent/workspaces) also supports rerunnable scripts in a workspace. |
| Reusing what your agent learned during normal visits | **PageReflex** learns local routes from successful actions and checks them against the live page. Your agent stays in charge of planning. |

The default driver controls Chromium directly. If you already use one of the optional CLIs, `--driver agent-browser` or `--driver browser-use` lets it open the page in PageReflex’s isolated browser. PageReflex handles subsequent checks and memory.

## Quick start

**Development preview** · Node.js 22.13+ (24 recommended) · macOS and Linux builds · Apache-2.0

The package includes Playwright and the compiled Rust runtime. It uses an installed Chrome or Chromium when available and downloads Chromium on first use if needed. No separate browser agent, Python environment, or model key is required.

This preview is not published on the npm registry. Use a `.tgz` from the [package build](.github/workflows/standalone.yml) or build one below. Match the filename to `node -p 'process.platform + "-" + process.arch'`. This example uses Apple Silicon.

```sh
npm install -g ./pagereflex-0.1.0-dev.3-darwin-arm64.tgz
pagereflex doctor
```

<details>
<summary>Build a local package from this checkout</summary>

With stable Rust, Node.js, and npm installed, run these commands in the repository root.

```sh
cargo build --release --locked
npm ci --ignore-scripts
archive=$(npm pack --silent)
npm install -g "./$archive"
pagereflex doctor
```

</details>

### Try it on a documentation site

The package includes a [tiny documentation site](examples/guide.js). Start it in one terminal.

```sh
node "$(npm root -g)/pagereflex/examples/guide.js"
```

**First visit.** In another terminal, follow two links. `browse` returns a snapshot and accepts one JSON action per line. The session ends when input closes.

```sh
pagereflex browse http://127.0.0.1:4173/ <<'EOF'
{"action":"click","name":"Guide"}
{"action":"click","name":"Installation"}
EOF
```

**Next visit.** Leave the example server running. Start at the same URL in a fresh process and ask for the destination by heading.

```sh
pagereflex read http://127.0.0.1:4173/ --goal Installation
```

Look for **`Live visit #1`** followed by **`Live visit #2`**. The counter changes on every request to the installation page. The second result should also show `"status":"reused"`.

**What if the input changes?** A [second example](tests/standalone/journey.test.js) searches for `Alpha10` and `Beta20` on a local document index. Once both searches establish the same pattern, another agent session can request `Gamma30` with `goal` and `input` set to `Gamma30`. PageReflex looks up the new document and checks its heading.

**What about a new site?** After two origins independently demonstrate a method with different target headings, PageReflex can try the same method on a new origin. For example, it can expand a section and follow the matching link. It checks the local controls and heading before saving an exact path for the new site. See [transfer settings](docs/standalone.md#reusing-a-method-on-a-new-site) and [cold-start trials](docs/results/transfer-2026-12-28.md).

### Connect your agent

Use the CLI directly or add this local MCP server to your client. Replace the example origin with a site you authorize. Repeat `--allow-origin` for additional sites.

```json
{
  "mcpServers": {
    "pagereflex": {
      "command": "pagereflex",
      "args": ["mcp", "--allow-origin", "http://127.0.0.1:4173"]
    }
  }
}
```

- **Explore.** `pagereflex_open` returns a session, page text, and controls. Use `pagereflex_act` with that session to click, fill, select, press Enter, inspect the page, or close it.
- **Return.** Open the same entry point with `goal` set to a known heading. Without a goal, the agent can use suggested steps and choose where to go.
- **Check.** If a step can’t be verified, inspect the current page before continuing. Reaching a heading confirms a destination. The agent still evaluates the content.

[Setup and tool reference](docs/standalone.md) · [Runtime code](runtime/)

## Scope and privacy

- **What it sees.** Learning covers actions sent through PageReflex. It does not monitor your personal browser or activity in unrelated tools.
- **What it reuses.** Exact paths stay scoped to their workspace, origin and starting URL, with up to 12 steps and one input value. When a path is missing, PageReflex can rebind a [method](runtime/transfer.js) of up to three steps from another entry or site. Set `PAGEREFLEX_TRANSFER=site` for local methods or `off` for page paths only. The separate `quote` tool and product-oriented `wiki` experiments have narrower requirements.
- **Where it stops.** Use public guest pages suitable for same-origin GET requests. Sites that need logins, cross-origin resources, or writes may fail. Keep secrets out of URLs and inputs. A remembered action never grants permission to perform a transaction.
- **Where memory lives.** PageReflex uses `~/.pagereflex` by default. The route database stores action types and fingerprints of controls, URLs, and inputs. Give unrelated projects different `PAGEREFLEX_HOME` directories. Set `PAGEREFLEX_MEMORY=off` to disable general route learning and reuse.

Use `pagereflex paths http://127.0.0.1:4173` to inspect redacted routes for the demo. Append `--forget` to delete them.

## Evidence

**Two live documentation sites.** We followed Tutorial from the [Python documentation](https://docs.python.org/3/) and Getting Started from the [SQLite documentation](https://www.sqlite.org/docs.html). In fresh CLI processes, the same general browser code reached both original destinations from their entry URLs and goals. This checks two routes only. It does not measure speed or site-wide coverage.

The [CLI test](tests/standalone/guide.test.js) checks the actual requests for both documentation visits. The [MCP tests](tests/standalone/journey.test.js) check reuse with a new search term and rejection of password fields, POST forms, and links to another origin.

**Separate storefront benchmark.** In a [controlled Codex experiment](docs/results/fast-replay-2026-12-27.md), the agent looked up ten different products, each in a fresh browser session. Both strategies answered all ten correctly. Including the first visit, the baseline used **10 model calls and 71.6 seconds**. With reuse, it used **1 call and 22.4 seconds**.

This measured a separate Python harness on synthetic storefronts. It doesn’t establish a speedup for the general browser tools or an advantage over other projects. The same study found no clear gain in cross-site discovery.

[Full evaluation protocol](benchmarks/README.md) · [360-trial baseline](docs/results/codex-360-2026-12-27.md) · [Layout changes and failures](docs/results/drift-2026-12-27.md) · [Reproduction guide](docs/codex-suite.md)

## Where we're headed

We want an agent to discover and combine skills it learned on separate visits. For example, it could find the stable release on a project website, check compatibility in the documentation, and look up unresolved regressions in the issue tracker. Each finding should come with fresh evidence and a source the user can inspect.

[Design principles](docs/principles.md) · [Site memory](docs/knowledge.md) · [Source discovery](docs/source-discovery.md) · [Code map](docs/file-tree.md) · [Roadmap](docs/mvp.md)

## Contributing

Run `npm test` after building from source. For the Python evaluations, see the [benchmark guide](benchmarks/README.md). A useful issue includes a small, reproducible page, the expected result, and any action that must never occur. Remove credentials, private pages, and browser profiles before sharing.

[Apache License 2.0](LICENSE)
