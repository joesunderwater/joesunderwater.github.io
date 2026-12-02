#!/usr/bin/env python3
"""Joe Hartmann Finds static site generator.

Reads pin metadata from pins.json and article prose from content/<id>.md,
then writes a complete static site into docs/ (GitHub Pages friendly).

Existing content files are never overwritten by this script.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from PIL import Image

PACIFIC = ZoneInfo("America/Los_Angeles")
OG_WIDE = (1200, 630)

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"


def load_config() -> dict:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    cfg["base_path"] = (cfg.get("base_path") or "").rstrip("/")
    cfg["base_url"] = (cfg.get("base_url") or "").rstrip("/")
    return cfg


def bp(cfg: dict, path: str) -> str:
    """Prefix a site-absolute path with optional GitHub Pages base_path."""
    if not path.startswith("/"):
        path = "/" + path
    return f"{cfg['base_path']}{path}"


def abs_url(cfg: dict, path: str) -> str:
    path = bp(cfg, path)
    return f"{cfg['base_url']}{path}" if cfg["base_url"] else path


def iso_datetime(day: str) -> str:
    """YYYY-MM-DD -> ISO 8601 datetime at local midnight in America/Los_Angeles."""
    try:
        dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=PACIFIC)
        return dt.isoformat()
    except (ValueError, TypeError):
        return day or ""


def file_mtime_iso(path: str | Path | None) -> str:
    if not path:
        return ""
    pth = Path(path)
    if not pth.is_file():
        return ""
    return datetime.fromtimestamp(pth.stat().st_mtime, tz=PACIFIC).replace(microsecond=0).isoformat()


def later_iso(*values: str) -> str:
    parsed = []
    for v in values:
        if not v:
            continue
        try:
            parsed.append(datetime.fromisoformat(v))
        except ValueError:
            continue
    if not parsed:
        return values[-1] if values else ""
    return max(parsed).isoformat()


def pinterest_profile_url(cfg: dict, items: list[dict] | None = None) -> str | None:
    """Return the Pinterest profile URL from config or from a board_url. Never invent one."""
    raw = (cfg.get("pinterest_profile") or "").strip()
    if raw:
        return raw.rstrip("/") + "/"
    for item in items or []:
        url = (item.get("board_url") or "").strip()
        if not url:
            continue
        parsed = urlparse(url)
        if "pinterest.com" not in (parsed.netloc or "").lower():
            continue
        parts = [part for part in parsed.path.split("/") if part]
        if parts:
            return f"{parsed.scheme or 'https'}://{parsed.netloc}/{parts[0]}/"
    return None


def org_id(cfg: dict) -> str:
    return abs_url(cfg, "/") + "#organization"


def site_id(cfg: dict) -> str:
    return abs_url(cfg, "/") + "#website"


def logo_url(cfg: dict) -> str:
    return abs_url(cfg, "/images/logo.png")


def organization_node(cfg: dict, same_as: list[str] | None = None) -> dict:
    node = {
        "@type": "Organization",
        "@id": org_id(cfg),
        "name": cfg["site_name"],
        "url": abs_url(cfg, "/"),
        "logo": {
            "@type": "ImageObject",
            "url": logo_url(cfg),
            "width": 512,
            "height": 512,
        },
    }
    if same_as:
        node["sameAs"] = same_as
    return node


def website_node(cfg: dict) -> dict:
    return {
        "@type": "WebSite",
        "@id": site_id(cfg),
        "name": cfg["site_name"],
        "description": cfg.get("description") or cfg.get("tagline") or "",
        "url": abs_url(cfg, "/"),
        "inLanguage": cfg.get("language") or "en",
        "publisher": {"@id": org_id(cfg)},
    }


def board_niche(items: list[dict]) -> str:
    counts: dict[str, int] = defaultdict(int)
    for item in items:
        niche = (item.get("niche") or "").strip()
        if niche:
            counts[niche] += 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def board_copy(name: str, items: list[dict]) -> tuple[str, str, str]:
    """Unique title, meta description, and lede from real board data only."""
    n = len(items)
    niche = board_niche(items)
    article_word = "article" if n == 1 else "articles"
    title = f"{name} – Amazon finds"
    covering = f", covering {niche}" if niche else ""
    desc = (
        f"Amazon finds from the {name} Pinterest board{covering}. "
        f"{n} short {article_word}, each with a link to the pin and a path to check the current price on Amazon."
    )
    lede = (
        f"{desc} Browse the board on Pinterest, or open an article to read more. "
        "Lifestyle photos on these pages set the mood — they are not pictures of the products themselves."
    )
    return title, desc, lede


def crumbs_html(cfg: dict, trail: list[tuple[str, str | None]]) -> str:
    """Visible breadcrumb nav. The last item is the current page (no link) if path is None or is the current page."""
    parts = []
    last_i = len(trail) - 1
    for i, (label, path) in enumerate(trail):
        text = html.escape(label)
        is_last = i == last_i
        if is_last or not path:
            parts.append(f'<li><span aria-current="page">{text}</span></li>')
        else:
            parts.append(f'<li><a href="{html.escape(bp(cfg, path))}">{text}</a></li>')
    return (
        '<nav class="crumbs" aria-label="Breadcrumb"><ol>'
        + "".join(parts)
        + "</ol></nav>"
    )


def breadcrumb_list(cfg: dict, trail: list[tuple[str, str]]) -> dict:
    elements = []
    for i, (label, path) in enumerate(trail, start=1):
        elements.append({
            "@type": "ListItem",
            "position": i,
            "name": label,
            "item": abs_url(cfg, path),
        })
    return {
        "@type": "BreadcrumbList",
        "itemListElement": elements,
    }


def cover_crop(im: Image.Image, tw: int, th: int) -> Image.Image:
    w, h = im.size
    if w == 0 or h == 0:
        return im
    scale = max(tw / w, th / h)
    nw, nh = max(tw, int(round(w * scale))), max(th, int(round(h * scale)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, (nw - tw) // 2)
    top = max(0, (nh - th) // 2)
    return resized.crop((left, top, left + tw, top + th))


MOOD_ALT_GENERIC = "Lifestyle photo for mood and styling inspiration — not a photo of the product itself"
MOOD_ALT_PREFIX = "Lifestyle photo for mood and styling inspiration — not a photo of "
# Used only when a pin has a usable clean_image_path (a product photo, no hook banner).
# Existing articles have no clean_image_path, so they keep their mood-photo captions.
PRODUCT_ALT_TEMPLATE = (
    "Illustrative photo of {product}; check the Amazon listing for exact color and details"
)


def resolve_article_image(pin: dict) -> tuple[Path, bool]:
    """Use pin["clean_image_path"] when that field is set and the file exists.

    Otherwise fall back to pin["image_path"] (the Pinterest pin image, which may
    include a text hook banner). Older pins have no clean_image_path, so their
    published photos stay unchanged.
    """
    raw = (pin.get("clean_image_path") or "").strip()
    if raw:
        path = Path(raw)
        if path.is_file():
            return path, True
    return Path(pin["image_path"]), False


def write_og_crop(src: Path, dest: Path, size: tuple[int, int] = OG_WIDE) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tw, th = size
    if dest.is_file() and dest.stat().st_mtime >= src.stat().st_mtime:
        return {"jpg": dest.name, "width": tw, "height": th}
    with Image.open(src) as im:
        cropped = cover_crop(im.convert("RGB"), tw, th)
        cropped.save(dest, "JPEG", quality=86, optimize=True)
    return {"jpg": dest.name, "width": tw, "height": th}


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-") or "item"


def board_slug(board: str) -> str:
    # Apostrophes are dropped so "Valentine's & Date Night" -> valentines-date-night.
    return slugify(board.replace("'", "").replace("\u2019", ""))


def parse_front_matter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return {}, raw
    meta: dict = {}
    for line in parts[1].splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, val = line.split(":", 1)
        meta[key.strip()] = val.strip().strip('"').strip("'")
    return meta, parts[2].lstrip("\n")


def md_to_html(src: str) -> str:
    """Small, dependency-free Markdown subset: headings, lists, emphasis, links, hr, paragraphs."""
    lines = src.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_ul = False
    para: list[str] = []

    def close_lists():
        nonlocal in_ul
        if in_ul:
            out.append("</ul>")
            in_ul = False

    def flush_para():
        nonlocal para
        if para:
            out.append("<p>" + inline(" ".join(para).strip()) + "</p>")
            para = []

    def inline(text: str) -> str:
        # Escape first, then restore simple markdown.
        text = html.escape(text)
        text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", text)
        text = re.sub(
            r"\[([^\]]+)\]\(([^)]+)\)",
            r'<a href="\2">\1</a>',
            text,
        )
        return text

    for line in lines:
        if line.strip() == "---":
            flush_para()
            close_lists()
            out.append("<hr>")
            continue
        m = re.match(r"^(#{1,4})\s+(.+)$", line)
        if m:
            flush_para()
            close_lists()
            level = len(m.group(1))
            out.append(f"<h{level}>{inline(m.group(2))}</h{level}>")
            continue
        m = re.match(r"^[-*]\s+(.+)$", line)
        if m:
            flush_para()
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{inline(m.group(1))}</li>")
            continue
        if not line.strip():
            flush_para()
            close_lists()
            continue
        if in_ul:
            close_lists()
        para.append(line.strip())

    flush_para()
    close_lists()
    return "\n".join(out)


def extract_faq(body_md: str) -> list[tuple[str, str]]:
    """Pull Q/A pairs from a 'Quick FAQ' heading if present, for JSON-LD."""
    m = re.search(r"^##\s+Quick FAQ\s*$", body_md, re.M)
    if not m:
        return []
    rest = body_md[m.end():]
    nxt = re.search(r"^##\s+", rest, re.M)
    if nxt:
        rest = rest[: nxt.start()]
    faqs = []
    parts = re.split(r"^###\s+", rest, flags=re.M)
    for part in parts[1:]:
        lines = part.strip().splitlines()
        if not lines:
            continue
        q = lines[0].strip()
        a = " ".join(ln.strip() for ln in lines[1:] if ln.strip())
        if q and a:
            faqs.append((q, a))
    return faqs


def first_paragraph(body_md: str) -> str:
    for block in re.split(r"\n\s*\n", body_md.strip()):
        block = block.strip()
        if block.startswith("#"):
            continue
        text = re.sub(r"[*_[\]#>`]", "", block)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 40:
            return text
    return ""


def load_pins(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit(f"Expected a JSON array in {path}")
    return data


def load_articles(content_dir: Path) -> dict[str, dict]:
    articles = {}
    for path in sorted(content_dir.glob("*.md")):
        if path.name.startswith("_"):
            continue
        raw = path.read_text(encoding="utf-8")
        meta, body = parse_front_matter(raw)
        pin_id = meta.get("id") or path.stem
        meta["id"] = pin_id
        meta["body"] = body
        meta["_path"] = str(path)
        articles[pin_id] = meta
    return articles


def process_image(src: Path, dest_stem: Path) -> dict:
    """Write webp + jpeg copies. Returns relative filenames and dimensions."""
    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    webp = dest_stem.with_suffix(".webp")
    _jpg = dest_stem.with_suffix(".jpg")
    if webp.is_file() and _jpg.is_file() and min(webp.stat().st_mtime, _jpg.stat().st_mtime) >= src.stat().st_mtime:
        with Image.open(webp) as _im:
            return {"webp": webp.name, "jpg": _jpg.name, "width": _im.size[0], "height": _im.size[1]}
    jpeg = dest_stem.with_suffix(".jpg")
    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        # Keep 2:3 lifestyle frames reasonably sized for the web.
        max_w = 1200
        if w > max_w:
            ratio = max_w / w
            im = im.resize((max_w, int(h * ratio)), Image.Resampling.LANCZOS)
            w, h = im.size
        im.save(webp, "WEBP", quality=80, method=6)
        im.save(jpeg, "JPEG", quality=86, optimize=True)
    return {"webp": webp.name, "jpg": jpeg.name, "width": w, "height": h}



SITE_CTX: dict = {"guides": [], "boards": []}


def footer_html(cfg) -> dict:
    social = ""
    links = []
    for label, url in (cfg.get("socials") or {}).items():
        links.append(f'<a href="{html.escape(url, quote=True)}" rel="me noopener" target="_blank">{html.escape(label)}</a>')
    if cfg.get("pinterest_profile"):
        links.insert(0, f'<a href="{html.escape(cfg["pinterest_profile"], quote=True)}" rel="me noopener" target="_blank">Pinterest</a>')
    if links:
        social = '<p class="social">Follow: ' + " · ".join(links) + "</p>"
    parts = []
    if SITE_CTX["guides"]:
        items = " ".join(f'<a href="{bp(cfg, "/guides/" + g["slug"] + "/")}">{html.escape(g["h1"])}</a>' for g in SITE_CTX["guides"])
        parts.append(f'<nav class="footer-links" aria-label="Guides"><strong>Guides</strong> {items}</nav>')
    if SITE_CTX["boards"]:
        items = " ".join(f'<a href="{bp(cfg, "/boards/" + slug + "/")}">{html.escape(name)}</a>' for name, slug in SITE_CTX["boards"])
        parts.append(f'<nav class="footer-links" aria-label="Boards"><strong>Boards</strong> {items}</nav>')
    return {"social": social, "links": "".join(parts)}


def load_site_data(cfg: dict) -> tuple[dict, dict]:
    boards = json.loads((ROOT / "boards.json").read_text(encoding="utf-8")) if (ROOT / "boards.json").is_file() else {}
    guides = json.loads((ROOT / "guides.json").read_text(encoding="utf-8")) if (ROOT / "guides.json").is_file() else {}
    return boards, guides


def strip_md(text: str) -> str:
    """Plain text for JSON-LD: drop markdown links/emphasis."""
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def page_shell(cfg, title, description, canonical_path, body, og=None, jsonld=None, extra_head="", html_title=None):
    site = html.escape(cfg["site_name"])
    if html_title:
        full_title = html_title
    elif title != cfg["site_name"]:
        full_title = f"{title} · {cfg['site_name']}"
    else:
        full_title = cfg.get("home_title") or cfg["site_name"]
    desc = html.escape(description or cfg.get("description") or "")
    canonical = abs_url(cfg, canonical_path)
    og = og or {}
    og_title = html.escape(og.get("title") or title)
    og_desc = html.escape(og.get("description") or description or "")
    og_fallback = cfg.get("og_image_wide") or cfg.get("og_image_fallback") or "/images/og-default-wide.jpg"
    og_image = og.get("image") or abs_url(cfg, og_fallback)
    og_type = og.get("type") or "website"
    og_w = og.get("width") or 1200
    og_h = og.get("height") or 630
    published = og.get("published_time") or ""
    modified = og.get("modified_time") or ""
    section = og.get("section") or ""
    css = bp(cfg, "/css/style.css")
    home = bp(cfg, "/")
    about = bp(cfg, "/about/")
    disclosure = bp(cfg, "/disclosure/")
    feed = bp(cfg, "/feed.xml")
    favicon = bp(cfg, "/favicon.svg")
    favicon_png = bp(cfg, "/favicon-192.png")
    font_serif = bp(cfg, "/fonts/fraunces-500-700-latin.woff2")
    font_sans = bp(cfg, "/fonts/source-sans-3-latin.woff2")
    tw_site = (cfg.get("twitter_site") or "").strip()
    twitter_site_meta = f'<meta name="twitter:site" content="{html.escape(tw_site)}">' if tw_site else ""
    gsc = (cfg.get("google_site_verification") or "").strip()
    gsc_meta = f'<meta name="google-site-verification" content="{html.escape(gsc)}">' if gsc else ""
    nav_guides = bp(cfg, "/guides/")
    footer_extra = footer_html(cfg)
    article_meta = []
    if published:
        article_meta.append(f'<meta property="article:published_time" content="{html.escape(published)}">')
    if modified:
        article_meta.append(f'<meta property="article:modified_time" content="{html.escape(modified)}">')
    if section:
        article_meta.append(f'<meta property="article:section" content="{html.escape(section)}">')
    article_time = "\n  ".join(article_meta)
    jsonld_html = ""
    if jsonld:
        jsonld_html = (
            '<script type="application/ld+json">'
            + json.dumps(jsonld, ensure_ascii=False)
            + "</script>"
        )
    year = date.today().year
    disclosure_txt = html.escape(cfg["disclosure"])
    return f"""<!DOCTYPE html>
<html lang="{html.escape(cfg.get('language','en'))}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(full_title)}</title>
  <meta name="description" content="{desc}">
  <link rel="canonical" href="{html.escape(canonical)}">
  <link rel="icon" href="{favicon}" type="image/svg+xml">
  <link rel="icon" href="{favicon_png}" type="image/png" sizes="192x192">
  <link rel="apple-touch-icon" href="{favicon_png}">
  <link rel="alternate" type="application/rss+xml" title="{site} RSS" href="{feed}">
  <meta property="og:type" content="{html.escape(og_type)}">
  <meta property="og:site_name" content="{site}">
  <meta name="p:domain_verify" content="089ed43513335d03e342307af543eb71"/>
  <meta name="msvalidate.01" content="23C068D052CA8398C7D55FD934FC69B6"/>
  <meta property="og:title" content="{og_title}">
  <meta property="og:description" content="{og_desc}">
  <meta property="og:url" content="{html.escape(canonical)}">
  <meta property="og:image" content="{html.escape(og_image)}">
  <meta property="og:image:width" content="{og_w}">
  <meta property="og:image:height" content="{og_h}">
  <meta name="twitter:card" content="summary_large_image">
  {twitter_site_meta}
  {gsc_meta}
  <meta name="twitter:title" content="{og_title}">
  <meta name="twitter:description" content="{og_desc}">
  <meta name="twitter:image" content="{html.escape(og_image)}">
  {article_time}
  <meta name="robots" content="index,follow">
  <link rel="preload" href="{font_serif}" as="font" type="font/woff2" crossorigin>
  <link rel="preload" href="{font_sans}" as="font" type="font/woff2" crossorigin>
  <link rel="stylesheet" href="{css}">
  {extra_head}
  {jsonld_html}
  <script data-goatcounter="https://joehartmannfinds.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
</head>
<body>
  <a class="skip" href="#main">Skip to content</a>
  <header class="site-header">
    <div class="wrap header-inner">
      <a class="wordmark" href="{home}">{html.escape(cfg['site_name'].rsplit(' ', 1)[0] if ' ' in cfg['site_name'] else cfg['site_name'])}{(' <span>' + html.escape(cfg['site_name'].rsplit(' ', 1)[1]) + '</span>') if ' ' in cfg['site_name'] else ''}</a>
      <nav class="nav" aria-label="Primary">
        <a href="{home}">Latest</a>
        <a href="{nav_guides}">Gift guides</a>
        <a href="{about}">About</a>
        <a href="{disclosure}">Privacy &amp; Disclosure</a>
      </nav>
    </div>
  </header>
  <main id="main">
    {body}
  </main>
  <footer class="site-footer">
    <div class="wrap">
      <div class="footer-grid">
        <div>
          <strong>{site}</strong>
          <p>{html.escape(cfg.get('tagline') or '')}</p>
          {footer_extra['social']}
        </div>
        <div>
          <a href="{home}">Home</a><br>
          <a href="{nav_guides}">Gift guides</a><br>
          <a href="{about}">About</a><br>
          <a href="{disclosure}">Privacy &amp; Disclosure</a>
        </div>
        <div>
          <a href="{feed}">RSS feed</a><br>
          <span class="tiny">Prices are not listed here. Check Amazon for current pricing and availability.</span>
        </div>
      </div>
      {footer_extra['links']}
      <p class="disclosure-foot">{disclosure_txt}</p>
      <p class="tiny">© {year} {site}. Lifestyle photos on this site are mood images, not photos of the products themselves.</p>
    </div>
  </footer>
</body>
</html>
"""



STOPWORDS = set("the and for with from your you that this are not new pack set black white blue pro max mini plus size inch men women mens womens gift ideas idea best".split())


def tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2 and t not in STOPWORDS}


def track_attrs(event: str, label: str) -> str:
    """GoatCounter click-event attributes (count.js binds data-goatcounter-click)."""
    return (f' data-goatcounter-click="{html.escape(event, quote=True)}"'
            f' data-goatcounter-title="{html.escape(label, quote=True)}"')


def pick_related(art: dict, built: list[dict], n: int = 4) -> list[dict]:
    """Related finds by shared product keywords across the whole site, same board as tiebreak.

    Keyed by pin id (not slug) and skips anything that shares this article's slug,
    so the REALINN duplicate-slug pair is never cross-linked to itself.
    """
    base = tokens(art.get("product_name", "") + " " + art.get("niche", "")) | tokens(art.get("title", ""))
    scored = []
    for other in built:
        if other["id"] == art["id"] or other["slug"] == art["slug"]:
            continue
        ot = tokens(other.get("product_name", "") + " " + other.get("niche", "")) | tokens(other.get("title", ""))
        union = base | ot
        score = (len(base & ot) / len(union)) if union else 0.0
        if other["board"] == art["board"]:
            score += 0.12
        scored.append((score, other.get("date_posted") or "", other["id"], other))
    scored.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
    out, seen = [], set()
    for _, _, _, other in scored:
        if other["slug"] in seen:
            continue
        seen.add(other["slug"])
        out.append(other)
        if len(out) == n:
            break
    return out


def card_html(cfg, art) -> str:
    href = bp(cfg, f"/articles/{art['slug']}/")
    board_href = bp(cfg, f"/boards/{art['board_slug']}/")
    img = bp(cfg, f"/images/{art['image_webp']}")
    title = html.escape(art["title"])
    excerpt = html.escape(art["excerpt"][:160].rsplit(" ", 1)[0] + "…" if len(art["excerpt"]) > 160 else art["excerpt"])
    alt = html.escape(art["image_alt"])
    return f"""
    <a class="card" href="{href}">
      <div class="card-img"><img src="{img}" alt="{alt}" width="{art['image_w']}" height="{art['image_h']}" loading="lazy"></div>
      <div class="card-body">
        <div class="card-board">{html.escape(art['board'])}</div>
        <h3>{title}</h3>
        <p>{excerpt}</p>
      </div>
    </a>"""


def cta_block(cfg, art, leading=True) -> str:
    aff = html.escape(art["affiliate_link"], quote=True)
    pin_raw = (art.get("pin_url") or "").strip()
    pin = html.escape(pin_raw, quote=True)
    slug = art["slug"]
    pin_btn = (f'<a class="btn btn-pin" href="{pin}" rel="noopener" target="_blank"'
               f'{track_attrs("pinterest-pin/" + slug, "Save on Pinterest: " + slug)}>Save it on Pinterest</a>'
               if pin_raw.startswith("http") else "")
    board_href = html.escape(bp(cfg, f"/boards/{art['board_slug']}/"), quote=True)
    product = html.escape(art["product_name"])
    board_name = html.escape(art["board"])
    lead = f"<p>Ready to look at current colors, sizes, and pricing for the {product}?</p>" if leading else ""
    return f"""
    {lead}
    <div class="cta-row">
      <a class="btn btn-amazon" href="{aff}" rel="sponsored nofollow noopener" target="_blank"{track_attrs("amazon-bottom/" + slug, "Amazon button (bottom): " + slug)}>Check price on Amazon</a>
      {pin_btn}
      <a class="btn btn-ghost" href="{board_href}">See the {board_name} board</a>
    </div>
    """


def build_article_list(cfg, pins, articles, out_images: Path) -> list[dict]:
    built = []
    missing = []
    for pin in pins:
        pin_id = pin["id"]
        if pin_id not in articles:
            missing.append(pin_id)
            continue
        meta = articles[pin_id]
        title = meta.get("title") or pin.get("title") or pin.get("product_name")
        slug = meta.get("slug") or slugify(pin.get("product_name") or title)
        src_image, used_override = resolve_article_image(pin)
        if not src_image.is_file():
            print(f"WARNING: missing image for {pin_id}: {src_image}", file=sys.stderr)
            continue
        if used_override:
            print(f"Using clean_image_path for {pin_id}: {src_image}")
        # Cache-bust by source mtime + id
        dest = process_image(src_image, out_images / pin_id)
        og = write_og_crop(src_image, out_images / f"{pin_id}-og.jpg")
        excerpt = meta.get("description") or first_paragraph(meta["body"]) or pin.get("description", "").split("\n")[0]
        product = pin.get("product_name") or title
        image_alt = (meta.get("image_alt") or "").strip()
        mood_default = f"{MOOD_ALT_PREFIX}{product}"
        if used_override:
            # New product photos only: replace blank or old mood-template alts.
            # Custom captions already in front matter are left alone. Articles
            # without a clean_image_path keep the existing mood-photo wording.
            if (not image_alt or image_alt == MOOD_ALT_GENERIC
                    or image_alt == mood_default
                    or image_alt.startswith(MOOD_ALT_PREFIX)):
                image_alt = PRODUCT_ALT_TEMPLATE.format(product=product)
        elif not image_alt or image_alt == MOOD_ALT_GENERIC:
            image_alt = mood_default
        published = pin.get("date_posted") or ""
        published_iso = iso_datetime(published) if published else ""
        modified_iso = later_iso(published_iso, file_mtime_iso(meta.get("_path")))
        item = {
            **pin,
            "title": title,
            "slug": slug,
            "body": meta["body"],
            "excerpt": excerpt,
            "image_alt": image_alt,
            "image_webp": dest["webp"],
            "image_jpg": dest["jpg"],
            "image_w": dest["width"],
            "image_h": dest["height"],
            "og_image": og["jpg"],
            "og_w": og["width"],
            "og_h": og["height"],
            "board_slug": board_slug(pin["board"]),
            "faqs": extract_faq(meta["body"]),
            "date_published_iso": published_iso,
            "date_modified_iso": modified_iso,
        }
        built.append(item)
    built.sort(key=lambda a: (a.get("date_posted") or "", a["id"]), reverse=True)
    return built, missing


def cover_for(items: list[dict]) -> dict | None:
    return items[0] if items else None


def tile_html(cfg, href: str, art: dict | None, kicker: str, title: str, blurb: str) -> str:
    img = ""
    if art:
        img = (f'<div class="card-img"><img src="{bp(cfg, "/images/" + art["image_webp"])}" alt="" '
               f'width="{art["image_w"]}" height="{art["image_h"]}" loading="lazy" decoding="async"></div>')
    return f"""
    <a class="card" href="{html.escape(href, quote=True)}">
      {img}
      <div class="card-body">
        <div class="card-board">{html.escape(kicker)}</div>
        <h3>{html.escape(title)}</h3>
        <p>{html.escape(blurb)}</p>
      </div>
    </a>"""


def render_home(cfg, arts, board_tiles, same_as, guides, latest_n: int = 24):
    home_title = cfg.get("home_title") or f"{cfg['site_name']} – Amazon picks from Pinterest boards"
    desc = cfg.get("description") or ""
    guide_tiles = "\n".join(
        tile_html(cfg, bp(cfg, f"/guides/{g['slug']}/"), g.get("_cover"), "Guide", g["h1"], g["blurb"]) for g in guides
    )
    board_cards = "\n".join(
        tile_html(cfg, bp(cfg, f"/boards/{t['slug']}/"), t.get("cover"), "Board", t["name"], t["blurb"]) for t in board_tiles
    )
    cards = "\n".join(card_html(cfg, a) for a in arts[:latest_n])
    body = f"""
    <section class="hero">
      <div class="wrap">
        <p class="kicker">Pinterest-inspired Amazon finds</p>
        <h1>{html.escape(cfg['site_name'])}</h1>
        <p class="lede">{html.escape(cfg.get('tagline') or '')} Start with a gift guide or pick a board. Lifestyle photos set the mood — they are not pictures of the products themselves.</p>
        <p class="disclosure">{html.escape(cfg['disclosure'])}</p>
      </div>
    </section>
    <div class="wrap">
      <div class="section-head"><h2>Gift guides &amp; buying guides</h2><p class="tiny"><a href="{bp(cfg, '/guides/')}">All guides</a></p></div>
      <div class="grid">{guide_tiles}</div>
      <div class="section-head" id="boards"><h2>Browse by board</h2><p class="tiny">{len(arts)} articles across {len(board_tiles)} boards</p></div>
      <div class="grid">{board_cards}</div>
      <div class="section-head"><h2>Latest finds</h2><p class="tiny">Newest {min(latest_n, len(arts))} of {len(arts)}. Every article is also on its board page.</p></div>
      <div class="grid">{cards}</div>
    </div>
    """
    jsonld = {
        "@context": "https://schema.org",
        "@graph": [
            organization_node(cfg, same_as),
            website_node(cfg),
        ],
    }
    return page_shell(
        cfg,
        cfg["site_name"],
        desc,
        "/",
        body,
        og={"type": "website", "title": home_title, "description": desc},
        jsonld=jsonld,
        html_title=home_title,
    )


def render_board(cfg, name, items, url, same_as, meta=None, seeds=None, guide_links=None):
    meta = meta or {}
    seeds = seeds or []
    n = len(items)
    title = meta.get("title") or board_copy(name, items)[0]
    blurb = meta.get("blurb") or ""
    desc_core = (blurb + " ") if blurb else ""
    count_txt = f"{n} pick{'s' if n != 1 else ''}, " if n else ""
    desc = f"{desc_core}{count_txt}each with a short write-up and a link to check the current price on Amazon."[:300]
    lede = meta.get("intro") or board_copy(name, items)[2]
    board_path = f"/boards/{board_slug(name)}/"
    crumbs = crumbs_html(cfg, [("Home", "/"), (name, None)])
    cards = "\n".join(card_html(cfg, a) for a in items)
    seed_html = ""
    if seeds:
        seed_cards = "\n".join(card_html(cfg, a) for a in seeds)
        seed_html = f"""
      <div class="section-head"><h2>{'More ideas while this board fills up' if items else 'Ideas to start with'}</h2></div>
      <div class="grid">{seed_cards}</div>"""
    guides_html = ""
    if guide_links:
        guides_html = '<p class="board-guides">Read the guide: ' + " · ".join(
            f'<a href="{bp(cfg, "/guides/" + g["slug"] + "/")}">{html.escape(g["h1"])}</a>' for g in guide_links) + "</p>"
    pin_btn = ""
    if url:
        pin_btn = (f'<div class="cta-row"><a class="btn btn-pin" href="{html.escape(url, quote=True)}" rel="noopener" target="_blank"'
                   f'{track_attrs("pinterest-board/" + board_slug(name), "Open Pinterest board: " + name)}>Open the {html.escape(name)} board on Pinterest</a></div>')
    body = f"""
    <div class="wrap article-hero">{crumbs}</div>
    <section class="hero">
      <div class="wrap">
        <p class="kicker">Board</p>
        <h1>{html.escape(name)}</h1>
        <p class="lede">{html.escape(lede)}</p>
        <p class="disclosure">{html.escape(cfg['disclosure'])}</p>
        {guides_html}
        {pin_btn}
      </div>
    </section>
    <div class="wrap">
      <div class="grid">{cards}</div>{seed_html}
    </div>
    """
    all_items = items + seeds
    item_list = {
        "@type": "ItemList",
        "numberOfItems": len(all_items),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i,
                "url": abs_url(cfg, f"/articles/{art['slug']}/"),
                "name": art["title"],
            }
            for i, art in enumerate(all_items, start=1)
        ],
    }
    jsonld = {
        "@context": "https://schema.org",
        "@graph": [
            organization_node(cfg, same_as),
            {
                "@type": "CollectionPage",
                "name": title,
                "description": desc,
                "url": abs_url(cfg, board_path),
                "isPartOf": {"@id": site_id(cfg)},
                "breadcrumb": breadcrumb_list(cfg, [("Home", "/"), (name, board_path)]),
                "mainEntity": item_list,
            },
        ],
    }
    return page_shell(
        cfg,
        title,
        desc,
        board_path,
        body,
        og={"type": "website", "title": title, "description": desc},
        jsonld=jsonld,
    )


def guide_item_html(cfg, art, guide_slug: str) -> str:
    href = bp(cfg, f"/articles/{art['slug']}/")
    img = bp(cfg, f"/images/{art['image_webp']}")
    aff = html.escape(art["affiliate_link"], quote=True)
    excerpt = art["excerpt"]
    excerpt = html.escape(excerpt[:150].rsplit(" ", 1)[0] + "…" if len(excerpt) > 150 else excerpt)
    return f"""
    <div class="card gcard">
      <a class="gcard-link" href="{href}">
        <div class="card-img"><img src="{img}" alt="{html.escape(art['image_alt'])}" width="{art['image_w']}" height="{art['image_h']}" loading="lazy" decoding="async"></div>
        <div class="card-body">
          <div class="card-board">{html.escape(art['board'])}</div>
          <h3>{html.escape(art['title'])}</h3>
          <p>{excerpt}</p>
        </div>
      </a>
      <div class="gcard-cta"><a class="btn btn-amazon btn-sm" href="{aff}" rel="sponsored nofollow noopener" target="_blank"{track_attrs("amazon-guide/" + guide_slug + "/" + art["slug"], "Amazon button (guide " + guide_slug + "): " + art["slug"])}>Check price on Amazon</a></div>
    </div>"""


def render_guide(cfg, g, price_faq, same_as, other_guides, board_link):
    path = f"/guides/{g['slug']}/"
    crumbs = crumbs_html(cfg, [("Home", "/"), ("Guides", "/guides/"), (g["h1"], None)])
    secs = []
    entries = []
    pos = 0
    for sec in g["_sections"]:
        if not sec["arts"]:
            continue
        cards = "\n".join(guide_item_html(cfg, a, g["slug"]) for a in sec["arts"])
        secs.append(f"""
      <section class="guide-section">
        <h2>{html.escape(sec['heading'])}</h2>
        <p class="guide-intro">{html.escape(sec['intro'])}</p>
        <div class="grid">{cards}</div>
      </section>""")
        for a in sec["arts"]:
            pos += 1
            entries.append({"@type": "ListItem", "position": pos, "url": abs_url(cfg, f"/articles/{a['slug']}/"), "name": a["title"]})
    faqs = list(price_faq) + [tuple(x) for x in g.get("extra_faq", [])]
    faq_html = "".join(f"<details><summary>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>" for q, a in faqs)
    note = f'<p class="guide-note">{html.escape(g["note"])}</p>' if g.get("note") else ""
    more = " · ".join(f'<a href="{bp(cfg, "/guides/" + o["slug"] + "/")}">{html.escape(o["h1"])}</a>' for o in other_guides if o["slug"] != g["slug"])
    board_html = ""
    if board_link:
        board_html = f'<p class="board-guides">Matching board: <a href="{bp(cfg, "/boards/" + board_link[1] + "/")}">{html.escape(board_link[0])}</a></p>'
    body = f"""
    <div class="wrap article-hero">{crumbs}</div>
    <section class="hero">
      <div class="wrap">
        <p class="kicker">Guide</p>
        <h1>{html.escape(g['h1'])}</h1>
        <p class="lede">{html.escape(g['lede'])}</p>
        <p class="disclosure">{html.escape(cfg['disclosure'])}</p>
        {note}
        {board_html}
      </div>
    </section>
    <div class="wrap">{''.join(secs)}
      <section class="guide-section">
        <h2>Good to know</h2>
        <div class="prose faq">{faq_html}</div>
      </section>
      <p class="board-guides">More guides: {more}</p>
    </div>
    """
    jsonld = {
        "@context": "https://schema.org",
        "@graph": [
            organization_node(cfg, same_as),
            {
                "@type": "CollectionPage",
                "name": g["title"],
                "description": g["desc"],
                "url": abs_url(cfg, path),
                "isPartOf": {"@id": site_id(cfg)},
                "breadcrumb": breadcrumb_list(cfg, [("Home", "/"), ("Guides", "/guides/"), (g["h1"], path)]),
                "mainEntity": {"@type": "ItemList", "numberOfItems": len(entries), "itemListElement": entries},
            },
            {"@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]},
        ],
    }
    cover = g.get("_cover")
    og = {"type": "website", "title": g["title"], "description": g["desc"]}
    if cover:
        og.update({"image": abs_url(cfg, f"/images/{cover['og_image']}"), "width": cover["og_w"], "height": cover["og_h"]})
    return page_shell(cfg, g["title"], g["desc"], path, body, og=og, jsonld=jsonld)


def render_guides_index(cfg, guides, same_as):
    crumbs = crumbs_html(cfg, [("Home", "/"), ("Guides", None)])
    tiles = "\n".join(tile_html(cfg, bp(cfg, f"/guides/{g['slug']}/"), g.get("_cover"), "Guide", g["h1"], g["blurb"]) for g in guides)
    desc = "Gift guides and buying guides from Joe Hartmann Finds: gifts for him, gifts under $25 and $50, desk setup, game night, Valentine's Day, headphones, and sim racing."
    body = f"""
    <div class="wrap article-hero">{crumbs}</div>
    <section class="hero">
      <div class="wrap">
        <p class="kicker">Guides</p>
        <h1>Gift guides &amp; buying guides</h1>
        <p class="lede">Hand-picked groups of the finds on this site. Each guide links to the full write-up and to the Amazon listing, where you can check the current price.</p>
        <p class="disclosure">{html.escape(cfg['disclosure'])}</p>
      </div>
    </section>
    <div class="wrap"><div class="grid">{tiles}</div></div>
    """
    jsonld = {"@context": "https://schema.org", "@graph": [
        organization_node(cfg, same_as),
        {"@type": "CollectionPage", "name": "Gift guides & buying guides", "description": desc,
         "url": abs_url(cfg, "/guides/"), "isPartOf": {"@id": site_id(cfg)},
         "breadcrumb": breadcrumb_list(cfg, [("Home", "/"), ("Guides", "/guides/")])}]}
    return page_shell(cfg, "Gift guides & buying guides", desc, "/guides/", body,
                      og={"type": "website", "title": "Gift guides & buying guides", "description": desc}, jsonld=jsonld)


def render_article(cfg, art, related, same_as):
    body_html = md_to_html(art["body"])
    # Layout: head (title, disclosure, top Amazon button) / photo / prose. On phones the
    # head comes first, so the disclosure and Amazon button sit above the photo.
    prose = body_html + cta_block(cfg, art, leading=True)
    aff_top = html.escape(art["affiliate_link"], quote=True)
    top_cta = (f'<div class="cta-row cta-top"><a class="btn btn-amazon" href="{aff_top}" '
               f'rel="sponsored nofollow noopener" target="_blank"'
               f'{track_attrs("amazon-top/" + art["slug"], "Amazon button (top): " + art["slug"])}>Check price on Amazon</a></div>')
    img = bp(cfg, f"/images/{art['image_webp']}")
    og_img = abs_url(cfg, f"/images/{art['og_image']}")
    board_href = bp(cfg, f"/boards/{art['board_slug']}/")
    article_path = f"/articles/{art['slug']}/"
    published = art.get("date_posted") or ""
    published_iso = art.get("date_published_iso") or iso_datetime(published)
    modified_iso = art.get("date_modified_iso") or published_iso
    display_date = published
    caption = html.escape(art["image_alt"])
    crumbs = crumbs_html(cfg, [("Home", "/"), (art["board"], f"/boards/{art['board_slug']}/"), (art["title"], None)])
    related_html = ""
    if related:
        cards = "\n".join(card_html(cfg, a) for a in related)
        related_html = f"""
    <section class="wrap related" aria-labelledby="related-heading">
      <div class="section-head">
        <h2 id="related-heading">More finds like this</h2>
        <p class="tiny"><a href="{board_href}">See the full {html.escape(art['board'])} board</a></p>
      </div>
      <div class="grid">{cards}</div>
    </section>
    """
    guides_html = art.get("_guides_html", "")
    body = f"""
    <div class="wrap article-hero">{crumbs}</div>
    <article class="wrap article-layout">
      <div class="article-head">
        <p class="kicker">{html.escape(art['board'])}</p>
        <h1>{html.escape(art['title'])}</h1>
        <p class="article-meta">{html.escape(art['product_name'])} · Posted {html.escape(display_date)}</p>
        <p class="disclosure">{html.escape(cfg['disclosure'])}</p>
        {top_cta}
      </div>
      <figure class="article-photo">
        <img src="{img}" alt="{caption}" width="{art['image_w']}" height="{art['image_h']}">
        <figcaption class="caption">{caption}</figcaption>
      </figure>
      <div class="article-body">
        <div class="prose faq">{prose}</div>
        {guides_html}
      </div>
    </article>
    {related_html}
    """
    article_node = {
        "@type": "Article",
        "headline": art["title"],
        "description": art["excerpt"],
        "datePublished": published_iso,
        "dateModified": modified_iso,
        "mainEntityOfPage": abs_url(cfg, article_path),
        "image": [og_img],
        "author": {
            "@type": "Organization",
            "name": cfg["site_name"],
            "url": abs_url(cfg, "/about/"),
        },
        "publisher": {"@id": org_id(cfg)},
        "articleSection": art["board"],
        "about": {"@type": "Product", "name": art["product_name"], "sku": art.get("asin")},
    }
    graph = [
        organization_node(cfg, same_as),
        article_node,
        breadcrumb_list(cfg, [
            ("Home", "/"),
            (art["board"], f"/boards/{art['board_slug']}/"),
            (art["title"], article_path),
        ]),
    ]
    if art["faqs"]:
        graph.append({
            "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": strip_md(q), "acceptedAnswer": {"@type": "Answer", "text": strip_md(a)}}
                for q, a in art["faqs"]
            ],
        })
    jsonld = {"@context": "https://schema.org", "@graph": graph}
    preload = f'<link rel="preload" as="image" href="{html.escape(img)}" type="image/webp">'
    return page_shell(
        cfg,
        art["title"],
        art["excerpt"][:300],
        article_path,
        body,
        og={
            "type": "article",
            "title": art["title"],
            "description": art["excerpt"][:200],
            "image": og_img,
            "width": art["og_w"],
            "height": art["og_h"],
            "published_time": published_iso,
            "modified_time": modified_iso,
            "section": art["board"],
        },
        jsonld=jsonld,
        extra_head=preload,
    )


def render_about(cfg, count, boards, same_as):
    board_list = ", ".join(html.escape(n) for n, _ in boards) or "new boards as they appear"
    crumbs = crumbs_html(cfg, [("Home", "/"), ("About", None)])
    body = f"""
    <div class="wrap page">
      {crumbs}
      <p class="kicker">About</p>
      <h1>Why {html.escape(cfg['site_name'])} exists</h1>
      <p>{html.escape(cfg['site_name'])} is a simple storefront for Amazon finds that first showed up as Pinterest pins. Each pin gets its own article: who the item is for, the features listed for that product, ideas for wearing or using it, and a clear path to check the current price on Amazon or save the pin.</p>
      <p>The collection is meant to grow. New articles are added as new pins are published, across boards such as {board_list}.</p>
      <h2>About the photos</h2>
      <p>The images on this site are lifestyle or mood photos. They are <strong>not</strong> photographs of the exact products in the articles. Use them for vibe and styling inspiration, and rely on the Amazon listing for official product photos, colors, and sizing.</p>
      <h2>About the links</h2>
      <p>{html.escape(cfg['disclosure'])} When you buy through an Amazon link on this site, we may earn a commission, at no extra cost to you. We do not show static prices because Amazon prices and availability change.</p>
      <p>There {('are ' + str(count) + ' articles') if count != 1 else 'is 1 article'} on the site right now. Start with the <a href="{bp(cfg,'/')}">latest finds</a>, or read the <a href="{bp(cfg,'/disclosure/')}">Privacy &amp; Disclosure</a> page for the full affiliate and privacy notes.</p>
    </div>
    """
    jsonld = {
        "@context": "https://schema.org",
        "@graph": [
            organization_node(cfg, same_as),
            {
                "@type": "AboutPage",
                "name": f"About {cfg['site_name']}",
                "url": abs_url(cfg, "/about/"),
                "isPartOf": {"@id": site_id(cfg)},
                "breadcrumb": breadcrumb_list(cfg, [("Home", "/"), ("About", "/about/")]),
            },
        ],
    }
    return page_shell(
        cfg,
        "About",
        f"About {cfg['site_name']}, a Pinterest-inspired Amazon finds storefront.",
        "/about/",
        body,
        jsonld=jsonld,
    )


def render_disclosure(cfg, same_as):
    crumbs = crumbs_html(cfg, [("Home", "/"), ("Privacy & Disclosure", None)])
    body = f"""
    <div class="wrap page">
      {crumbs}
      <p class="kicker">Legal</p>
      <h1>Privacy &amp; Disclosure</h1>
      <h2>Amazon Associates disclosure</h2>
      <p class="disclosure">{html.escape(cfg['disclosure'])}</p>
      <p>{html.escape(cfg['site_name'])} is a participant in the Amazon Services LLC Associates Program, an affiliate advertising program designed to provide a means for sites to earn advertising fees by advertising and linking to Amazon.com and related sites. Amazon and the Amazon logo are trademarks of Amazon.com, Inc. or its affiliates.</p>
      <p>Links to Amazon on this site use the Associates tag <code>{html.escape(cfg['associates_tag'])}</code> and are marked with <code>rel="sponsored nofollow noopener"</code>. If you click a link and later buy something, we may earn a commission, at no additional cost to you. We do not list prices on this site because they change. Always confirm price, shipping, colors, sizing, and return terms on Amazon before you buy.</p>
      <h2>Pinterest</h2>
      <p>Articles also link to the public Pinterest pin and board that inspired them. Those links go to Pinterest and are subject to Pinterest’s own terms and privacy policy. This site is not affiliated with Pinterest, Inc.</p>
      <h2>Photos</h2>
      <p>Lifestyle images used on article pages are mood and styling photos. They are not photographs of the products being discussed. Product appearance, color, and details should be confirmed on the Amazon listing.</p>
      <h2>Privacy</h2>
      <p>This is a static website. We do not run a member account system, and we do not ask you to submit a name, email address, or payment details on this site. We use GoatCounter, a privacy-friendly analytics service, to count page views. It does not use cookies or collect personal data, and it does not track you across other websites. If you follow a link to Amazon, Pinterest, or another third-party site, that site may collect data under its own privacy policy. If this site is later served through a host or CDN that logs basic request data (such as IP address and browser type), those logs are controlled by the host, not stored in this project.</p>
      <p>If a future version of the site adds a newsletter, comments, or other forms, this page will be updated to describe what is collected and why.</p>
      <h2>Accuracy</h2>
      <p>Product features in the articles are based on publicly listed product information at the time of writing. Listings can change. We do not invent specifications, ratings, reviews, or testimonials, and we do not guarantee that a product will meet your needs. Check the live Amazon page for the latest details.</p>
    </div>
    """
    jsonld = {
        "@context": "https://schema.org",
        "@graph": [
            organization_node(cfg, same_as),
            {
                "@type": "WebPage",
                "name": "Privacy & Disclosure",
                "url": abs_url(cfg, "/disclosure/"),
                "isPartOf": {"@id": site_id(cfg)},
                "breadcrumb": breadcrumb_list(cfg, [("Home", "/"), ("Privacy & Disclosure", "/disclosure/")]),
            },
        ],
    }
    return page_shell(
        cfg,
        "Privacy & Disclosure",
        f"Amazon Associates disclosure and privacy notes for {cfg['site_name']}.",
        "/disclosure/",
        body,
        jsonld=jsonld,
    )


def write_robots(cfg, dest: Path):
    sitemap = abs_url(cfg, "/sitemap.xml")
    dest.write_text(f"User-agent: *\nAllow: /\nSitemap: {sitemap}\n", encoding="utf-8")


def lastmod_day(value: str) -> str:
    """Reduce an ISO datetime or YYYY-MM-DD value to a sitemap lastmod date."""
    if not value:
        return ""
    return value[:10]


def write_sitemap(cfg, arts, dest: Path, extra_urls=None):
    latest = ""
    board_latest = {}
    for a in arts:
        day = lastmod_day(a.get("date_modified_iso") or a.get("date_published_iso") or a.get("date_posted") or "")
        if day and day > latest:
            latest = day
        slug = a["board_slug"]
        if day and day > board_latest.get(slug, ""):
            board_latest[slug] = day
    urls = [
        ("/", "weekly", "1.0", latest),
        ("/about/", "monthly", "0.5", latest),
        ("/disclosure/", "monthly", "0.4", latest),
    ]
    seen_boards = set()
    for a in arts:
        if a["board_slug"] not in seen_boards:
            urls.append((f"/boards/{a['board_slug']}/", "weekly", "0.7", board_latest.get(a["board_slug"], latest)))
            seen_boards.add(a["board_slug"])
        art_day = lastmod_day(a.get("date_modified_iso") or a.get("date_published_iso") or a.get("date_posted") or latest)
        urls.append((f"/articles/{a['slug']}/", "monthly", "0.8", art_day))
    have = {u[0] for u in urls}
    for u in (extra_urls or []):
        path, freq, pri, lastmod = u
        if path not in have:
            urls.append((path, freq, pri or "0.7", lastmod or latest))
            have.add(path)
    chunks = []
    for path, freq, pri, lastmod in urls:
        lastmod_xml = f"<lastmod>{html.escape(lastmod)}</lastmod>" if lastmod else ""
        chunks.append(
            f"  <url><loc>{html.escape(abs_url(cfg, path))}</loc>"
            f"<changefreq>{freq}</changefreq><priority>{pri}</priority>"
            f"{lastmod_xml}</url>"
        )
    dest.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(chunks)
        + "\n</urlset>\n",
        encoding="utf-8",
    )


def write_rss(cfg, arts, dest: Path):
    items = []
    for a in arts[:50]:
        link = abs_url(cfg, f"/articles/{a['slug']}/")
        pub = a.get("date_posted") or date.today().isoformat()
        # midnight UTC of the posted date
        try:
            dt = datetime.strptime(pub, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            rfc = dt.strftime("%a, %d %b %Y %H:%M:%S %z")
        except ValueError:
            rfc = pub
        items.append(
            f"""  <item>
    <title>{html.escape(a['title'])}</title>
    <link>{html.escape(link)}</link>
    <guid>{html.escape(link)}</guid>
    <pubDate>{rfc}</pubDate>
    <description>{html.escape(a['excerpt'])}</description>
  </item>"""
        )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
<channel>
  <title>{html.escape(cfg['site_name'])}</title>
  <link>{html.escape(abs_url(cfg, '/'))}</link>
  <description>{html.escape(cfg.get('description') or cfg.get('tagline') or '')}</description>
  <language>en-us</language>
{chr(10).join(items)}
</channel>
</rss>
"""
    dest.write_text(xml, encoding="utf-8")


def write_favicon(dest: Path, name: str):
    letter = html.escape((name or "J")[0].upper())
    dest.write_text(
        f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#b44528"/>
  <text x="32" y="44" text-anchor="middle" font-size="36" font-family="Georgia, serif" fill="#fffcf7">{letter}</text>
</svg>
""",
        encoding="utf-8",
    )


def write_lettermark_png(dest: Path, name: str, size: int):
    """Raster of the same lettermark used for the SVG favicon."""
    from PIL import ImageDraw, ImageFont

    dest.parent.mkdir(parents=True, exist_ok=True)
    letter = (name or "J")[0].upper()
    im = Image.new("RGB", (size, size), "#b44528")
    draw = ImageDraw.Draw(im)
    # Prefer a serif-like face if the box has one; otherwise the default bitmap font.
    font = None
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf",
    ):
        if Path(path).is_file():
            font = ImageFont.truetype(path, size=int(size * 0.58))
            break
    if font is None:
        font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), letter, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (size - tw) / 2 - bbox[0]
    y = (size - th) / 2 - bbox[1]
    draw.text((x, y), letter, font=font, fill="#fffcf7")
    im.save(dest, "PNG", optimize=True)


def write_indexnow_key(cfg: dict, dest_dir: Path):
    key = (cfg.get("indexnow_key") or "").strip()
    if not key:
        return
    if not re.fullmatch(r"[A-Za-z0-9-]{8,128}", key):
        print(f"WARNING: ignoring invalid indexnow_key", flush=True)
        return
    (dest_dir / f"{key}.txt").write_text(key + "\n", encoding="utf-8")


def main() -> int:
    cfg = load_config()
    pins_path = Path(cfg["pins_json"])
    if not pins_path.is_file():
        print(f"ERROR: pins.json not found at {pins_path}", file=sys.stderr)
        return 1
    content_dir = ROOT / cfg.get("content_dir", "content")
    out = ROOT / cfg.get("output_dir", "docs")
    out_images = out / "images"
    out_css = out / "css"
    out.mkdir(parents=True, exist_ok=True)
    out_images.mkdir(parents=True, exist_ok=True)
    out_css.mkdir(parents=True, exist_ok=True)

    shutil.copy2(ROOT / "static" / "css" / "style.css", out_css / "style.css")
    write_favicon(out / "favicon.svg", cfg["site_name"])
    write_lettermark_png(out / "favicon-48.png", cfg["site_name"], 48)
    write_lettermark_png(out / "favicon-192.png", cfg["site_name"], 192)
    write_lettermark_png(out_images / "logo.png", cfg["site_name"], 512)
    og_src = ROOT / "static" / "img" / "og-default.jpg"
    if og_src.is_file():
        shutil.copy2(og_src, out_images / "og-default.jpg")
        write_og_crop(og_src, out_images / "og-default-wide.jpg")
    write_indexnow_key(cfg, out)
    gv = (cfg.get("google_verification_file") or "").strip()
    if re.fullmatch(r"google[a-f0-9]{8,}\.html", gv):
        (out / gv).write_text(f"google-site-verification: {gv}\n", encoding="utf-8")

    pins = load_pins(pins_path)
    articles = load_articles(content_dir)
    built, missing = build_article_list(cfg, pins, articles, out_images)

    if missing:
        print(f"NOTE: {len(missing)} pin(s) have no content file yet: {', '.join(missing)}")
        print("Write content/<id>.md for each, then rerun generate.py. See README.md.")

    profile = pinterest_profile_url(cfg, built or pins)
    same_as = [profile] if profile else []
    for url in (cfg.get("socials") or {}).values():
        if url not in same_as:
            same_as.append(url)

    boards_cfg, guides_cfg = load_site_data(cfg)
    board_meta = boards_cfg.get("boards", {})
    new_boards = boards_cfg.get("new_boards", [])
    canon = {board_slug(nb["name"]): nb["name"] for nb in new_boards}
    for a in built:  # tolerate apostrophe/spacing variants of the new board names
        if a["board_slug"] in canon:
            a["board"] = canon[a["board_slug"]]

    boards_map = defaultdict(list)
    for a in built:
        boards_map[a["board"]].append(a)
    boards = sorted(boards_map.items(), key=lambda kv: kv[0].lower())

    # Guides: resolve curated pin ids to built articles
    by_id = {a["id"]: a for a in built}
    guides = []
    for g0 in guides_cfg.get("guides", []):
        g = dict(g0)
        secs = []
        for sec in g["sections"]:
            arts_ = []
            for pid in sec["picks"]:
                if pid in by_id:
                    arts_.append(by_id[pid])
                else:
                    print(f"WARNING: guide {g['slug']} references unknown/unbuilt pin {pid}", file=sys.stderr)
            secs.append({**sec, "arts": arts_})
        g["_sections"] = secs
        flat = [a for sec in secs for a in sec["arts"]]
        g["_flat"] = flat
        g["_cover"] = flat[0] if flat else None
        g["blurb"] = re.split(r"(?<=[.!?]) ", g["lede"])[0]
        guides.append(g)
    guides_by_slug = {g["slug"]: g for g in guides}
    price_faq = [tuple(x) for x in guides_cfg.get("price_faq", [])]
    for a in built:
        feat = [g for g in guides if any(x["id"] == a["id"] for x in g["_flat"])]
        a["_guides_html"] = ""
        if feat:
            links = " · ".join(f'<a href="{bp(cfg, "/guides/" + g["slug"] + "/")}">{html.escape(g["h1"])}</a>' for g in feat)
            a["_guides_html"] = f'<p class="featured-in"><strong>Featured in:</strong> {links}</p>'

    # Board list (new boards first, then the rest) for footer + homepage
    new_slugs = [board_slug(nb["name"]) for nb in new_boards]
    ordered = [(nb["name"], board_slug(nb["name"])) for nb in new_boards]
    ordered += [(name, board_slug(name)) for name, _ in boards if board_slug(name) not in new_slugs]
    SITE_CTX["guides"] = guides
    SITE_CTX["boards"] = ordered

    board_tiles = []
    for name, slug in ordered:
        nb = next((x for x in new_boards if board_slug(x["name"]) == slug), None)
        meta = nb or board_meta.get(name, {})
        items = boards_map.get(name, [])
        cover = items[0] if items else None
        if not cover and nb:
            gl = [guides_by_slug[x] for x in nb.get("guides", []) if x in guides_by_slug]
            cover = next((g["_cover"] for g in gl if g.get("_cover")), None)
        board_tiles.append({"name": name, "slug": slug, "cover": cover, "blurb": meta.get("blurb", "")})

    # Home
    (out / "index.html").write_text(render_home(cfg, built, board_tiles, same_as, guides), encoding="utf-8")

    # About + disclosure
    about_dir = out / "about"
    about_dir.mkdir(exist_ok=True)
    (about_dir / "index.html").write_text(render_about(cfg, len(built), boards, same_as), encoding="utf-8")
    disc_dir = out / "disclosure"
    disc_dir.mkdir(exist_ok=True)
    (disc_dir / "index.html").write_text(render_disclosure(cfg, same_as), encoding="utf-8")

    # Boards (existing boards, then new boards that may have no pins yet)
    seed_until = int(boards_cfg.get("seed_until_native", 8))
    seed_max = int(boards_cfg.get("seed_max", 12))
    extra_urls = []
    for name, slug in ordered:
        nb = next((x for x in new_boards if board_slug(x["name"]) == slug), None)
        items = boards_map.get(name, [])
        meta = dict(nb) if nb else board_meta.get(name, {})
        url = items[0]["board_url"] if items and items[0].get("board_url") else (nb or {}).get("board_url", "")
        seeds = []
        if nb and len(items) < seed_until:
            have = {a["id"] for a in items}
            lists = [[a for a in guides_by_slug[x]["_flat"]] for x in nb.get("guides", []) if x in guides_by_slug]
            i = 0
            while len(seeds) < seed_max and any(i < len(l) for l in lists):
                for l in lists:
                    if i < len(l) and l[i]["id"] not in have and len(seeds) < seed_max:
                        seeds.append(l[i]); have.add(l[i]["id"])
                i += 1
        glinks = [g for g in guides if g.get("board") and board_slug(g["board"]) == slug]
        bdir = out / "boards" / slug
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "index.html").write_text(
            render_board(cfg, name, items, url, same_as, meta=meta, seeds=seeds, guide_links=glinks), encoding="utf-8")
        extra_urls.append((f"/boards/{slug}/", "weekly", "0.7", date.today().isoformat()))

    # Guides
    gdir = out / "guides"
    gdir.mkdir(exist_ok=True)
    (gdir / "index.html").write_text(render_guides_index(cfg, guides, same_as), encoding="utf-8")
    extra_urls.append(("/guides/", "weekly", "0.8", date.today().isoformat()))
    for g in guides:
        board_link = (g["board"], board_slug(g["board"])) if g.get("board") else None
        d = gdir / g["slug"]
        d.mkdir(exist_ok=True)
        (d / "index.html").write_text(render_guide(cfg, g, price_faq, same_as, guides, board_link), encoding="utf-8")
        extra_urls.append((f"/guides/{g['slug']}/", "weekly", "0.8", date.today().isoformat()))

    # Fonts (self-hosted)
    fonts_src = ROOT / "static" / "fonts"
    if fonts_src.is_dir():
        shutil.copytree(fonts_src, out / "fonts", dirs_exist_ok=True)

    # Articles
    # Clean removed slugs? Keep it simple: write current ones; leftover old pages can remain.
    slug_seen: dict[str, str] = {}
    for art in built:
        if art["slug"] in slug_seen:
            print(f"NOTE: duplicate slug {art['slug']} ({slug_seen[art['slug']]} and {art['id']}); later write wins", file=sys.stderr)
        slug_seen[art["slug"]] = art["id"]
        related = pick_related(art, built)
        adir = out / "articles" / art["slug"]
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "index.html").write_text(render_article(cfg, art, related, same_as), encoding="utf-8")

    write_robots(cfg, out / "robots.txt")
    write_sitemap(cfg, built, out / "sitemap.xml", extra_urls)
    write_rss(cfg, built, out / "feed.xml")

    # A tiny .nojekyll so GitHub Pages does not run Jekyll on docs/
    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "CNAME").write_text("joehartmann.com\n", encoding="utf-8")


    print(f"Built {len(built)} article(s), {len(boards)} board page(s) → {out}")
    if missing:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
