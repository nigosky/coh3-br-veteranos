"""Rodapé visual unificado em alta definição com a patente e o endereço oficial discordveteranos.com.br."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from shared.paths import VETERANOS_BADGE_PATH

SITE_DOMAIN_TEXT = "discordveteranos.com.br"
SITE_TAGLINE_TEXT = "Rankings & Estatísticas  •  "

FOOTER_HEIGHT = 36
FOOTER_BG = (11, 14, 20)
FOOTER_BORDER = (43, 49, 60)
WORDMARK_TOP_COLOR = (148, 163, 184)
WORDMARK_BOTTOM_COLOR = (234, 179, 8)
DOMAIN_COLOR = (234, 179, 8)
TAGLINE_COLOR = (139, 148, 158)

_BADGE_CACHE: dict[int, Image.Image | None] = {}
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


def _load_crisp_badge(target_h: int = 24) -> Image.Image | None:
    if target_h in _BADGE_CACHE:
        return _BADGE_CACHE[target_h]
    if not VETERANOS_BADGE_PATH.is_file() or VETERANOS_BADGE_PATH.is_symlink():
        _BADGE_CACHE[target_h] = None
        return None
    try:
        if VETERANOS_BADGE_PATH.stat().st_size > 262_144:
            _BADGE_CACHE[target_h] = None
            return None
        with Image.open(VETERANOS_BADGE_PATH, formats=["PNG"]) as raw:
            im = raw.convert("RGBA")
        bbox = im.getbbox()
        if bbox:
            im = im.crop(bbox)
        new_h = max(14, int(target_h))
        new_w = max(14, int(round(im.width * (new_h / max(1, im.height)))))
        im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
        _BADGE_CACHE[target_h] = im
        return im
    except Exception:
        _BADGE_CACHE[target_h] = None
        return None


def append_portal_footer_image(img: Image.Image) -> Image.Image:
    """Anexa um rodapé discreto de 36px com a patente + wordmark vetorial DISCORD VETERANOS e `discordveteranos.com.br`."""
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
        cursor_x = pad_x
        badge = _load_crisp_badge(target_h=24)
        if badge is not None:
            by = h + (FOOTER_HEIGHT - badge.height) // 2 + 1
            out.paste(badge, (cursor_x, by), badge)
            cursor_x += badge.width + 8

        # Wordmark vetorial nítido (mesma hierarquia visual do logo do site)
        font_wm_top = _load_font(9, bold=True)
        font_wm_bot = _load_font(13, bold=True)
        top_txt = "DISCORD"
        bot_txt = "VETERANOS"
        top_bb = draw.textbbox((0, 0), top_txt, font=font_wm_top)
        bot_bb = draw.textbbox((0, 0), bot_txt, font=font_wm_bot)
        top_h = top_bb[3] - top_bb[1]
        bot_h = bot_bb[3] - bot_bb[1]
        gap_y = 2
        block_h = top_h + gap_y + bot_h
        block_y = h + (FOOTER_HEIGHT - block_h) // 2 + 1

        draw.text((cursor_x, block_y - top_bb[1]), top_txt, fill=WORDMARK_TOP_COLOR, font=font_wm_top)
        draw.text((cursor_x, block_y + top_h + gap_y - bot_bb[1]), bot_txt, fill=WORDMARK_BOTTOM_COLOR, font=font_wm_bot)
        wordmark_right = cursor_x + max(top_bb[2] - top_bb[0], bot_bb[2] - bot_bb[0])

        # Domínio oficial alinhado à direita
        font_domain = _load_font(13, bold=True)
        font_tag = _load_font(12, bold=False)

        dom_bbox = draw.textbbox((0, 0), SITE_DOMAIN_TEXT, font=font_domain)
        dom_w = dom_bbox[2] - dom_bbox[0]
        dom_h = dom_bbox[3] - dom_bbox[1]
        dom_x = max(wordmark_right + 16, w - pad_x - dom_w)
        dom_y = h + (FOOTER_HEIGHT - dom_h) // 2 - dom_bbox[1] + 1

        if w >= 680:
            tag_bbox = draw.textbbox((0, 0), SITE_TAGLINE_TEXT, font=font_tag)
            tag_w = tag_bbox[2] - tag_bbox[0]
            tag_h = tag_bbox[3] - tag_bbox[1]
            tag_x = dom_x - tag_w
            if tag_x > wordmark_right + 16:
                tag_y = h + (FOOTER_HEIGHT - tag_h) // 2 - tag_bbox[1] + 1
                draw.text((tag_x, tag_y), SITE_TAGLINE_TEXT, fill=TAGLINE_COLOR, font=font_tag)

        draw.text((dom_x, dom_y), SITE_DOMAIN_TEXT, fill=DOMAIN_COLOR, font=font_domain)
        return out
    except Exception:
        return img.convert("RGB")
