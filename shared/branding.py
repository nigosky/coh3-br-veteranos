"""Rodapé visual unificado com a logo e o endereço oficial discordveteranos.com.br."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from shared.paths import SHARED_ASSETS_DIR

SITE_LOGO_PATH = SHARED_ASSETS_DIR / "discord_veteranos_site_logo.png"
SITE_DOMAIN_TEXT = "discordveteranos.com.br"
SITE_TAGLINE_TEXT = "Rankings & Estatísticas  •  "

FOOTER_HEIGHT = 36
FOOTER_BG = (11, 14, 20)
FOOTER_BORDER = (43, 49, 60)
DOMAIN_COLOR = (234, 179, 8)
TAGLINE_COLOR = (139, 148, 158)

_LOGO_CACHE: dict[int, Image.Image | None] = {}
_FONT_CACHE: dict[tuple[bool, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (bold, size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    candidates = (
        (
            "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Bold.ttf",
            "/usr/share/fonts/truetype/roboto/Roboto-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        )
        if bold
        else (
            "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Regular.ttf",
            "/usr/share/fonts/truetype/roboto/Roboto-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        )
    )
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont = ImageFont.load_default()
    for path in candidates:
        if Path(path).is_file():
            try:
                font = ImageFont.truetype(path, size)
                break
            except Exception:
                continue
    _FONT_CACHE[key] = font
    return font


def _load_site_logo(target_h: int = 22) -> Image.Image | None:
    if target_h in _LOGO_CACHE:
        return _LOGO_CACHE[target_h]
    if not SITE_LOGO_PATH.is_file() or SITE_LOGO_PATH.is_symlink():
        _LOGO_CACHE[target_h] = None
        return None
    try:
        if SITE_LOGO_PATH.stat().st_size > 524_288:
            _LOGO_CACHE[target_h] = None
            return None
        with Image.open(SITE_LOGO_PATH, formats=["PNG"]) as raw:
            im = raw.convert("RGBA")
        # Se a logo tiver fundo branco opaco, remove suavemente para integrar no rodapé escuro
        px = im.load()
        w, h = im.size
        if px is not None and w > 4 and h > 4:
            corners = (px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1])
            opaque_white_corners = sum(
                1 for r, g, b, a in corners if a > 220 and r > 235 and g > 235 and b > 235
            )
            if opaque_white_corners >= 3:
                for y in range(h):
                    for x in range(w):
                        r, g, b, a = px[x, y]
                        if a == 0:
                            continue
                        min_ch = min(r, g, b)
                        if min_ch >= 242:
                            px[x, y] = (r, g, b, 0)
                        elif min_ch >= 200 and abs(r - g) < 16 and abs(g - b) < 16:
                            new_a = int(a * max(0.0, (242 - min_ch) / 42.0))
                            px[x, y] = (r, g, b, new_a)
        bbox = im.getbbox()
        if bbox:
            im = im.crop(bbox)
        new_h = max(12, int(target_h))
        new_w = max(12, int(round(im.width * (new_h / max(1, im.height)))))
        im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
        _LOGO_CACHE[target_h] = im
        return im
    except Exception:
        _LOGO_CACHE[target_h] = None
        return None


def append_portal_footer_image(img: Image.Image) -> Image.Image:
    """Anexa um rodapé discreto de 36px com a logo do site e `discordveteranos.com.br`."""
    try:
        base = img.convert("RGB")
        w, h = base.size
        if w < 120 or h < 40:
            return base

        out = Image.new("RGB", (w, h + FOOTER_HEIGHT), FOOTER_BG)
        out.paste(base, (0, 0))
        draw = ImageDraw.Draw(out)

        # Linha divisória sutil no topo do rodapé
        draw.line([(0, h), (w, h)], fill=FOOTER_BORDER, width=1)

        pad_x = 14
        logo = _load_site_logo(target_h=22)
        if logo is not None:
            ly = h + (FOOTER_HEIGHT - logo.height) // 2 + 1
            out.paste(logo, (pad_x, ly), logo)

        font_domain = _load_font(13, bold=True)
        font_tag = _load_font(12, bold=False)

        dom_bbox = draw.textbbox((0, 0), SITE_DOMAIN_TEXT, font=font_domain)
        dom_w = dom_bbox[2] - dom_bbox[0]
        dom_h = dom_bbox[3] - dom_bbox[1]
        dom_x = max(pad_x, w - pad_x - dom_w)
        dom_y = h + (FOOTER_HEIGHT - dom_h) // 2 - dom_bbox[1] + 1

        if w >= 680:
            tag_bbox = draw.textbbox((0, 0), SITE_TAGLINE_TEXT, font=font_tag)
            tag_w = tag_bbox[2] - tag_bbox[0]
            tag_h = tag_bbox[3] - tag_bbox[1]
            tag_x = dom_x - tag_w
            logo_right = (pad_x + logo.width + 16) if logo is not None else pad_x
            if tag_x > logo_right:
                tag_y = h + (FOOTER_HEIGHT - tag_h) // 2 - tag_bbox[1] + 1
                draw.text((tag_x, tag_y), SITE_TAGLINE_TEXT, fill=TAGLINE_COLOR, font=font_tag)

        draw.text((dom_x, dom_y), SITE_DOMAIN_TEXT, fill=DOMAIN_COLOR, font=font_domain)
        return out
    except Exception:
        return img.convert("RGB")
