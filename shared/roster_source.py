"""Carregador canônico e validador de paridade da base única `shared/players_roster.json`.

Garante que todos os módulos do monorepo (Radar, Tracker, Ranking, Scheduler) e o portal
(`portal_data/players_roster.json` -> discordveteranos.com.br) consumam exatamente a mesma
lista de Veteranos, `profile_id`, `steam_id` e `original_alias`, eliminando edições manuais
em múltiplos arquivos e bloqueando qualquer divergência no CI.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from shared.paths import PLAYERS_ROSTER_PATH, PORTAL_DATA_DIR, REPO_ROOT

MAX_CANONICAL_ROSTER_BYTES = 256 * 1024


def load_canonical_roster_doc(roster_path: Path = PLAYERS_ROSTER_PATH) -> dict[str, Any]:
    """Lê e valida a estrutura básica de `shared/players_roster.json`."""
    if not roster_path.is_file() or roster_path.is_symlink():
        raise FileNotFoundError(f"Base canônica de roster ausente ou inválida: {roster_path}")
    size = roster_path.stat().st_size
    if size > MAX_CANONICAL_ROSTER_BYTES:
        raise ValueError(f"Base canônica de roster excede limite ({size} > {MAX_CANONICAL_ROSTER_BYTES} bytes).")
    data = json.loads(roster_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("veteranos"), list) or not data["veteranos"]:
        raise ValueError("Formato inválido em shared/players_roster.json (lista 'veteranos' ausente ou vazia).")
    return data


def _extract_vet_tuples(
    rows: list[dict[str, Any]],
    *,
    only_in_ranking: bool = False,
) -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        if only_in_ranking and row.get("in_ranking", True) is False:
            continue
        pid = int(row.get("profile_id", 0) or 0)
        if pid <= 0:
            continue
        sid = str(row.get("steam_id") or "").replace("/steam/", "").strip()
        alias = str(row.get("original_alias") or row.get("alias") or "").strip()
        out[pid] = (sid, alias)
    return out


def _diff_vet_maps(
    label: str,
    expected: dict[int, tuple[str, str]],
    actual: dict[int, tuple[str, str]],
) -> list[str]:
    errors: list[str] = []
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        sample = ", ".join(f"{pid} ({expected[pid][1]})" for pid in missing[:5])
        more = f" +{len(missing) - 5}" if len(missing) > 5 else ""
        errors.append(f"{label}: ausente(s) {len(missing)} profile_id(s): {sample}{more}")
    if extra:
        sample = ", ".join(f"{pid} ({actual[pid][1]})" for pid in extra[:5])
        more = f" +{len(extra) - 5}" if len(extra) > 5 else ""
        errors.append(f"{label}: excedente(s) {len(extra)} profile_id(s): {sample}{more}")
    for pid in sorted(set(expected) & set(actual)):
        exp_sid, exp_alias = expected[pid]
        act_sid, act_alias = actual[pid]
        if exp_sid and act_sid and exp_sid != act_sid:
            errors.append(f"{label}: pid={pid} steam_id divergente ({act_sid!r} != {exp_sid!r})")
        if exp_alias != act_alias:
            errors.append(f"{label}: pid={pid} original_alias divergente ({act_alias!r} != {exp_alias!r})")
    return errors


def _probe_module_roster(repo_root: Path, subdir: str, code: str) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else str(repo_root)
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(repo_root / subdir),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0:
        err_tail = (res.stderr or res.stdout or "").strip().splitlines()[-3:]
        raise RuntimeError(f"Falha ao inspecionar {subdir}: {' | '.join(err_tail)}")
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError(f"Saída vazia ao inspecionar {subdir}")
    return json.loads(lines[-1])


def validate_monorepo_roster_parity(
    repo_root: Path = REPO_ROOT,
    *,
    roster_path: Path | None = None,
    portal_roster_path: Path | None = None,
) -> tuple[list[str], dict[str, int]]:
    """
    Valida paridade estrita de `shared/players_roster.json` com:
      1. `portal_data/players_roster.json`
      2. `radar/steam_presence.py` (`CORE_BR_ROSTER` e `_FALLBACK_CORE_BR_ROSTER`)
      3. `ranking/roster.py` (`CORE_BR_ROSTER` e `FALLBACK_CORE_BR_ROSTER`)
      4. `tracker/relic_api.py` (`CORE_BR_ROSTER` e `FALLBACK_CORE_BR_ROSTER`)
      5. `scheduler/precheck.py` (`MONITORED_PROFILES`, `FALLBACK_MONITORED_PROFILES`, `FALLBACK_STEAM_ID_TO_PID`)

    Retorna `(errors, summary_counts)`.
    """
    canonical_path = roster_path or (repo_root / "shared" / "players_roster.json")
    portal_path = portal_roster_path or (repo_root / "portal_data" / "players_roster.json")

    errors: list[str] = []
    canonical_doc = load_canonical_roster_doc(canonical_path)
    expected_all = _extract_vet_tuples(canonical_doc["veteranos"], only_in_ranking=False)
    expected_ranking = _extract_vet_tuples(canonical_doc["veteranos"], only_in_ranking=True)
    summary: dict[str, int] = {
        "shared_veteranos": len(expected_all),
        "shared_ranking_veteranos": len(expected_ranking),
        "shared_monitorados": len(canonical_doc.get("monitorados") or []),
        "shared_emigrados": len(canonical_doc.get("outros_br_emigrados") or []),
    }

    # 1. Paridade com portal_data/players_roster.json
    if not portal_path.is_file() or portal_path.is_symlink():
        errors.append(f"portal_data/players_roster.json ausente ou inválido ({portal_path}). Rode `python3 coh3.py sync-portal`.")
    else:
        try:
            portal_doc = json.loads(portal_path.read_text(encoding="utf-8"))
            if portal_doc != canonical_doc:
                portal_vets = _extract_vet_tuples(portal_doc.get("veteranos") or [], only_in_ranking=False)
                vet_diffs = _diff_vet_maps("portal_data/players_roster.json", expected_all, portal_vets)
                if vet_diffs:
                    errors.extend(vet_diffs)
                else:
                    errors.append(
                        "portal_data/players_roster.json difere de shared/players_roster.json "
                        "(monitorados/emigrados/metadados). Rode `python3 coh3.py sync-portal`."
                    )
            summary["portal_veteranos"] = len(portal_doc.get("veteranos") or [])
        except Exception as exc:
            errors.append(f"Falha ao ler portal_data/players_roster.json: {exc}")

    # 2..5. Paridade com os 4 módulos Python do monorepo (em subprocessos isolados)
    probes: list[tuple[str, str, str, dict[int, tuple[str, str]]]] = [
        (
            "radar/steam_presence.py",
            "radar",
            (
                "import json, steam_presence as m; "
                "ser=lambda rs: {str(int(r['profile_id'])): [str(r.get('steam_id','')), str(r.get('original_alias',''))] for r in rs}; "
                "print(json.dumps({'active': ser(m.CORE_BR_ROSTER), 'fallback': ser(m._FALLBACK_CORE_BR_ROSTER)}))"
            ),
            expected_all,
        ),
        (
            "ranking/roster.py",
            "ranking",
            (
                "import json, roster as m; "
                "ser=lambda rs: {str(int(r['profile_id'])): [str(r.get('steam_id','')), str(r.get('original_alias',''))] for r in rs}; "
                "print(json.dumps({'active': ser(m.CORE_BR_ROSTER), 'fallback': ser(m.FALLBACK_CORE_BR_ROSTER)}))"
            ),
            expected_ranking,
        ),
        (
            "tracker/relic_api.py",
            "tracker",
            (
                "import json, relic_api as m; "
                "ser=lambda rs: {str(int(r['profile_id'])): [str(r.get('steam_id','')), str(r.get('original_alias',''))] for r in rs}; "
                "print(json.dumps({'active': ser(m.CORE_BR_ROSTER), 'fallback': ser(m.FALLBACK_CORE_BR_ROSTER)}))"
            ),
            expected_all,
        ),
        (
            "scheduler/precheck.py",
            "scheduler",
            (
                "import json, precheck as m; "
                "sid_by_pid={int(pid): str(sid) for sid, pid in m.FALLBACK_STEAM_ID_TO_PID.items()}; "
                "ser=lambda ps: {str(int(pid)): [sid_by_pid.get(int(pid), ''), str(alias)] for pid, alias in ps}; "
                "print(json.dumps({'active': ser(m.MONITORED_PROFILES), 'fallback': ser(m.FALLBACK_MONITORED_PROFILES)}))"
            ),
            expected_all,
        ),
    ]

    for label, subdir, code, expected_map in probes:
        if not (repo_root / subdir).is_dir():
            continue
        try:
            payload = _probe_module_roster(repo_root, subdir, code)
            for key in ("active", "fallback"):
                raw_map = payload.get(key) or {}
                actual_map = {int(k): (str(v[0]), str(v[1])) for k, v in raw_map.items()}
                errors.extend(_diff_vet_maps(f"{label} ({key})", expected_map, actual_map))
            summary[f"{subdir}_veteranos"] = len(payload.get("active") or {})
        except Exception as exc:
            errors.append(f"{label}: {exc}")

    return errors, summary
