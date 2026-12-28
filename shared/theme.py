"""Paleta e tokens visuais unificados — identidade oficial discordveteranos.com.br."""

from __future__ import annotations

# Superfícies (alinhadas ao tema escuro oficial #090B10 do portal)
BG_CANVAS: tuple[int, int, int, int] = (9, 11, 16, 255)          # #090B10
BG_SURFACE: tuple[int, int, int, int] = (17, 22, 34, 255)        # #111622
BG_SURFACE_ALT: tuple[int, int, int, int] = (13, 17, 26, 255)    # #0D111A
BG_HEADER: tuple[int, int, int, int] = (22, 20, 15, 255)         # #16140F
BG_FOOTER: tuple[int, int, int] = (7, 9, 13)                     # #07090D

# Bordas e divisores
BORDER_SUBTLE: tuple[int, int, int, int] = (31, 40, 58, 255)     # #1F283A
BORDER_DIVIDER: tuple[int, int, int, int] = (26, 34, 50, 255)    # #1A2232
BORDER_GOLD: tuple[int, int, int, int] = (234, 179, 8, 235)      # #EAB308

# Acentos e tipografia
GOLD: tuple[int, int, int, int] = (234, 179, 8, 255)
GOLD_BRIGHT: tuple[int, int, int, int] = (253, 224, 71, 255)
TEXT_PRIMARY: tuple[int, int, int, int] = (243, 244, 246, 255)
TEXT_SECONDARY: tuple[int, int, int, int] = (203, 213, 225, 255)
TEXT_MUTED: tuple[int, int, int, int] = (148, 163, 184, 255)
ACCENT_GREEN: tuple[int, int, int, int] = (74, 222, 128, 255)
ACCENT_CYAN: tuple[int, int, int, int] = (56, 189, 248, 255)
ACCENT_RED: tuple[int, int, int, int] = (248, 113, 113, 255)

# Link clicável discreto (suprime preview automático do Discord com <...>)
PORTAL_LINK_LINE = "🌐 Rankings completos, 2v2/3v3/4v4 e Battlegroups: <https://discordveteranos.com.br>"
