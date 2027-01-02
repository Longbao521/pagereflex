# PageReflex · 识途

**English** · [简体中文](README.zh-CN.md) · [Interactive results](https://longbao521.github.io/pagereflex/) · [MCP setup](#connect-your-agent) · [Benchmark](#repeat-lookups)

**Teach your browser agent a route once. Let it read the live page on every visit.** PageReflex remembers verified steps locally while your agent uses the CLI or MCP.

## Quick start

Try Ruby’s real documentation site without a global install or a model key.

```sh
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo ruby
```

Start at the Ruby home page and find [To Ruby From Python](https://www.ruby-lang.org/en/documentation/ruby-from-other-languages/to-ruby-from-python/). On the return visit, **one MCP call** follows both links, checks the destination and reads the page again.

| Live site | First visit | Return visit | Memory off |
|---|---:|---:|---:|
| Ruby · Docs → To Ruby From Python | 3 calls | **1 call** | 3 calls |
| Go · Writing Web Applications | 2 calls | **1 call** | 2 calls |

Each run starts a fresh MCP server and browser with the same starting URL and exact heading. On a miss, the demo clicks predefined link labels. It verifies the final URL and heading in all three runs. Memory is temporary. These counts measure MCP tool calls. [Inspect the recorded steps](docs/results/mcp-revisit.json).

Node.js 22.13+ (24 recommended) and npm · Apple Silicon Mac or Linux x64 (glibc 2.34+) · [Download](https://github.com/Longbao521/pagereflex/releases/tag/v0.1.0) · Apache-2.0

<details>
<summary>Try Go, run locally, or install the CLI</summary>

```sh
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo go
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo
```

The plain `demo` starts three local sites. Look for `Live visit #2` and `layer: shared` to see fresh content and cross-site reuse. Use this mode if a public site changes or cannot be reached. All demos use local Chrome or Chromium and download Chromium on first use if needed.

```sh
npm install -g https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz
pagereflex doctor
pagereflex demo ruby
```

From a source checkout, `npm ci --ignore-scripts` and `npm run demo` run the local demo without Rust. Build the native core before using MCP or either live preset from source.

</details>

**Browser Use and agent-browser.** In an earlier six-site study, our baselines requested a plan for every lookup. Adding PageReflex to agent-browser reduced planning calls from 18 to 3 over 18 repeat lookups. Both runs got 18/18 correct. [See the protocol and 96 trials](docs/results/revisit/README.md) · [When reuse fails](https://longbao521.github.io/pagereflex/#mdn)

[![Six-site comparison, local CLI demo and separate Ruby cross-site navigation trial](docs/assets/pagereflex.gif)](https://longbao521.github.io/pagereflex/)

## Repeat lookups

After finding the release date for Python 3.12.4, does the model need to choose a link and field again for 3.12.5? We ran four lookups each on the Nobel Prize, Python, PEP, SQLite, Django and MDN sites. All four configurations answered **24/24** correctly. The table covers the three return visits per site, each with a different input.

| 18 repeat lookups | Correct | Codex calls | Tokens / lookup | Mean time |
|---|---:|---:|---:|---:|
| Browser Use CLI | 18/18 | 18 | 5,738 | 7.66 s |
| agent-browser | 18/18 | 18 | 5,738 | 9.07 s |
| **agent-browser + PageReflex** | **18/18** | **3** | **943** | **3.36 s** |
| PageReflex direct to Chromium (later batch) | 18/18 | 3 | 943 | 3.60 s |

With the same agent-browser driver, reuse reduced total tokens by **83.6% on repeat visits** and **62.8% including first visits**. All three replans happened on MDN, where both the status code and the link text changed.

This Python Walk study shared index and field-reading scripts across configurations. The two baselines requested planning every time, without tool-specific replay scripts. PageReflex tried a verified action first and requested planning on a miss. The direct run was a separate batch. Tokens include cached input. These figures describe the tested policies and tasks. They do not establish general product rankings, billing savings or a speedup for the current CLI.

[Protocol and first visits](docs/results/revisit/README.md) · [Trial CSV](docs/results/revisit/trials.csv) · [Offline scoring](docs/results/revisit/score.py)

## Try a new site

**Which public docs site should we test next?** [Suggest an entry URL and an exact heading](https://github.com/Longbao521/pagereflex/issues/new?template=public-site.yml). Keep private URLs, credentials and keys out of public issues. If PageReflex helps you, a star makes it easy to find again.

In a [separate transfer study](docs/results/transfer-2026-12-28.md), two local sites taught navigation methods. On 11 unseen public sites, PageReflex reached 9 of 12 specified headings. A single-link rule reached 8. The extra success was a first visit to Ruby’s website via Docs → To Ruby From Python.

## How it compares

| If your priority is… | A useful starting point |
|---|---|
| Generating a test you can edit and check into source control | [Playwright Codegen](https://playwright.dev/docs/codegen) turns browser actions into test code and helps choose locators. |
| Giving an existing agent fine-grained browser commands | [agent-browser](https://agent-browser.dev/quick-start) provides snapshots, element references, clicks, form input, and screenshots. |
| Delegating a complete browsing task to a model | [Browser Use Agent](https://docs.browser-use.com/open-source/agent) plans and executes steps. [Browser Use Cloud](https://docs.browser-use.com/cloud/agent/workspaces) also supports rerunnable scripts in a workspace. |
| Reusing what your agent learned during normal visits | **PageReflex** learns local routes from successful actions and checks them against the live page. Your agent stays in charge of planning. |

The default driver controls Chromium directly. If you already use one of the optional CLIs, `--driver agent-browser` or `--driver browser-use` lets it open the page in PageReflex’s isolated browser. PageReflex handles subsequent checks and memory.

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

## Use it with your agent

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

Register this stdio server in a client that supports `mcpServers`. This example grants only `https://go.dev`. Repeat `--allow-origin` for each additional site you authorize.

```json
{
  "mcpServers": {
    "pagereflex": {
      "command": "npx",
      "args": [
        "--yes",
        "https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz",
        "mcp",
        "--allow-origin",
        "https://go.dev"
      ]
    }
  }
}
```

Try opening `https://go.dev/doc/` with the goal `Writing Web Applications`. On the first miss, let the agent click that link. Repeat the same request in a fresh session to check for `reused`. Demo memory is separate.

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
