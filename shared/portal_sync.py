"""Sincronizador seguro da base pública de dados consumida por discordveteranos.com.br.

Publica atomicamente em `portal_data/` todos os JSONs públicos gerados por `shared/`,
`radar/` e `ranking/`, validando sintaxe JSON e bloqueando qualquer vazamento de segredos.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from shared.paths import (
    BR_COMMUNITY_PATH,
    PLAYERS_ROSTER_PATH,
    PORTAL_DATA_DIR,
    RANKING_DIR,
    SUSPECTED_FOREIGN_BR_PATH,
)
from shared.security import atomic_write_bytes, contains_secret_pattern

# Mapa completo de arquivos consumidos pelo portal discordveteranos.com.br
PORTAL_SOURCE_MAP: dict[str, Path] = {
    # Origem: Base compartilhada + Radar
    "players_roster.json": PLAYERS_ROSTER_PATH,
    "suspected_foreign_br.json": SUSPECTED_FOREIGN_BR_PATH,
    "br_community.json": BR_COMMUNITY_PATH,
    # Origem: Ranking
    "ranking_unificado_br.json": RANKING_DIR / "ranking_unificado_br.json",
    "times_arranjados_2v2_br.json": RANKING_DIR / "times_arranjados_2v2_br.json",
    "times_arranjados_3v3_br.json": RANKING_DIR / "times_arranjados_3v3_br.json",
    "times_arranjados_4v4_br.json": RANKING_DIR / "times_arranjados_4v4_br.json",
    "campeoes_battlegroups_br.json": RANKING_DIR / "campeoes_battlegroups_br.json",
    "jogadores_br_steam.json": RANKING_DIR / "jogadores_br_steam.json",
    "avatars_br.json": RANKING_DIR / "avatars_br.json",
    "vac_bans_br.json": RANKING_DIR / "vac_bans_br.json",
    "ranking_comebacks_br.json": RANKING_DIR / "ranking_comebacks_br.json",
    "corrida_anual_br_2027.json": RANKING_DIR / "corrida_anual_br_2027.json",
    "community_sp_deltas_br.json": RANKING_DIR / "community_sp_deltas_br.json",
    "history_30d_br.json": RANKING_DIR / "history_30d_br.json",
    "radar_relic_stats.json": RANKING_DIR / "radar_relic_stats.json",
}


def sync_portal_data(output_dir: Path = PORTAL_DATA_DIR) -> tuple[int, list[str]]:
    """Copia e valida todos os JSONs públicos existentes para `portal_data/`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    synced = 0
    missing: list[str] = []

    for dest_name, src_path in PORTAL_SOURCE_MAP.items():
        if not src_path.is_file() or src_path.is_symlink():
            missing.append(dest_name)
            continue
        raw_bytes = src_path.read_bytes()
        text = raw_bytes.decode("utf-8")
        if contains_secret_pattern(text):
            raise RuntimeError(f"Bloqueio de segurança: padrão de segredo detectado em {src_path}!")
        # Valida integridade JSON antes de publicar
        json.loads(text)
        dest_path = output_dir / dest_name
        if not dest_path.is_file() or dest_path.read_bytes() != raw_bytes:
            atomic_write_bytes(dest_path, raw_bytes)
        synced += 1

    return synced, missing


if __name__ == "__main__":
    count, absent = sync_portal_data()
    print(f"[PORTAL SYNC] {count} arquivo(s) sincronizado(s) em {PORTAL_DATA_DIR}.")
    if absent:
        print(f"[PORTAL SYNC] Opcionais ainda não gerados: {', '.join(absent)}")
    sys.exit(0)
