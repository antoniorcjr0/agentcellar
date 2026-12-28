"""HTML building blocks of the read-only page (ADR 0011, 0013): escaping, layout and tables.

Every value that reaches a page goes through `esc`. Agent text is never an `Html`.
"""

import html
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from string import Template
from urllib.parse import quote

from agentcellar import __version__

DESCRIPTION_WIDTH = 120
NAV = (
    ("/", "Agents"),
    ("/map", "Map"),
    ("/pairs", "Pairs"),
    ("/status", "Status"),
    ("/setup", "Setup"),
    ("/quality", "Evaluation (early)"),
)
SECONDARY_NAV = "/quality"  # phase 2 (ADR 0028): last, and visually quieter


class Html(str):
    """Markup built here from escaped values. Agent text is never an `Html`."""


def esc(value: object) -> Html:
    """The one way a value enters a page: control characters replaced, then HTML-escaped."""
    if isinstance(value, Html):
        return value
    text = "".join(
        " " if unicodedata.category(c) == "Cc" and c not in "\n\r\t" else c for c in str(value)
    )
    return Html(html.escape(text, quote=True))


def element(tag: str, /, *content: object, **attributes: object) -> Html:
    pairs = "".join(f' {"class" if k == "cls" else k}="{esc(v)}"' for k, v in attributes.items())
    return Html(f"<{tag}{pairs}>{''.join(esc(c) for c in content)}</{tag}>")


def void(tag: str, /, **attributes: object) -> Html:
    pairs = "".join(f' {k}="{esc(v)}"' for k, v in attributes.items())
    return Html(f"<{tag}{pairs}>")


def fill(template: Template, **values: object) -> Html:
    return Html(template.substitute({k: esc(v) for k, v in values.items()}))


def link(url: str, text: object) -> Html:
    return element("a", text, href=url)


def join(parts: list[Html]) -> Html:
    return Html("".join(parts))


LAYOUT = Template(
    """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title - AgentCellar</title>
<link rel="icon" type="image/png" href="/static/icon.png">
<link rel="stylesheet" href="/static/style.css">
</head>
<body>
<a class="skip" href="#main">Skip to the content</a>
$header
<main id="main">
$body
</main>
<footer>
<p>AgentCellar home: <code>$home</code>. This page only reads; it changes nothing.</p>
</footer>
</body>
</html>
"""
)


@dataclass(frozen=True)
class Page:
    title: str
    current: str  # the nav target this page belongs to; "" for none
    body: Html


def page(title: str, current: str, *body: Html) -> Page:
    return Page(title, current, join(list(body)))


def site_header(current: str) -> Html:
    logo = element(
        "picture",
        void("source", srcset="/static/logo-dark.png", media="(prefers-color-scheme: dark)"),
        void("img", src="/static/logo-light.png", alt="AgentCellar", width=92, height=85),
    )
    items = []
    for url, text in NAV:
        extra: dict[str, object] = {"cls": "secondary"} if url == SECONDARY_NAV else {}
        if url == current:
            extra["aria-current"] = "page"
        items.append(element("a", text, href=url, **extra))
    return element(
        "header",
        element("a", logo, href="/", cls="brand"),
        element("nav", *items, **{"aria-label": "Main"}),
        element("span", f"v{__version__}", cls="version"),
    )


def layout(home: Path, shown: Page) -> Html:
    return fill(
        LAYOUT,
        title=shown.title,
        header=site_header(shown.current),
        body=shown.body,
        home=home,
    )


def code(text: str) -> Html:
    return element("code", text)


def table(headers: tuple[str, ...], rows: list[list[object]]) -> Html:
    head = element("tr", *[element("th", h, scope="col") for h in headers])
    lines = [element("tr", *[element("td", cell) for cell in row]) for row in rows]
    inner = element("table", element("thead", head), element("tbody", *lines))
    return element("div", inner, cls="scroll", tabindex="0")


def badge(platform: str) -> Html:
    return element("span", platform, cls=f"badge {platform}")


def short(text: str) -> str:
    return text if len(text) <= DESCRIPTION_WIDTH else text[: DESCRIPTION_WIDTH - 1] + "…"


def agent_url(platform: str, name: str) -> str:
    return f"/agent/{platform}/{quote(name, safe='')}"


def agent_link(platform: str, name: str) -> Html:
    return link(agent_url(platform, name), name)


def mark(text: str, kind: str) -> Html:
    """A status word with a class. The word carries the meaning; the color only helps."""
    return element("span", text, cls=f"mark {kind}")


def level_mark(level: str, measured: str = "") -> Html:
    """A level as text first (`[L2]`); the class only adds a shape and a color. A level that rests
    on a stored measurement is followed by its date, so it is never shown without one."""
    kind = {"L3": "ok", "L2": "ok", "L1": "info", "L0": "warn"}.get(level, "bad")
    shape = level.split()[0].lower() if level.startswith("L") and " " not in level else "none"
    mark_ = element("span", f"[{level}]", cls=f"mark {kind} lvl lvl-{shape}")
    if level in ("L2", "L3") and measured:
        return join([mark_, element("span", f" measured {measured}", cls="muted")])
    return mark_


def cellar_mark(in_cellar: bool, differs: bool) -> Html:
    if not in_cellar:
        return mark("not in cellar", "none")
    return join(
        [mark("in cellar", "ok"), mark("source differs", "warn")]
        if differs
        else [mark("in cellar", "ok")]
    )
