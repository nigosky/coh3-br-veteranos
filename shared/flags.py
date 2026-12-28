"""Renderizador compartilhado de bandeiras estilizadas em mastro metálico com efeito trêmulo 3D."""

from __future__ import annotations

import math

from PIL import Image, ImageDraw


def stylize_waving_flag(flag_im: Image.Image, w: int, h: int) -> Image.Image:
    """
    Transforma uma bandeira plana em uma bandeira estilizada presa a um mastro metálico
    com ondulação suave (efeito trêmulo) e sombreamento 3D de dobras de tecido.
    Preserva exatamente as dimensões finais `(w, h)` com fundo RGBA transparente.
    """
    out_w = max(12, int(w))
    out_h = max(10, int(h))

    # Supersampling 3x para anti-aliasing perfeito nas curvas e no mastro
    scale = 3
    sw, sh = out_w * scale, out_h * scale
    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # Dimensões do mastro e da área útil do tecido
    pole_x = max(2, scale)
    pole_w = max(3, scale + 1)
    cloth_x0 = pole_x + pole_w
    cloth_w = max(8, sw - cloth_x0 - scale)
    amp = max(2.2, sh * 0.085)
    cloth_h = max(6, int(round(sh - 2 * amp - scale)))
    base_y0 = amp + (scale * 0.5)

    # Redimensiona a bandeira original para o tamanho do tecido em alta resolução
    src = flag_im.convert("RGBA").resize((cloth_w, cloth_h), Image.Resampling.LANCZOS)
    src_px = src.load()
    dst_px = canvas.load()

    if src_px is not None and dst_px is not None:
        two_pi = 2.0 * math.pi
        for x in range(cloth_w):
            t = x / max(1.0, float(cloth_w - 1))
            # Preso no mastro (t=0 -> deslocamento 0), ondulando progressivamente até a ponta livre
            phase = two_pi * (t * 1.15) - 0.35
            wave_dy = amp * math.sin(phase) * (t ** 0.78)
            # Iluminação 3D de dobra (crista mais clara, vale com sombra suave)
            shade = 1.0 + 0.16 * math.cos(phase) * (0.25 + 0.75 * t)
            # Leve sombra de contato junto ao mastro
            if x < scale:
                shade *= 0.84

            y_top_f = base_y0 + wave_dy
            y_top_i = int(round(y_top_f))
            dst_x = cloth_x0 + x

            for y in range(cloth_h):
                dy = y_top_i + y
                if 0 <= dy < sh:
                    r, g, b, a = src_px[x, y]
                    if a == 0:
                        continue
                    nr = max(0, min(255, int(r * shade)))
                    ng = max(0, min(255, int(g * shade)))
                    nb = max(0, min(255, int(b * shade)))
                    # Borda sutil superior/inferior/direita para destacar bandeiras brancas no tema escuro
                    if y == 0 or y == cloth_h - 1 or x == cloth_w - 1:
                        nr = int(nr * 0.72)
                        ng = int(ng * 0.72)
                        nb = int(nb * 0.72)
                    dst_px[dst_x, dy] = (nr, ng, nb, a)

    # Mastro metálico com destaque especular e ponteira dourada
    pole_top = max(1, int(round(base_y0)) - scale)
    pole_bot = sh - 1
    draw.rectangle((pole_x, pole_top + scale, pole_x + pole_w - 1, pole_bot), fill=(118, 126, 142, 255))
    draw.rectangle((pole_x + 1, pole_top + scale, pole_x + max(1, pole_w // 2), pole_bot), fill=(214, 220, 232, 255))
    draw.rectangle((pole_x + pole_w - 1, pole_top + scale, pole_x + pole_w - 1, pole_bot), fill=(52, 58, 70, 255))

    # Ponteira dourada no topo do mastro
    fin_r = max(2, pole_w // 2 + 1)
    fin_cx = pole_x + pole_w // 2
    fin_cy = pole_top + fin_r
    draw.ellipse(
        (fin_cx - fin_r, fin_cy - fin_r, fin_cx + fin_r, fin_cy + fin_r),
        fill=(245, 184, 46, 255),
        outline=(146, 98, 14, 255),
        width=1,
    )

    return canvas.resize((out_w, out_h), Image.Resampling.LANCZOS)
