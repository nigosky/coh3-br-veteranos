#!/usr/bin/env python3
"""Health-check diário dos JSONs públicos e endpoints do portal Discord Veteranos CoH3 Brasil."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from anti_carry import ANTI_CARRY_VERSION, KNOWN_SMURF_PIDS
from roster import is_excluded_suspected_foreign_pid
from security import (
    configure_secure_logging,
    get_thread_no_redirect_https_opener,
    read_bounded_http_body,
    redact_secrets,
    validate_discord_webhook_url,
    validate_https_endpoint,
)

configure_secure_logging(level=logging.INFO, datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("coh3_ranking.health_check")

RAW_BASE = "https://raw.githubusercontent.com/nigosky/coh3-br-veteranos/main/ranking"
SITE_URL = "https://discordveteranos.com.br/"
ALLOWED_CHECK_HOSTS: frozenset[str] = frozenset({"raw.githubusercontent.com", "discordveteranos.com.br"})
RAW_PATH_RE = re.compile(r"^/nigosky/coh3-br-veteranos/main/(?:ranking|portal_data)/[a-zA-Z0-9_.-]+\.json$")
MAX_CHECK_BYTES = 6 * 1024 * 1024

EXPECTED_JSON_CHECKS: tuple[tuple[str, float, str], ...] = (
    ("ranking_unificado_br.json", 36.0, "updated_at"),
    ("community_sp_deltas_br.json", 36.0, "updated_at"),
    ("radar_relic_stats.json", 36.0, "updated_at"),
    ("times_arranjados_2v2_br.json", 36.0, "updated_at"),
    ("times_arranjados_3v3_br.json", 36.0, "updated_at"),
    ("times_arranjados_4v4_br.json", 36.0, "updated_at"),
    ("corrida_anual_br_2027.json", 36.0, "updated_at"),
    ("campeoes_battlegroups_br.json", 192.0, "generated_at"),
    ("boletim_diario_br.json", 36.0, "generated_at"),
    ("ranking_comebacks_br.json", 36.0, "updated_at"),
    ("vac_bans_br.json", 48.0, "updated_at"),
    ("history_30d_br.json", 36.0, "updated_at"),
)


def _parse_ts(raw: Any) -> int:
    if isinstance(raw, (int, float)) and raw > 0:
        return int(raw)
    text = str(raw or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def evaluate_json_health(
    name: str,
    payload: Any,
    *,
    ts_field: str,
    max_age_hours: float,
    now_ts: int,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {"name": name, "ok": False, "age_hours": None, "reason": "JSON raiz inválido"}
    ts = _parse_ts(payload.get(ts_field))
    if ts <= 0:
        return {"name": name, "ok": False, "age_hours": None, "reason": f"Campo '{ts_field}' ausente"}
    age_h = round(max(0.0, (int(now_ts) - ts) / 3600.0), 1)
    if age_h > float(max_age_hours):
        return {"name": name, "ok": False, "age_hours": age_h, "reason": f"Desatualizado ({age_h}h > {max_age_hours}h)"}
    return {"name": name, "ok": True, "age_hours": age_h, "reason": "ok"}


def _fetch_bytes(url: str, *, path_prefix: str = "", path_regex: re.Pattern[str] | None = None, headers: dict[str, str] | None = None) -> bytes:
    validate_https_endpoint(url, ALLOWED_CHECK_HOSTS, path_prefix=path_prefix, path_regex=path_regex)
    opener = get_thread_no_redirect_https_opener()
    req_headers = {"User-Agent": "CoH3-Brasil-HealthCheck/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with opener.open(req, timeout=20) as resp:
        return read_bounded_http_body(resp, MAX_CHECK_BYTES)


def _send_discord_alert(webhook_url: str, failures: list[dict[str, Any]]) -> bool:
    if not webhook_url or not validate_discord_webhook_url(webhook_url):
        return False
    lines = ["⚠️ **CoH3 Brasil — Alerta de Health-Check**"]
    for f in failures[:12]:
        lines.append(f"- `{f['name']}`: {f['reason']}")
    body = json.dumps(
        {
            "username": "CoH3 Brasil • Monitor",
            "content": "\n".join(lines)[:1900],
            "allowed_mentions": {"parse": []},
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "CoH3-Brasil-HealthCheck/1.0"},
        method="POST",
    )
    opener = get_thread_no_redirect_https_opener()
    with opener.open(req, timeout=15) as resp:
        return 200 <= int(getattr(resp, "status", 200)) < 300


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


_DIRTY_ALIAS_RE = re.compile(r"&(?:lt|gt|amp|quot|#39);|\(\(")
_BRT_TZ = timezone(timedelta(hours=-3))
_MODE_WEIGHTS: dict[str, float] = {"1v1": 2.0, "2v2": 1.5, "3v3": 1.0, "4v4": 1.0}
_BASE_ELO = 1000.0
_BONUS_RATE = 0.15


def _recompute_sp_from_mode_elos(mode_elos: dict[str, Any]) -> float | None:
    scores: list[float] = []
    for mode, raw_v in mode_elos.items():
        if mode not in _MODE_WEIGHTS or not _is_finite_num(raw_v):
            continue
        scores.append(max(0.0, _BASE_ELO + (float(raw_v) - _BASE_ELO) * _MODE_WEIGHTS[mode]))
    if not scores:
        return None
    mx = max(scores)
    bonus = _BONUS_RATE * (sum(max(0.0, s - _BASE_ELO) for s in scores) - max(0.0, mx - _BASE_ELO))
    return round(mx + bonus, 1)


def _load_local_json(path: Path) -> Any | None:
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_CHECK_BYTES:
        return None
    return json.loads(path.read_text(encoding="utf-8-sig"))


def audit_ranking_invariants(
    data_dir: Path,
    *,
    now_ts: int | None = None,
    min_veteranos: int = 25,
    min_community: int = 200,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Auditoria offline dos invariantes matemáticos e de integridade dos rankings publicados.

    Retorna `(errors, warnings)` onde cada item é `{"check": str, "detail": str}`.
    """
    ref_ts = int(now_ts if now_ts is not None else time.time())
    today_brt = datetime.fromtimestamp(ref_ts, tz=_BRT_TZ).strftime("%Y-%m-%d")
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def err(check: str, detail: str) -> None:
        errors.append({"check": check, "detail": detail})

    def warn(check: str, detail: str) -> None:
        warnings.append({"check": check, "detail": detail})

    # 1) Ranking Unificado BR (Veteranos)
    vet_pids: set[int] = set()
    inactive_vet_pids: set[int] = set()
    unified_doc = None
    try:
        unified_doc = _load_local_json(data_dir / "ranking_unificado_br.json")
    except Exception as exc:
        err("unified.json", f"JSON inválido: {redact_secrets(exc)[:120]}")

    if not isinstance(unified_doc, dict):
        err("unified.schema", "ranking_unificado_br.json ausente ou inválido")
    else:
        ac_ver = str(unified_doc.get("anti_carry_version") or "")
        if ac_ver != ANTI_CARRY_VERSION:
            err("unified.anti_carry_version", f"Esperado {ANTI_CARRY_VERSION}, encontrado '{ac_ver}'")

        base_date = str(unified_doc.get("delta_baseline_date_brt") or "")
        if base_date and base_date > today_brt:
            err("unified.delta_baseline", f"delta_baseline_date_brt no futuro: {base_date} > {today_brt}")
        base_start_ts = 0
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", base_date):
            try:
                y, m, d = (int(p) for p in base_date.split("-"))
                base_start_ts = int(datetime(y, m, d, tzinfo=_BRT_TZ).timestamp())
            except ValueError:
                err("unified.delta_baseline", f"Data inválida: {base_date}")

        rows = unified_doc.get("rankings")
        if not isinstance(rows, list) or len(rows) < min_veteranos:
            err("unified.count", f"Quantidade insuficiente de Veteranos: {len(rows) if isinstance(rows, list) else 'N/A'}")
        else:
            seen_sids: set[str] = set()
            seen_inactive = False
            prev_active_sp = float("inf")
            prev_inactive_sp = float("inf")
            for idx, row in enumerate(rows, start=1):
                if not isinstance(row, dict):
                    err("unified.row", f"Entrada #{idx} não é objeto")
                    continue
                alias = str(row.get("alias") or "")
                try:
                    pid = int(row["profile_id"])
                except (KeyError, TypeError, ValueError):
                    err("unified.pid", f"profile_id inválido na posição #{idx}")
                    continue
                if pid in vet_pids:
                    err("unified.dup_pid", f"profile_id duplicado: {pid} ({alias})")
                vet_pids.add(pid)
                sid = str(row.get("steam_id") or "")
                if sid:
                    if sid in seen_sids:
                        err("unified.dup_sid", f"steam_id duplicado: {sid} ({alias})")
                    seen_sids.add(sid)

                if not row.get("is_custom") and is_excluded_suspected_foreign_pid(pid):
                    err("unified.vpn_leak", f"Suspeito VPN vazou no ranking: {pid} ({alias})")

                if row.get("br_rank") != idx:
                    err("unified.br_rank", f"{alias} (pid={pid}): br_rank={row.get('br_rank')} != esperado {idx}")

                if _DIRTY_ALIAS_RE.search(alias):
                    err("unified.alias_hygiene", f"Alias com entidade HTML ou '((': {alias!r}")

                sp = row.get("skill_points")
                raw_sp = row.get("raw_skill_points")
                c_mult = row.get("carry_mult")
                c_risk = row.get("carry_risk")
                c_delta = row.get("carry_sp_delta")
                if not all(_is_finite_num(v) for v in (sp, raw_sp, c_mult, c_risk, c_delta)):
                    err("unified.nan", f"{alias}: campos numéricos não-finitos")
                    continue

                is_inact = bool(row.get("inactive_fallback"))
                if is_inact:
                    seen_inactive = True
                    inactive_vet_pids.add(pid)
                    if float(sp) > prev_inactive_sp + 0.05:
                        err("unified.sort_inactive", f"Inativos fora de ordem em {alias}: {sp} > {prev_inactive_sp}")
                    prev_inactive_sp = float(sp)
                else:
                    if seen_inactive:
                        err("unified.sort_group", f"Jogador ativo após inativo: {alias}")
                    if float(sp) > prev_active_sp + 0.05:
                        err("unified.sort_active", f"Ativos fora de ordem em {alias}: {sp} > {prev_active_sp}")
                    prev_active_sp = float(sp)
                    lmd = int(row.get("last_match_date") or 0)
                    if lmd > 0 and (ref_ts - lmd) > 32 * 86400:
                        warn("unified.stale_active", f"Ativo com >32d sem jogar: {alias} (pid={pid})")

                m_raw = row.get("mode_max_elos") or {}
                m_eff = row.get("mode_effective_elos") or {}
                if isinstance(m_raw, dict) and isinstance(m_eff, dict):
                    if "1v1" in m_raw and "1v1" in m_eff and _is_finite_num(m_raw["1v1"]) and _is_finite_num(m_eff["1v1"]):
                        if abs(float(m_eff["1v1"]) - float(m_raw["1v1"])) > 0.01:
                            err("unified.1v1_deflated", f"{alias}: 1v1 alterado ({m_raw['1v1']} -> {m_eff['1v1']})")
                    raw_calc = _recompute_sp_from_mode_elos(m_raw)
                    eff_calc = _recompute_sp_from_mode_elos(m_eff)
                    if raw_calc is not None and abs(raw_calc - float(raw_sp)) > 0.2:
                        err("unified.formula_raw", f"{alias}: raw_sp={raw_sp} != recalculado {raw_calc}")
                    if eff_calc is not None and abs(eff_calc - float(sp)) > 0.2:
                        err("unified.formula_sp", f"{alias}: skill_points={sp} != recalculado {eff_calc}")

                if abs((float(sp) - float(raw_sp)) - float(c_delta)) > 0.2:
                    err("unified.carry_delta_math", f"{alias}: sp-raw={float(sp)-float(raw_sp):.1f} != carry_sp_delta={c_delta}")
                if float(c_delta) > 0.05:
                    err("unified.carry_positive", f"{alias}: carry_sp_delta positivo ({c_delta})")
                if not (0.76 - 1e-4 <= float(c_mult) <= 1.0 + 1e-4):
                    err("unified.carry_mult_bounds", f"{alias}: carry_mult fora de [0.76,1.0]: {c_mult}")
                if not (0.0 <= float(c_risk) <= 1.0):
                    err("unified.carry_risk_bounds", f"{alias}: carry_risk fora de [0,1]: {c_risk}")

                prev_sp = row.get("prev_skill_points")
                sp_delta = row.get("sp_delta")
                if prev_sp is not None and sp_delta is not None:
                    if not (_is_finite_num(prev_sp) and _is_finite_num(sp_delta)):
                        err("unified.delta_nan", f"{alias}: prev_skill_points ou sp_delta inválido")
                    else:
                        if abs((float(sp) - float(prev_sp)) - float(sp_delta)) > 0.2:
                            err("unified.delta_math", f"{alias}: sp-prev={float(sp)-float(prev_sp):.1f} != sp_delta={sp_delta}")
                        lmd = int(row.get("last_match_date") or 0)
                        if base_start_ts > 0 and 0 < lmd < base_start_ts and abs(float(sp_delta)) >= 15.0:
                            warn("unified.offline_shift", f"{alias} sem jogar desde antes de {base_date} teve ΔSP={sp_delta}")

    # 2) Comunidade BR (community_sp_deltas_br.json)
    comm_doc = None
    try:
        comm_doc = _load_local_json(data_dir / "community_sp_deltas_br.json")
    except Exception as exc:
        err("community.json", f"JSON inválido: {redact_secrets(exc)[:120]}")

    if not isinstance(comm_doc, dict):
        err("community.schema", "community_sp_deltas_br.json ausente ou inválido")
    else:
        c_ver = str(comm_doc.get("anti_carry_version") or "")
        if c_ver != ANTI_CARRY_VERSION:
            err("community.anti_carry_version", f"Esperado {ANTI_CARRY_VERSION}, encontrado '{c_ver}'")
        by_pid = comm_doc.get("by_profile_id")
        if not isinstance(by_pid, dict) or len(by_pid) < min_community:
            err("community.count", f"Quantidade insuficiente na comunidade: {len(by_pid) if isinstance(by_pid, dict) else 'N/A'}")
        else:
            for k, arr in by_pid.items():
                if not str(k).isdigit():
                    err("community.key", f"Chave inválida: {k!r}")
                    continue
                pid = int(k)
                if pid in vet_pids:
                    err("community.vet_leak", f"Veterano vazou na comunidade: {pid}")
                if pid in KNOWN_SMURF_PIDS:
                    err("community.smurf_leak", f"Smurf conhecida vazou na comunidade: {pid}")
                if is_excluded_suspected_foreign_pid(pid):
                    err("community.vpn_leak", f"Suspeito VPN vazou na comunidade: {pid}")
                if not isinstance(arr, list) or len(arr) < 17:
                    err("community.row_len", f"pid={pid}: esperado >=17 campos")
                    continue
                if not all(_is_finite_num(arr[i]) for i in range(15)):
                    err("community.nan", f"pid={pid}: valores não-finitos")
                    continue
                curr_sp, prev_sp, delta_sp = float(arr[0]), float(arr[1]), float(arr[2])
                c_mult, c_risk, c_delta = float(arr[8]), float(arr[9]), float(arr[10])
                if abs((curr_sp - prev_sp) - delta_sp) > 0.2:
                    err("community.delta_math", f"pid={pid}: curr-prev={curr_sp-prev_sp:.1f} != delta={delta_sp}")
                if not (0.76 - 1e-4 <= c_mult <= 1.0 + 1e-4):
                    err("community.carry_mult_bounds", f"pid={pid}: carry_mult={c_mult}")
                if not (0.0 <= c_risk <= 1.0):
                    err("community.carry_risk_bounds", f"pid={pid}: carry_risk={c_risk}")
                if c_delta > 0.05:
                    err("community.carry_positive", f"pid={pid}: carry_sp_delta positivo ({c_delta})")

    # 3) Times Arranjados (2v2 / 3v3 / 4v4)
    for fname in ("times_arranjados_2v2_br.json", "times_arranjados_3v3_br.json", "times_arranjados_4v4_br.json"):
        tdoc = None
        try:
            tdoc = _load_local_json(data_dir / fname)
        except Exception as exc:
            err(f"{fname}.json", f"JSON inválido: {redact_secrets(exc)[:120]}")
            continue
        if not isinstance(tdoc, dict) or not isinstance(tdoc.get("teams"), list):
            err(f"{fname}.schema", "Campo 'teams' ausente ou inválido")
            continue
        seen_keys: set[str] = set()
        for team in tdoc["teams"]:
            if not isinstance(team, dict):
                err(f"{fname}.row", "Entrada de time inválida")
                continue
            pk = str(team.get("pair_key") or team.get("team_key") or "")
            if pk:
                if pk in seen_keys:
                    err(f"{fname}.dup", f"Time duplicado: {pk}")
                seen_keys.add(pk)
            avg_elo = team.get("avg_elo")
            if avg_elo is not None and not _is_finite_num(avg_elo):
                err(f"{fname}.nan", f"avg_elo inválido em {pk}")
            if team.get("has_smurf"):
                warn(f"{fname}.smurf", f"Time com smurf presente: {pk}")

    # 4) Campeões por Battlegroup
    bg_doc = None
    try:
        bg_doc = _load_local_json(data_dir / "campeoes_battlegroups_br.json")
    except Exception as exc:
        err("battlegroups.json", f"JSON inválido: {redact_secrets(exc)[:120]}")

    if isinstance(bg_doc, dict):
        bg_ver = str(bg_doc.get("anti_carry_version") or "")
        if bg_ver != ANTI_CARRY_VERSION:
            warn("battlegroups.anti_carry_version", f"Atualizando no próximo sábado (atual='{bg_ver or 'legado'}', esperado='{ANTI_CARRY_VERSION}')")
        champs = bg_doc.get("champions")
        if not isinstance(champs, list) or len(champs) < 20:
            err("battlegroups.count", f"Quantidade insuficiente de BGs: {len(champs) if isinstance(champs, list) else 'N/A'}")
        else:
            for ch in champs:
                if not isinstance(ch, dict):
                    continue
                champ = ch.get("champion") or {}
                cid = int(champ.get("profile_id") or 0) if isinstance(champ, dict) and _is_finite_num(champ.get("profile_id")) else 0
                if cid <= 0:
                    err("battlegroups.champion", f"BG sem campeão válido: {ch.get('faction')} {ch.get('bg_name')}")
                elif cid in inactive_vet_pids:
                    warn("battlegroups.inactive_champion", f"Campeão inativo no ranking até rodada de sábado: {champ.get('alias')} (pid={cid}, {ch.get('bg_name')})")

    # 5) Paridade da base única shared/players_roster.json com portal_data e ranking/roster.py
    repo_root = data_dir.resolve().parent
    shared_roster_path = repo_root / "shared" / "players_roster.json"
    portal_roster_path = repo_root / "portal_data" / "players_roster.json"
    if shared_roster_path.is_file() and not shared_roster_path.is_symlink():
        try:
            shared_doc = _load_local_json(shared_roster_path)
            if isinstance(shared_doc, dict) and isinstance(shared_doc.get("veteranos"), list):
                if portal_roster_path.is_file() and not portal_roster_path.is_symlink():
                    portal_doc = _load_local_json(portal_roster_path)
                    if portal_doc != shared_doc:
                        err("roster.portal_parity", "portal_data/players_roster.json diverge de shared/players_roster.json")
                from roster import CORE_BR_ROSTER

                expected_pids = {
                    int(r["profile_id"]): str(r.get("original_alias") or "").strip()
                    for r in shared_doc["veteranos"]
                    if isinstance(r, dict) and r.get("in_ranking", True) is not False and int(r.get("profile_id", 0) or 0) > 0
                }
                actual_pids = {
                    int(r["profile_id"]): str(r.get("original_alias") or "").strip()
                    for r in CORE_BR_ROSTER
                    if isinstance(r, dict) and int(r.get("profile_id", 0) or 0) > 0
                }
                if expected_pids != actual_pids:
                    err(
                        "roster.ranking_parity",
                        f"ranking/roster.py ({len(actual_pids)}) diverge de shared/players_roster.json ({len(expected_pids)})",
                    )
        except Exception as exc:
            err("roster.parity_error", f"Falha ao auditar paridade do roster: {redact_secrets(exc)[:120]}")

    return errors, warnings


def run_health_check(*, now_ts: int | None = None, send_alert: bool = True) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ref_ts = int(now_ts if now_ts is not None else time.time())
    results: list[dict[str, Any]] = []

    local_dir = Path(__file__).resolve().parent
    for filename, max_age_h, ts_field in EXPECTED_JSON_CHECKS:
        local_file = local_dir / filename
        try:
            if local_file.is_file() and not local_file.is_symlink() and local_file.stat().st_size <= MAX_CHECK_BYTES:
                raw = local_file.read_bytes()
            else:
                url = f"{RAW_BASE}/{filename}"
                raw = _fetch_bytes(url, path_prefix="/nigosky/coh3-br-veteranos/main/", path_regex=RAW_PATH_RE)
            parsed = json.loads(raw.decode("utf-8-sig"))
            results.append(evaluate_json_health(filename, parsed, ts_field=ts_field, max_age_hours=max_age_h, now_ts=ref_ts))
        except Exception as exc:
            results.append({"name": filename, "ok": False, "age_hours": None, "reason": redact_secrets(exc)[:140]})

    # Auditoria matemática / invariantes dos rankings locais
    inv_errors, inv_warnings = audit_ranking_invariants(local_dir, now_ts=ref_ts)
    if inv_errors:
        sample = "; ".join(f"{e['check']}: {e['detail']}" for e in inv_errors[:3])
        results.append({"name": "ranking_invariants", "ok": False, "age_hours": 0.0, "reason": f"{len(inv_errors)} erro(s) — {sample[:140]}"})
    else:
        warn_note = f", {len(inv_warnings)} aviso(s)" if inv_warnings else ""
        results.append({"name": "ranking_invariants", "ok": True, "age_hours": 0.0, "reason": f"ok (0 erros{warn_note})"})

    # Site principal
    try:
        html = _fetch_bytes(SITE_URL, path_prefix="/")
        ok_html = b"/assets/index-" in html
        results.append({"name": "discordveteranos.com.br/", "ok": ok_html, "age_hours": 0.0, "reason": "ok" if ok_html else "Bundle ausente no HTML"})
    except Exception as exc:
        results.append({"name": "discordveteranos.com.br/", "ok": False, "age_hours": None, "reason": redact_secrets(exc)[:140]})

    # Proxy Corrida BR 1v1
    try:
        raw_api = _fetch_bytes(
            "https://discordveteranos.com.br/api/br-race-preview",
            path_prefix="/api/",
            headers={"Accept": "application/json", "X-Requested-With": "CoH3BR-Portal"},
        )
        api_doc = json.loads(raw_api.decode("utf-8-sig"))
        matches_cnt = len(api_doc.get("matches") or []) if isinstance(api_doc, dict) else 0
        ok_api = matches_cnt > 0
        results.append({"name": "/api/br-race-preview", "ok": ok_api, "age_hours": 0.0, "reason": f"ok ({matches_cnt} jogos)" if ok_api else "0 partidas"})
    except Exception as exc:
        results.append({"name": "/api/br-race-preview", "ok": False, "age_hours": None, "reason": redact_secrets(exc)[:140]})

    failures = [r for r in results if not r["ok"]]
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if summary_path:
        lines = ["### 🩺 CoH3 Brasil — Health-Check Diário", "", "| Recurso | Status | Idade | Detalhe |", "|---|---|---|---|"]
        for r in results:
            status_txt = "✅ OK" if r["ok"] else "❌ ALERTA"
            age_txt = f"{r['age_hours']}h" if r["age_hours"] is not None else "—"
            lines.append(f"| `{r['name']}` | {status_txt} | {age_txt} | {r['reason']} |")
        with Path(summary_path).open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    if failures and send_alert:
        wh = os.environ.get("DISCORD_RANKING_WEBHOOK_URL", "").strip()
        if wh:
            try:
                _send_discord_alert(wh, failures)
            except Exception as exc:
                logger.warning("Falha ao enviar alerta Discord: %s", redact_secrets(exc))

    for r in results:
        level = logging.INFO if r["ok"] else logging.ERROR
        logger.log(level, "%s %s (%s)", "OK" if r["ok"] else "FAIL", r["name"], r["reason"])

    return results, failures


def _write_audit_summary(errors: list[dict[str, str]], warnings: list[dict[str, str]]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    lines = ["### 🔎 CoH3 Brasil — Auditoria de Invariantes do Ranking", ""]
    lines.append(f"- Erros críticos: **{len(errors)}**")
    lines.append(f"- Avisos: **{len(warnings)}**")
    if errors:
        lines.extend(["", "| Check | Erro |", "|---|---|"])
        for e in errors[:20]:
            lines.append(f"| `{e['check']}` | {e['detail']} |")
    if warnings:
        lines.extend(["", "| Check | Aviso |", "|---|---|"])
        for w in warnings[:20]:
            lines.append(f"| `{w['check']}` | {w['detail']} |")
    with Path(summary_path).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Health-check e auditoria de invariantes dos rankings CoH3 Brasil")
    parser.add_argument("--audit-only", action="store_true", help="Executa apenas a auditoria offline dos JSONs locais")
    parser.add_argument("--data-dir", type=Path, default=None, help="Diretório dos JSONs de ranking (padrão: ranking/)")
    parser.add_argument("--strict-warnings", action="store_true", help="Retorna código 1 também para avisos")
    args = parser.parse_args(argv)

    if args.audit_only:
        target_dir = args.data_dir or Path(__file__).resolve().parent
        errors, warnings = audit_ranking_invariants(target_dir)
        _write_audit_summary(errors, warnings)
        for w in warnings:
            logger.warning("[WARN] %s: %s", w["check"], w["detail"])
        for e in errors:
            logger.error("[ERR] %s: %s", e["check"], e["detail"])
        logger.info("Auditoria concluída em %s: %d erro(s), %d aviso(s).", target_dir, len(errors), len(warnings))
        if errors or (args.strict_warnings and warnings):
            return 1
        return 0

    _, failures = run_health_check()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
