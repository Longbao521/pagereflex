# Using PageReflex with an agent

[简体中文](standalone.zh-CN.md) · [Install and run the documentation demo](../README.md#quick-start)

An agent can browse normally through the CLI or MCP. It can keep exploring after a failed lookup. It never has to issue a record, save, or replay command. PageReflex can only observe actions inside its own sessions.

## Install and try PageReflex

Use Node.js 22.13+ and npm on an Apple Silicon Mac or Linux x64 with glibc 2.34+. [Download the package](https://github.com/Longbao521/pagereflex/releases/tag/v0.1.0) or run a live example without a global installation.

```sh
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo ruby
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo go
```

Each command visits one public documentation site in three separate MCP sessions. The demo teaches the path, verifies reuse, then repeats the task with memory disabled. Temporary memory is removed on exit. The plain `demo` uses three local sites instead. If Chromium is missing, the first run can download it. To keep the CLI installed, run the commands below.

```sh
npm install -g https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz
pagereflex doctor
pagereflex demo
```

## A first visit and a return visit

Run the [included example server](../examples/guide.js). Set up the MCP client with this stdio command, specifying an absolute executable path if needed.

```sh
pagereflex mcp --allow-origin http://127.0.0.1:4173
```

| Tool | Example arguments | Response |
|---|---|---|
| `pagereflex_open` | `{"url":"http://127.0.0.1:4173/"}` | An isolated guest session, current page and available controls |
| `pagereflex_act` | `{"session":"…","action":"click","name":"Guide"}` | A fresh page snapshot and new control references |
| `pagereflex_act` | `{"session":"…","action":"click","name":"Installation"}` | A verified landing with fresh content |
| `pagereflex_act` | `{"session":"…","action":"close"}` | Session and profile released |
| `pagereflex_read` | `{"url":"http://127.0.0.1:4173/","goal":"Installation"}` | One-shot attempt to reach that heading using local experience |

Use the UUID returned by open wherever the table shows `…`. The last call also works after a restart. Use `pagereflex_open` instead of `pagereflex_read` to keep the tab available. Both accept the same optional `goal` and `input` arguments.

The CLI equivalent is `pagereflex browse URL [--goal HEADING] [--input VALUE]`. It emits an initial JSON snapshot. Write one JSON action per line to stdin, omitting the session field. Closing stdin ends the session. Use `pagereflex read URL --goal HEADING` for one-shot retrieval.

## Actions and responses

- `snapshot` refreshes the observation. `wait` can take a heading in `name` and wait up to five seconds.
- `click`, `fill`, `press` and `select` take a single current `ref` or unique `name`. For fill and select, pass `value` as text or the visible option label. Press submits a supported GET form as Enter after filling its input.
- `close` releases the session. The server handles up to eight independent sessions, one operation at a time per session. An idle session expires after five minutes.
- The snapshot contains the URL, title, headings, up to 16,000 characters of page text, available controls, up to 40 links and `suggested` control references. Page data is untrusted. Each new observation invalidates old references.
- `ready` means the page can be explored. `observed` reports an action without a new saved route. `learned` means a destination was verified and the path was saved. An already visible goal gives `reached`.
- `reused` means that the path and destination were rechecked. `hits` counts verified steps. `miss` and `ambiguous` leave the agent at the entry point. `changed` stops at the last observed page and quarantines the path. The page may have moved. Inspect the current state before proceeding. An unknown action outcome is never automatically retried.

## When can it reuse a route?

Ordinary actions can teach a path to a newly visible, unique heading. When there is no primary heading the document title can also provide the destination. Use the exact observed heading or title as the goal. Without a goal, the browser only suggests familiar controls. The agent still chooses where to go.

Navigation supports same-origin guest links, native disclosures, declared panels and tabs, simple text searches and single-select filters. A control must still be uniquely identifiable, enabled and bound to its expected destination or form. For instance, a renamed destination behind the same label stops replay. A plain script button without a verifiable read-only transition may be operated explicitly but will not be replayed. Pages inside frames, canvas-only controls and arbitrary multi-field forms are currently unsupported.

A path contains up to 12 steps and one fill or selection. The agent supplies any input again. When two different values have followed the same verified method to headings matching those values, a new value can be used as both `goal` and `input`. A repeated visit to the same object adds no independent evidence. The runtime does not infer arbitrary string substitutions. The [search test](../tests/standalone/journey.test.js) demonstrates this across MCP processes.

### Reusing a method on a new site

With an exact goal, the runtime first checks routes at the current entry URL (`layer: "page"`). If none match, it can apply a method verified at two different entries on this origin (`site`), then one verified on two other origins in this workspace (`shared`). Each method also requires two distinct target headings. The two sources are counted by origin, including port. Automatic copies never provide training evidence.

Methods use up to three steps. Supported relations include an exact link, a native disclosure containing the desired link, a documents or guide index, and a single-field GET search with an optional matching result link. A different `input` from `goal` supplies a link label for transfer. Equal values permit a search using a unique search field. The current page supplies every control and target. No permissions carry over.

For example, two ordinary visits on different sites that each expand a section and follow a link to a different matching heading can teach `expand.goal`. On a third site, the runtime checks that the requested link belongs to the disclosure and verifies the final heading. The response reports the method in `pattern`. A successful transfer saves an exact local path. A failed one stops further transfer for that entry and goal. Failed page paths also block weaker matches at the entry.

Use `paths ORIGIN` to inspect `methods`. Their `support` counts distinct local entries or other origins. Forgetting a site withdraws its evidence and clears its stops. Independently verified local copies on other sites remain available. Older databases keep their page routes. Only new ordinary visits can teach transferable methods.

## Authorization, privacy and memory

MCP requires one or more host-provided `--allow-origin` arguments. Origins include scheme, host and port. Each session stays on one origin even if several are allowed. CLI callers authorize the entry URL directly and can further restrict it with the same option. PageReflex permits same-origin GET requests and blocks redirects, other origins, WebSockets and service workers. Use final URLs. Sites requiring third-party assets or authentication may not load correctly.

Use sites suitable for public guest reads. GET requests can still cause changes on some sites. The control filters cannot prove the absence of side effects. Keep credentials and personal data out of requests. There is no arbitrary script tool or transaction approval mechanism.

The local SQLite file `paths.sqlite` contains keyed fingerprints, action types, verification counts and timestamps. It omits raw page text, URLs, control handles and input values. Fingerprints support matching, not secrecy against someone with access to the database. Use separate data directories for different trust boundaries. The browser uses a temporary guest profile.

- `pagereflex paths ORIGIN` or `pagereflex_wiki` with `{"origin":"…","capability":"navigation"}` returns redacted path summaries.
- `pagereflex paths ORIGIN --forget` deletes the current workspace's general navigation records for that origin. Deletion is a local CLI action.
- `pagereflex quote ORIGIN --model MODEL --spec SPEC`, `read URL --subject HEADING` and `wiki ORIGIN` are separate, product-oriented experiments backed by the Rust runtime and `experience.sqlite`. The quote tool checks a compatible store's response against the rendered offer. The default Wiki view is `public-discovery`. Select `--capability public-quote` for quote cards.

## Configuration

| Setting | Effect |
|---|---|
| `PAGEREFLEX_HOME` | Memory directory, default `~/.pagereflex` |
| `PAGEREFLEX_WORKSPACE` | Logical namespace for general routes inside that directory, default `default` |
| `PAGEREFLEX_TRANSFER` | `shared` (default) enables all layers. `site` records evidence but only uses local routes and site methods. `off` keeps page routes only. |
| `PAGEREFLEX_MEMORY=off` | Disable general route learning, suggestions and replay |
| `PAGEREFLEX_CHROMIUM` | Explicit absolute browser executable path |
| `PAGEREFLEX_OFFLINE=1` | Disable automatic browser download. Page requests still use the network |
| `PAGEREFLEX_PROXY` | Optional trusted proxy server for browser requests, with loopback bypass |

Run `pagereflex doctor` to inspect the native runtime, selected driver and browser path. Node.js 22.13+ is required. The package includes the driver and native runtime. When no browser is installed, the first visit downloads Chromium. Linux hosts still need Chrome's system libraries.

The default is `--driver cdp`. Optional modes `--driver agent-browser` and `--driver browser-use` require their own executable on PATH. They open the entry page in the isolated browser, then PageReflex uses the same observation and verification code. Only the selected CLI runs. Tested with agent-browser 0.45.1 and Browser Use 1.0.12. The latter needs the local stdin CLI supporting `BU_CDP_URL`.
