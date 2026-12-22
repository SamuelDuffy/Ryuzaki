"""Safe display of an email's HTML body (FF08): an allow-list rewrite, standard library only.

The output is a complete document meant for a sandboxed frame (no scripts, no same origin). It
is safe on its own as well:
- only listed elements and attributes survive; every `on*` handler, `style` attribute, `class`
  and `id` is dropped;
- `script`, `style`, `iframe`, `object`, `embed`, `form` controls, `svg`, `math`, `template`,
  `head` and similar elements are removed with their content;
- links keep their text but lose their target (nothing is followed);
- an image shows only when it is a `cid:` reference to an image part of the same message within
  the size limit, embedded as a `data:` URI; every other source (http, https, protocol-relative,
  file, data from the source, unknown) is blocked and replaced by a visible placeholder;
- the document's own Content-Security-Policy is `default-src 'none'; img-src data:;
  style-src 'unsafe-inline'`, so nothing can load from a network even if a rule were missed.

Counts of everything removed or blocked come back in an `HtmlReport`; no text is logged.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable
from html import escape
from html.parser import HTMLParser

from ..schemas.mail import HtmlReport

CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'none'"

_KEEP = frozenset(
    [
        "a",
        "abbr",
        "address",
        "b",
        "big",
        "blockquote",
        "br",
        "caption",
        "center",
        "cite",
        "code",
        "col",
        "colgroup",
        "dd",
        "del",
        "div",
        "dl",
        "dt",
        "em",
        "figcaption",
        "figure",
        "font",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "i",
        "img",
        "ins",
        "kbd",
        "li",
        "mark",
        "ol",
        "p",
        "pre",
        "q",
        "s",
        "samp",
        "small",
        "span",
        "strike",
        "strong",
        "sub",
        "sup",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "tt",
        "u",
        "ul",
        "var",
    ]
)
_DROP_WITH_CONTENT = frozenset(
    [
        "script",
        "style",
        "iframe",
        "frame",
        "frameset",
        "object",
        "embed",
        "applet",
        "noscript",
        "noembed",
        "template",
        "svg",
        "math",
        "head",
        "title",
        "textarea",
        "select",
        "button",
        "audio",
        "video",
        "canvas",
        "map",
    ]
)
_VOID = frozenset(
    [
        "br",
        "hr",
        "img",
        "col",
        "input",
        "meta",
        "link",
        "base",
        "area",
        "source",
        "track",
        "wbr",
        "param",
    ]
)
_ATTRS = frozenset(
    [
        "align",
        "valign",
        "colspan",
        "rowspan",
        "width",
        "height",
        "border",
        "cellpadding",
        "cellspacing",
        "bgcolor",
        "color",
        "dir",
        "lang",
        "title",
        "alt",
        "size",
        "face",
        "start",
        "type",
        "span",
    ]
)
_SAFE_VALUE = re.compile(r"^[#\w .,%-]{0,80}$")
_IMAGE_TYPES = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF87a": "image/gif",
    b"GIF89a": "image/gif",
}

_STYLE = (
    "body{font:14px/1.5 system-ui,sans-serif;margin:12px;color:#1a1a1a;background:#fff;"
    "word-wrap:break-word}img{max-width:100%}"
    ".rz-blocked{display:inline-block;border:1px dashed #888;padding:0 4px;font-size:12px;"
    "color:#555}"
)


def image_type(data: bytes) -> str | None:
    return next((m for sig, m in _IMAGE_TYPES.items() if data.startswith(sig)), None)


class _Sanitizer(HTMLParser):
    def __init__(self, resolve_cid: Callable[[str], bytes | None], max_image: int) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.resolve_cid = resolve_cid
        self.max_image = max_image
        self.n = {
            "scripts": 0,
            "handlers": 0,
            "remote": 0,
            "inline_ok": 0,
            "inline_missing": 0,
            "links": 0,
            "styles": 0,
            "elements": 0,
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=True)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], *, closed: bool) -> None:
        if tag in _DROP_WITH_CONTENT:
            self.n[
                "scripts" if tag == "script" else "styles" if tag == "style" else "elements"
            ] += 1
            if not closed and tag not in _VOID:
                self.skip += 1
            return
        if self.skip:
            return
        self.n["handlers"] += sum(1 for k, _ in attrs if k.startswith("on"))
        self.n["styles"] += sum(1 for k, _ in attrs if k == "style")
        self._count_remote_attrs(tag, attrs)
        if tag not in _KEEP:
            if tag not in ("html", "body"):
                self.n["elements"] += 1
            return
        if tag == "img":
            self._img(attrs)
            return
        kept = [
            f' {k}="{escape(v)}"'
            for k, v in attrs
            if k in _ATTRS and v is not None and _SAFE_VALUE.match(v)
        ]
        if tag == "a" and any(k == "href" for k, _ in attrs):
            self.n["links"] += 1
            kept.append(' title="Link not followed"')
        self.out.append(f"<{tag}{''.join(kept)}>")

    def _count_remote_attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for k, v in attrs:
            remote = k in ("background", "poster", "srcset", "lowsrc", "dynsrc")
            if v and (remote or (k == "src" and tag != "img")):
                self.n["remote"] += 1

    def _img(self, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        src = (a.get("src") or "").strip()
        alt = escape(a.get("alt") or "", quote=True)[:200]
        if src.lower().startswith("cid:"):
            data = self.resolve_cid(src[4:].strip().strip("<>"))
            media = image_type(data) if data is not None else None
            if data is not None and media is not None and len(data) <= self.max_image:
                self.n["inline_ok"] += 1
                uri = f"data:{media};base64,{base64.b64encode(data).decode('ascii')}"
                self.out.append(f'<img src="{uri}" alt="{alt}" data-inline="resolved">')
                return
            self.n["inline_missing"] += 1
            self.out.append(
                '<span class="rz-blocked" data-blocked="inline">inline image unavailable</span>'
            )
            return
        if src:
            self.n["remote"] += 1
        self.out.append('<span class="rz-blocked" data-blocked="remote">image not loaded</span>')

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_WITH_CONTENT:
            if tag not in _VOID and self.skip:
                self.skip -= 1
            return
        if self.skip or tag not in _KEEP or tag in _VOID:
            return
        self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(escape(data, quote=False))


def sanitize_html(
    source: str,
    *,
    resolve_cid: Callable[[str], bytes | None],
    charset: str | None,
    max_chars: int,
    max_image: int,
) -> tuple[str, HtmlReport]:
    """The safe document and what was removed. `resolve_cid` returns a same-message part's
    decoded bytes by Content-ID (without angle brackets), or None."""
    truncated = len(source) > max_chars
    p = _Sanitizer(resolve_cid, max_image)
    p.feed(source[:max_chars])
    p.close()
    body = "".join(p.out)
    doc = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<meta name="referrer" content="no-referrer">'
        f"<style>{_STYLE}</style></head><body>{body}</body></html>"
    )
    n = p.n
    return doc, HtmlReport(
        charset=charset,
        truncated=truncated,
        n_scripts_removed=n["scripts"],
        n_event_handlers_removed=n["handlers"],
        n_remote_blocked=n["remote"],
        n_inline_resolved=n["inline_ok"],
        n_inline_unresolved=n["inline_missing"],
        n_links_disabled=n["links"],
        n_styles_removed=n["styles"],
        n_elements_removed=n["elements"],
    )
