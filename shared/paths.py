"""Caminhos canônicos e fonte única de verdade do monorepo CoH3 Brasil — Veteranos."""

from __future__ import annotations

from pathlib import Path

SHARED_DIR = Path(__file__).resolve().parent
REPO_ROOT = SHARED_DIR.parent

RADAR_DIR = REPO_ROOT / "radar"
TRACKER_DIR = REPO_ROOT / "tracker"
RANKING_DIR = REPO_ROOT / "ranking"
SCHEDULER_DIR = REPO_ROOT / "scheduler"
PORTAL_DATA_DIR = REPO_ROOT / "portal_data"

# Base única compartilhada (lida localmente em <1 ms por todos os 4 módulos)
PLAYERS_ROSTER_PATH = SHARED_DIR / "players_roster.json"
SUSPECTED_FOREIGN_BR_PATH = SHARED_DIR / "suspected_foreign_br.json"

# Estado compartilhado produzido pelo Radar e lido diretamente por Tracker, Ranking e Scheduler
RADAR_STATE_PATH = RADAR_DIR / "state.json"
BR_COMMUNITY_PATH = RADAR_DIR / "br_community.json"
ALIAS_HISTORY_PATH = RADAR_DIR / "alias_history.json"

# Assets deduplicados (única cópia para todos os renderizadores)
SHARED_ASSETS_DIR = SHARED_DIR / "assets"
FLAGS_DIR = SHARED_ASSETS_DIR / "flags"
FACTIONS_DIR = SHARED_ASSETS_DIR / "factions"
MAPS_DIR = SHARED_ASSETS_DIR / "maps"
VETERANOS_BADGE_PATH = SHARED_ASSETS_DIR / "discord_veteranos_patente.png"
BATTLEGROUPS_TRACKER_DIR = SHARED_ASSETS_DIR / "battlegroups_tracker"
BATTLEGROUPS_RANKING_DIR = SHARED_ASSETS_DIR / "battlegroups_ranking"

# Avatar oficial dos bots no Discord (ícone da patente/tag dos Veteranos)
BOT_AVATAR_URL = "https://raw.githubusercontent.com/nigosky/coh3-br-veteranos/main/shared/assets/discord_veteranos_patente.png"
