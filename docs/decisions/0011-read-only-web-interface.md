# 0011 — Read-only web interface

- **Status:** Proposed (2026-12-16). Applies the stack choice of [0006](0006-stack.md) (Proposed), and relies on [0009](0009-cellar-layout-and-history.md) (reads need no lock) and [0010](0010-translation-and-replication.md) (manifest, pairing).
- **Direction change (2026-12-28):** the owner decided the page becomes the main flow, with actions. [0030](0030-web-with-actions.md) (Proposed) would supersede D2 and D6 when accepted. Until then this ADR holds and the page stays read only.
- **Context:** The owner wants to see agents, versions and one-platform agents on a page. The page must not become a way to write, and it must not be reachable from the network. Every value on it comes from files the tool did not create, so it is untrusted.
- **Decision:**
  - **D1 Server.** `agentcellar ui [--port N] [--no-open]` runs `http.server.ThreadingHTTPServer` bound to `("127.0.0.1", port)`. The address is a constant: there is no host option. Default port 8765; `0` picks a free one. No framework, no JavaScript, no new dependency. One CSS file ships in the package.
  - **D2 Read-only.** Only `GET` and `HEAD` are served; any other method is 405 with `Allow: GET, HEAD`. The module reads the cellar with `CellarFiles` and `read_cellar` and never opens the lock, repairs, or records a hand edit. A missing home is an empty state and nothing is created. Every request reads sources and cellar again (no cache).
  - **D3 Untrusted values.** Every value enters a page through one escaping helper (`html.escape`, quotes included, control characters replaced). Instructions are shown in `<pre>`. A route name is looked up in the loaded agents and is never joined into a path. Hostile paths (an encoded slash outside the agent name segment, NUL or control character, over 2,048 bytes, a name over 256 characters) are 400; unknown routes and names are 404. An encoded slash inside the name segment is allowed, because an agent can be named `team/reviewer`; the name is only compared with loaded names, so an unknown `a/b` is 404.
  - **D4 Headers.** Every response carries `Content-Security-Policy: default-src 'self'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` and a UTF-8 `Content-Type`. The policy forbids inline styles, so pages have no `style` attribute and no `<style>`.
  - **D5 No outbound call.** The module has no HTTP client, no `socket` and no external URL in any page. Agent text may contain URLs; it is shown as text and never becomes a link or a resource.
  - **D6 No `Origin` or `Host` check** while every route is a read-only GET (0006 section 3). A write route must add that check in the same change that adds it.
- **Alternatives:**
  - A web framework (rejected: a dependency for five read-only routes).
  - A small JavaScript file for sorting and filtering (rejected: the filters work with query parameters, and a script weakens the policy for no need).
  - A token in the URL (rejected for now: it protects nothing that GET-only loopback does not, and it would sit in browser history).
- **Consequences:**
  - Any process of the same user on the machine can read the page: loopback is not authentication. The README says so.
  - Another local web page can send a request to the port, but without CORS headers it cannot read the answer. A DNS-rebinding page could read it, because there is no `Host` check yet. The data is the owner's own agent definitions; this is accepted while the page is read-only and is the first thing to close before editing exists.
  - Editing, when it comes, needs a new ADR that supersedes this one for D2 and D6.
