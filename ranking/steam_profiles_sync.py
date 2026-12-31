#!/usr/bin/env python3
"""Rotina periódica (6h) de varredura de avatares e nomes Steam (`personaname`) para toda a comunidade BR.

Consulta `ISteamUser/GetPlayerSummaries/v2/` em lotes de 100 SteamID64 (somente leitura)
usando `STEAM_WEB_API_KEY`, valida estritamente os hosts de avatar permitidos e publica
`ranking/avatars_br.json` (sincronizado automaticamente em `portal_data/avatars_br.json`).

Importante:
  - Preserva o apelido mais conhecido no roster/comunidade; grava apenas o nick Steam atual
    em `names_by_steam_id` / `names_by_profile_id` para o portal exibir:
    `NomeSteamAtual (NomeMaisConhecido)` quando houver mudança.
  - Nunca apaga entradas válidas anteriores caso algum lote falhe temporariamente.
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from roster import (
    CORE_BR_ROSTER,
    MANUAL_OTHER_BR_ALIASES,
    STEAM_ID64_VALID_RE,
    refresh_core_br_roster,
)
from security import (
    atomic_write_text,
    build_no_redirect_https_opener,
    configure_secure_logging,
    read_bounded_http_body,
    redact_secrets,
    strip_unsafe_chars,
    validate_https_endpoint,
)

configure_secure_logging(level=logging.INFO, datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("coh3_ranking.steam_profiles_sync")

STEAM_API_HOSTS: frozenset[str] = frozenset({"api.steampowered.com"})
STEAM_SUMMARIES_PATH_RE = re.compile(r"^/ISteamUser/GetPlayerSummaries/v0*2/?$")
ALLOWED_AVATAR_HOSTS: frozenset[str] = frozenset(
    {
        "avatars.steamstatic.com",
        "avatars.akamai.steamstatic.com",
        "avatars.cloudflare.steamstatic.com",
        "steamcdn-a.akamaihd.net",
        "cdn.cloudflare.steamstatic.com",
        "cdn.akamai.steamstatic.com",
        "media.steampowered.com",
    }
)
OUTPUT_FILENAME = "avatars_br.json"
BATCH_SIZE = 100
MAX_SUMMARIES_BYTES = 2 * 1024 * 1024
MAX_ALIAS_LEN = 64
DEFAULT_PLACEHOLDER_HASH = "fef49e7fa7e1997310d705b2a6158ff8dc1cdfeb"


def sanitize_steam_avatar_url(raw: Any) -> str:
    """Aceita apenas URLs HTTPS de hosts oficiais de avatar da Steam (rejeita placeholder padrão)."""
    if not isinstance(raw, str):
        return ""
    url = raw.strip()
    if not url or not url.startswith("https://") or len(url) > 300:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in ALLOWED_AVATAR_HOSTS:
        return ""
    if DEFAULT_PLACEHOLDER_HASH in parsed.path.lower():
        return ""
    return url


def sanitize_steam_personaname(raw: Any) -> str:
    """Decodifica entidades HTML, remove caracteres de controle/bidi e colapsa espaços."""
    if not isinstance(raw, str):
        return ""
    clean = strip_unsafe_chars(html.unescape(raw))
    clean = " ".join(clean.split()).strip()
    if not clean:
        return ""
    return clean[:MAX_ALIAS_LEN].strip()


def _collect_br_targets(ranking_dir: Path) -> tuple[list[str], dict[str, list[int]]]:
    """Coleta todos os SteamID64 brasileiros únicos (priorizando Veteranos e ativos) e mapa `sid -> [pids]`."""
    ordered_sids: list[str] = []
    seen_sids: set[str] = set()
    sid_to_pids: dict[str, list[int]] = {}

    def register(raw_pid: Any, raw_sid: Any) -> None:
        sid = str(raw_sid or "").strip()
        if not STEAM_ID64_VALID_RE.fullmatch(sid):
            return
        if sid not in seen_sids:
            seen_sids.add(sid)
            ordered_sids.append(sid)
        try:
            pid = int(raw_pid or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid > 0:
            bucket = sid_to_pids.setdefault(sid, [])
            if pid not in bucket:
                bucket.append(pid)

    try:
        refresh_core_br_roster()
    except Exception as exc:
        logger.warning("Fallback para roster local ao coletar SteamIDs: %s", redact_secrets(exc))

    # 1. Veteranos e monitorados (prioridade máxima)
    for row in (*CORE_BR_ROSTER, *MANUAL_OTHER_BR_ALIASES):
        register(row.get("profile_id"), row.get("steam_id"))

    # 2. Ranking unificado & roster Steam BR local
    for fname, list_key in (
        ("ranking_unificado_br.json", "rankings"),
        ("jogadores_br_steam.json", "players"),
    ):
        fp = ranking_dir / fname
        if not fp.is_file() or fp.is_symlink():
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        for row in doc.get(list_key) or []:
            if isinstance(row, dict):
                register(row.get("profile_id"), row.get("steam_id"))

    # 3. Comunidade BR completa (`radar/br_community.json` ou `portal_data/br_community.json`)
    repo_root = ranking_dir.parent
    for comm_path in (
        repo_root / "radar" / "br_community.json",
        repo_root / "portal_data" / "br_community.json",
    ):
        if not comm_path.is_file() or comm_path.is_symlink():
            continue
        try:
            comm = json.loads(comm_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        active_rows: list[tuple[int, int, str]] = []
        dormant_rows: list[tuple[int, int, str]] = []
        for bucket_name, target_list in (("players", active_rows), ("dormant_players", dormant_rows)):
            bucket = comm.get(bucket_name)
            entries = (
                bucket.values()
                if isinstance(bucket, dict)
                else (bucket if isinstance(bucket, list) else [])
            )
            for row in entries:
                if not isinstance(row, dict):
                    continue
                target_list.append(
                    (
                        int(row.get("max_elo") or 0),
                        int(row.get("profile_id") or 0),
                        str(row.get("steam_id") or "").strip(),
                    )
                )
        active_rows.sort(key=lambda x: -x[0])
        dormant_rows.sort(key=lambda x: -x[0])
        for _, pid, sid in active_rows:
            register(pid, sid)
        for _, pid, sid in dormant_rows:
            register(pid, sid)
        break

    return ordered_sids, sid_to_pids


def fetch_player_summaries_batch(
    steam_ids: list[str],
    api_key: str,
    opener: urllib.request.OpenerDirector,
) -> dict[str, dict[str, str]]:
    """Consulta até 100 SteamIDs via `ISteamUser/GetPlayerSummaries/v2/`."""
    clean_ids = [s for s in steam_ids if STEAM_ID64_VALID_RE.fullmatch(s)][:BATCH_SIZE]
    if not clean_ids or not api_key:
        return {}

    query = urllib.parse.urlencode({"key": api_key, "steamids": ",".join(clean_ids)})
    url = f"https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/?{query}"
    validate_https_endpoint(
        url,
        STEAM_API_HOSTS,
        path_prefix="/ISteamUser/",
        path_regex=STEAM_SUMMARIES_PATH_RE,
    )

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "CoH3-Brasil-Ranking/1.0", "Accept": "application/json"},
    )
    with opener.open(req, timeout=20) as resp:
        raw = read_bounded_http_body(resp, MAX_SUMMARIES_BYTES)

    payload = json.loads(raw.decode("utf-8"))
    players = ((payload.get("response") or {}).get("players")) if isinstance(payload, dict) else None
    if not isinstance(players, list):
        return {}

    out: dict[str, dict[str, str]] = {}
    for row in players:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("steamid") or "").strip()
        if not STEAM_ID64_VALID_RE.fullmatch(sid):
            continue
        avatar = (
            sanitize_steam_avatar_url(row.get("avatarfull"))
            or sanitize_steam_avatar_url(row.get("avatarmedium"))
            or sanitize_steam_avatar_url(row.get("avatar"))
        )
        name = sanitize_steam_personaname(row.get("personaname"))
        if avatar or name:
            rec: dict[str, str] = {}
            if avatar:
                rec["avatar"] = avatar
            if name:
                rec["name"] = name
            out[sid] = rec
    return out


def _load_existing_avatars(out_path: Path) -> dict[str, Any]:
    if not out_path.is_file() or out_path.is_symlink():
        return {}
    try:
        loaded = json.loads(out_path.read_text(encoding="utf-8-sig"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return {}


def build_avatars_payload(
    *,
    existing: dict[str, Any],
    fetched_by_sid: dict[str, dict[str, str]],
    sid_to_pids: dict[str, list[int]],
    now_ts: int,
) -> dict[str, Any]:
    """Mescla os perfis recém-coletados preservando entradas válidas anteriores em caso de falha pontual."""
    by_steam_id: dict[str, str] = {}
    by_profile_id: dict[str, str] = {}
    names_by_steam_id: dict[str, str] = {}
    names_by_profile_id: dict[str, str] = {}

    for k, v in (existing.get("by_steam_id") or {}).items():
        if STEAM_ID64_VALID_RE.fullmatch(str(k)):
            clean_u = sanitize_steam_avatar_url(v)
            if clean_u:
                by_steam_id[str(k)] = clean_u
    for k, v in (existing.get("by_profile_id") or {}).items():
        if str(k).isdigit():
            clean_u = sanitize_steam_avatar_url(v)
            if clean_u:
                by_profile_id[str(k)] = clean_u
    for k, v in (existing.get("names_by_steam_id") or {}).items():
        if STEAM_ID64_VALID_RE.fullmatch(str(k)):
            clean_n = sanitize_steam_personaname(v)
            if clean_n:
                names_by_steam_id[str(k)] = clean_n
    for k, v in (existing.get("names_by_profile_id") or {}).items():
        if str(k).isdigit():
            clean_n = sanitize_steam_personaname(v)
            if clean_n:
                names_by_profile_id[str(k)] = clean_n

    for sid, rec in fetched_by_sid.items():
        avatar = rec.get("avatar") or ""
        name = rec.get("name") or ""
        pids = sid_to_pids.get(sid) or []
        if avatar:
            by_steam_id[sid] = avatar
            for pid in pids:
                by_profile_id[str(pid)] = avatar
        if name:
            names_by_steam_id[sid] = name
            for pid in pids:
                names_by_profile_id[str(pid)] = name

    return {
        "updated_at": int(now_ts),
        "source": "steam_web_api_get_player_summaries",
        "total_avatars": len(by_steam_id),
        "total_names": len(names_by_steam_id),
        "by_profile_id": dict(sorted(by_profile_id.items(), key=lambda kv: int(kv[0]))),
        "by_steam_id": dict(sorted(by_steam_id.items())),
        "names_by_profile_id": dict(sorted(names_by_profile_id.items(), key=lambda kv: int(kv[0]))),
        "names_by_steam_id": dict(sorted(names_by_steam_id.items())),
    }


def sync_steam_profiles(ranking_dir: Path, *, now_ts: int | None = None) -> int:
    api_key = os.environ.get("STEAM_WEB_API_KEY", "").strip()
    if not api_key:
        logger.warning("STEAM_WEB_API_KEY ausente — pulando varredura em lote de avatares e nicks Steam.")
        return 0

    ref_ts = int(now_ts if now_ts is not None else time.time())
    out_path = ranking_dir / OUTPUT_FILENAME
    existing = _load_existing_avatars(out_path)
    ordered_sids, sid_to_pids = _collect_br_targets(ranking_dir)
    if not ordered_sids:
        logger.warning("Nenhum SteamID64 encontrado para varredura.")
        return 0

    logger.info("Varrendo %d perfis Steam BR em lotes de %d...", len(ordered_sids), BATCH_SIZE)
    opener = build_no_redirect_https_opener()
    fetched_by_sid: dict[str, dict[str, str]] = {}
    batches_ok = 0
    total_batches = (len(ordered_sids) + BATCH_SIZE - 1) // BATCH_SIZE

    for idx in range(0, len(ordered_sids), BATCH_SIZE):
        batch = ordered_sids[idx : idx + BATCH_SIZE]
        try:
            res = fetch_player_summaries_batch(batch, api_key, opener)
            fetched_by_sid.update(res)
            batches_ok += 1
        except Exception as exc:
            logger.warning(
                "Falha no lote Steam %d/%d: %s",
                idx // BATCH_SIZE + 1,
                total_batches,
                redact_secrets(exc),
            )
        time.sleep(0.12)

    if batches_ok == 0:
        logger.error("Nenhum lote GetPlayerSummaries obteve sucesso; mantendo %s anterior.", OUTPUT_FILENAME)
        return 1

    payload = build_avatars_payload(
        existing=existing,
        fetched_by_sid=fetched_by_sid,
        sid_to_pids=sid_to_pids,
        now_ts=ref_ts,
    )
    changed_names = sum(
        1
        for sid, new_name in (payload.get("names_by_steam_id") or {}).items()
        if (existing.get("names_by_steam_id") or {}).get(sid) not in (None, "", new_name)
    )
    atomic_write_text(
        out_path,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
    )
    logger.info(
        "%s atualizado: %d/%d lotes OK, %d avatares, %d nomes Steam (%d nomes alterados desde última varredura).",
        OUTPUT_FILENAME,
        batches_ok,
        total_batches,
        payload["total_avatars"],
        payload["total_names"],
        changed_names,
    )
    return 0


def main() -> int:
    ranking_dir = Path(__file__).resolve().parent
    return sync_steam_profiles(ranking_dir)


if __name__ == "__main__":
    sys.exit(main())
