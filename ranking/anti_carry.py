"""Sistema Anti-Carry v5 calibrado, compartilhado entre o Ranking Unificado BR e os Campeões BR por Battlegroup.

Objetivo:
  Evitar que jogadores com ELO ou aproveitamento inflados por parceiros/smurfs muito mais fortes
  em filas de equipe (2v2, 3v3, 4v4) sejam promovidos acima de peso-pesados reais, preservando
  integralmente:
    1) Desempenho solo em 1v1 (nunca sofre penalização anti-carry);
    2) Carregadores comprovados em equipe (aliados mais fracos + liderança de dano OU suporte/mapa + blindados);
    3) Paridade solo no 1v1 (quem prova o mesmo nível sozinho no 1v1 sem dependência de time fechado).

Melhorias do v5 calibrado:
  1) Cobertura de times arranjados 3v3 e 4v4 (além do 2v2);
  2) Separação do ally_elo_gap em vitórias vs derrotas (elimina efeito lavagem de derrotas solo);
  3) Calibração justa para quem não joga 1v1 (com guarda contra falsos positivos);
  4) Índice de contribuição com suporte/controle de mapa (pcap_vs_enemy) e blindados (veh_kd);
  5) Decaimento temporal exponencial por recência (meia-vida de 35 dias);
  6) Detecção comportamental de smurfs não catalogadas (aliado com ELO menor causando >=1.45x dano e abates).
"""

from __future__ import annotations

import json
import math
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from roster import CORE_BR_ROSTER, MANUAL_OTHER_BR_ALIASES, extract_smurf_owner
from security import strip_unsafe_chars

ANTI_CARRY_VERSION = "v5_calibrated_anticarry"

# Offset equivalente de ELO por modo (1v1 = referência; 2v2 leve desconto; 3v3/4v4 mais inflacionados)
MODE_ELO_OFFSET: dict[str, float] = {
    "1v1": 0.0,
    "2v2": -20.0,
    "3v3": -165.0,
    "4v4": -285.0,
}

# Pesos de combate por modo (1v1/2v2 pesam mais do que 3v3/4v4)
MODE_COMBAT_WEIGHT: dict[str, float] = {
    "1v1": 1.00,
    "2v2": 0.90,
    "3v3": 0.55,
    "4v4": 0.35,
}

# Decaimento temporal exponencial (v5): partidas recentes pesam mais
RECENCY_HALF_LIFE_DAYS = 35.0
RECENCY_MIN_WEIGHT = 0.15

# Heurística comportamental de smurf não catalogada (v5)
UNKNOWN_SMURF_DMG_RATIO = 1.45
UNKNOWN_SMURF_KILL_RATIO = 1.45

# Pesos de times arranjados 3v3/4v4 (v5)
ARRANGED_MODE_WEIGHT: dict[str, float] = {
    "2v2": 1.00,
    "3v3": 0.75,
    "4v4": 0.60,
}

# Regras compartilhadas para detecção de upsets reais e partidas carregadas
UPSET_MIN_ELO_GAP = 15.0
UPSET_MAX_TEAM_CARRY_GAP = 25.0
UPSET_MIN_ENEMY_ADJ_ELO = 1350.0
UPSET_MAX_ALLY_CARRY_GAP = 70.0

# Contas Smurf conhecidas da comunidade BR (usadas para resolver o ELO real do dono ao detectar carry)
KNOWN_SMURF_PIDS: dict[int, str] = {
    1333418: "Chacineiro",      # Charles Bronson
    1390350: "Chacineiro",      # TearsInTheRain
    1423426: "arc",             # geladeira velha
    1487738: "arc",             # Državljan H
    1482961: "arc",             # Vog
    557890: "Gabe",             # gabe44arg
    1318162: "General Winter",  # Smurf 1
    1297821: "General Winter",  # Smurf 2
    1297853: "Alekel",          # Shadow
    1297804: "『V』SKOBADARK",  # Leite Moço
    1076221: "Colossus",        # Lucielle
    720147: "icemaker",         # アリス
    58933: "icemaker",          # Mister "Generic"
    1292305: "rafaeldjx",       # rafaeldjx42
    1467829: "Xampoo",          # XAMPUZINHO
    1213403: "Baldi",           # KV1
}


def recency_weight(completion_ts: float | int | None, now_ts: float | None = None) -> float:
    """Calcula peso exponencial por recência (meia-vida de 35 dias, piso 0.15)."""
    if completion_ts is None or now_ts is None:
        return 1.0
    ts = float(completion_ts or 0.0)
    ref = float(now_ts or 0.0)
    if ts <= 0.0 or ref <= 0.0:
        return 1.0
    age_days = max(0.0, (ref - ts) / 86400.0)
    return max(RECENCY_MIN_WEIGHT, math.pow(0.5, age_days / RECENCY_HALF_LIFE_DAYS))


def load_arranged_3v3_4v4_teams(base_dir: Path) -> list[dict[str, Any]]:
    """Carrega com segurança os times arranjados 3v3 e 4v4 locais para cobertura anti-carry v5."""
    teams_out: list[dict[str, Any]] = []
    for mode, filename in (("3v3", "times_arranjados_3v3_br.json"), ("4v4", "times_arranjados_4v4_br.json")):
        fp = base_dir / filename
        if not fp.is_file() or fp.is_symlink():
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        raw_teams = doc.get("teams") if isinstance(doc, dict) else None
        if not isinstance(raw_teams, list):
            continue
        for t in raw_teams:
            if not isinstance(t, dict) or t.get("has_smurf"):
                continue
            item = dict(t)
            item["mode"] = str(t.get("mode") or mode).lower()
            teams_out.append(item)
    return teams_out


def extract_player_best_adj_elo(player: dict[str, Any] | None) -> float:
    """Extrai o melhor ELO ajustado por modo de um registro (compatível com Battlegroups e Ranking Unificado)."""
    if not isinstance(player, dict):
        return 0.0
    direct = float(player.get("global_best_adj_elo") or 0.0)
    if direct > 0.0:
        return direct

    best = 0.0
    for bucket_key in ("modes", "inactive_modes"):
        bucket = player.get(bucket_key)
        if not isinstance(bucket, dict):
            continue
        for st in bucket.values():
            if not isinstance(st, dict):
                continue
            mode = str(st.get("mode") or "").lower()
            elo = float(st.get("elo") or st.get("rating") or 0.0)
            games = int(st.get("wins", 0) or 0) + int(st.get("losses", 0) or 0)
            if elo >= 500.0 and games >= 8 and mode in MODE_ELO_OFFSET:
                adj = elo + MODE_ELO_OFFSET[mode]
                if adj > best:
                    best = adj

    mode_max = player.get("mode_max_elos")
    if isinstance(mode_max, dict):
        for mode, elo_v in mode_max.items():
            m = str(mode).lower()
            elo = float(elo_v or 0.0)
            if elo >= 500.0 and m in MODE_ELO_OFFSET:
                adj = elo + MODE_ELO_OFFSET[m]
                if adj > best:
                    best = adj

    queues = player.get("queues")
    if isinstance(queues, dict):
        for kq, q in queues.items():
            if not isinstance(q, dict) or ":" not in str(kq):
                continue
            m = str(kq).split(":")[1].lower()
            elo = float(q.get("rating") or 0.0)
            games = int(q.get("games") or 0)
            if elo >= 500.0 and games >= 8 and m in MODE_ELO_OFFSET:
                adj = elo + MODE_ELO_OFFSET[m]
                if adj > best:
                    best = adj

    return best


def extract_player_best_1v1(player: dict[str, Any] | None, min_games: int = 8) -> int:
    """Extrai o maior ELO 1v1 calibrado de um jogador (compatível com Battlegroups e Ranking Unificado)."""
    if not isinstance(player, dict):
        return 0
    best = 0

    mode_max = player.get("mode_max_elos")
    if isinstance(mode_max, dict) and int(mode_max.get("1v1") or 0) > 0:
        best = max(best, int(mode_max["1v1"]))

    for bucket_key in ("modes", "inactive_modes"):
        bucket = player.get(bucket_key)
        if not isinstance(bucket, dict):
            continue
        for st in bucket.values():
            if not isinstance(st, dict):
                continue
            if str(st.get("mode") or "").lower() != "1v1":
                continue
            elo = int(round(float(st.get("elo") or st.get("rating") or 0.0)))
            games = int(st.get("wins", 0) or 0) + int(st.get("losses", 0) or 0)
            if elo >= 500 and games >= min_games and elo > best:
                best = elo

    queues = player.get("queues")
    if isinstance(queues, dict):
        for kq, q in queues.items():
            if not isinstance(q, dict) or not str(kq).endswith(":1v1"):
                continue
            elo = int(round(float(q.get("rating") or 0.0)))
            games = int(q.get("games") or 0)
            if elo >= 500 and games >= min_games and elo > best:
                best = elo

    return best


def resolve_smurf_owner_name(pid: int, rec: dict[str, Any]) -> str:
    if pid in KNOWN_SMURF_PIDS:
        return KNOWN_SMURF_PIDS[pid]
    explicit = str(rec.get("smurf_of") or "").strip()
    if explicit:
        return strip_unsafe_chars(explicit)[:40]
    alias = str(rec.get("original_alias") or rec.get("roster_alias") or rec.get("alias") or "")
    return extract_smurf_owner(alias, pin_alias=bool(rec.get("is_smurf") or rec.get("pin_alias")))


def build_smurf_owner_maps(
    players_by_pid: dict[int, dict[str, Any]],
    peer_adj_elos: dict[int, float] | None = None,
) -> tuple[dict[int, int], dict[int, float]]:
    """Mapeia `smurf_pid -> owner_pid` e `smurf_pid -> ELO real do dono` para detecção anti-carry."""
    peer_elos = peer_adj_elos or {}
    name_to_pid: dict[str, int] = {}

    for row in (*CORE_BR_ROSTER, *MANUAL_OTHER_BR_ALIASES):
        rpid = int(row.get("profile_id") or 0)
        if rpid <= 0 or rpid in KNOWN_SMURF_PIDS:
            continue
        if resolve_smurf_owner_name(rpid, row):
            continue
        for raw_name in (
            str(row.get("original_alias") or ""),
            *[str(k) for k in (row.get("known_aliases") or [])],
        ):
            clean = strip_unsafe_chars(raw_name).replace("(Principal)", "").strip()
            if clean:
                name_to_pid.setdefault(clean.casefold(), rpid)

    for pid, p in players_by_pid.items():
        if resolve_smurf_owner_name(int(pid), p):
            continue
        for raw_name in (
            str(p.get("original_alias") or ""),
            str(p.get("roster_alias") or ""),
            str(p.get("alias") or ""),
            str(p.get("live_alias") or ""),
            *[str(k) for k in (p.get("known_aliases") or [])],
        ):
            clean = strip_unsafe_chars(raw_name).replace("(Principal)", "").strip()
            if clean:
                name_to_pid[clean.casefold()] = int(pid)

    smurf_to_owner: dict[int, int] = {}
    smurf_to_elo: dict[int, float] = {}

    def _register_smurf(spid: int, owner_name: str) -> None:
        clean_owner = strip_unsafe_chars(owner_name).replace("(Principal)", "").strip().casefold()
        if not clean_owner:
            return
        opid = name_to_pid.get(clean_owner)
        if not opid or opid == spid:
            return
        smurf_to_owner[spid] = opid
        owner_elo = max(
            extract_player_best_adj_elo(players_by_pid.get(opid)),
            float(peer_elos.get(opid) or 0.0),
        )
        if owner_elo >= 500.0:
            smurf_to_elo[spid] = round(owner_elo + 20.0, 1)

    for spid, owner_name in KNOWN_SMURF_PIDS.items():
        _register_smurf(int(spid), owner_name)
    for pid, p in players_by_pid.items():
        owner_name = resolve_smurf_owner_name(int(pid), p)
        if owner_name:
            _register_smurf(int(pid), owner_name)

    return smurf_to_owner, smurf_to_elo


def evaluate_match_ally_carry(
    *,
    mode: str,
    my_elo: float,
    my_dmg: float,
    my_kills: float,
    other_ally_elos: list[float],
    other_ally_dmgs: list[float],
    other_ally_kills: list[float],
    won: int | None = None,
    other_ally_stats: list[tuple[float, float, float]] | None = None,
) -> tuple[float, float, float, int]:
    """Avalia gap de ELO dos aliados (smurf-aware + heurística comportamental v5) e contribuição relativa."""
    ally_elo_gap = 0.0
    dmg_vs_ally = 1.0
    kills_vs_ally = 1.0
    carried_match = 0
    suspected_unknown_smurf = False

    if mode != "1v1":
        eff_ally_elos = list(other_ally_elos)
        # v5 Regra 6: detecta aliado com ELO abaixo do jogador que entrega >=1.45x dano E >=1.45x abates
        if my_elo >= 500.0 and (won is None or int(won) == 1) and my_dmg > 0.0 and my_kills > 0.0:
            ally_tuples: list[tuple[float, float, float]] = []
            if other_ally_stats:
                ally_tuples = list(other_ally_stats)
            elif len(other_ally_elos) == 1 and len(other_ally_dmgs) == 1 and len(other_ally_kills) == 1:
                ally_tuples = [(other_ally_elos[0], other_ally_dmgs[0], other_ally_kills[0])]

            if ally_tuples:
                adjusted_elos: list[float] = []
                for a_elo, a_dmg, a_kills in ally_tuples:
                    if a_elo < 500.0:
                        continue
                    is_smurf_like = (
                        a_elo < my_elo - 15.0
                        and a_dmg >= my_dmg * UNKNOWN_SMURF_DMG_RATIO
                        and a_kills >= my_kills * UNKNOWN_SMURF_KILL_RATIO
                    )
                    if is_smurf_like:
                        suspected_unknown_smurf = True
                        adjusted_elos.append(my_elo)
                    else:
                        adjusted_elos.append(a_elo)
                if adjusted_elos:
                    eff_ally_elos = adjusted_elos

        if eff_ally_elos and my_elo >= 500.0:
            ally_elo_gap = max(-500.0, min(500.0, (sum(eff_ally_elos) / len(eff_ally_elos)) - my_elo))
        if other_ally_dmgs:
            avg_ally_dmg = sum(other_ally_dmgs) / len(other_ally_dmgs)
            if avg_ally_dmg > 0.0:
                dmg_vs_ally = max(0.25, min(3.0, max(0.0, my_dmg) / avg_ally_dmg))
        if other_ally_kills:
            avg_ally_kills = sum(other_ally_kills) / len(other_ally_kills)
            if avg_ally_kills > 0.0:
                kills_vs_ally = max(0.25, min(3.0, max(0.0, my_kills) / avg_ally_kills))
        if (
            ally_elo_gap >= 85.0
            or (ally_elo_gap >= 40.0 and dmg_vs_ally < 0.95)
            or (dmg_vs_ally < 0.78 and kills_vs_ally < 0.85)
            or (suspected_unknown_smurf and dmg_vs_ally < 0.85)
        ):
            carried_match = 1
    return round(ally_elo_gap, 1), round(dmg_vs_ally, 3), round(kills_vs_ally, 3), carried_match


def _resolve_recency_anchor(items: list[dict[str, Any]], now_ts: float | None) -> float | None:
    if now_ts is not None and float(now_ts) > 0.0:
        return float(now_ts)
    max_ts = max((float(x.get("completion_ts") or 0.0) for x in items), default=0.0)
    return max_ts if max_ts > 0.0 else None


def _item_weight(item: dict[str, Any], ref_now: float | None) -> float:
    base_w = MODE_COMBAT_WEIGHT.get(str(item.get("mode") or ""), 0.5)
    return base_w * recency_weight(item.get("completion_ts"), ref_now)


def blend_team_ally_elo_gap(
    team_items: list[dict[str, Any]],
    now_ts: float | None = None,
) -> float:
    """Combina média ponderada por modo×recência (50%) + mediana (50%) do ally_elo_gap."""
    if not team_items:
        return 0.0
    ref_now = _resolve_recency_anchor(team_items, now_ts)
    num = 0.0
    den = 0.0
    vals: list[float] = []
    for x in team_items:
        v = float(x.get("ally_elo_gap") or 0.0)
        w = _item_weight(x, ref_now)
        num += w * v
        den += w
        vals.append(v)
    wavg = (num / den) if den > 0.0 else 0.0
    med = statistics.median(vals) if vals else 0.0
    return 0.50 * wavg + 0.50 * med


def weighted_combat_avg(
    items: list[dict[str, Any]],
    key: str,
    default: float = 0.0,
    now_ts: float | None = None,
) -> float:
    """Média ponderada por modo de combate × recência (meia-vida 35d), preservando `default`."""
    if not items:
        return default
    ref_now = _resolve_recency_anchor(items, now_ts)
    num = 0.0
    den = 0.0
    for x in items:
        w = _item_weight(x, ref_now)
        raw_val = x.get(key)
        val = default if raw_val is None else float(raw_val)
        num += w * val
        den += w
    return (num / den) if den > 0.0 else default


def summarize_team_carry_from_rows(
    rows: list[dict[str, Any]],
    now_ts: float | None = None,
) -> dict[int, dict[str, Any]]:
    """Agrega telemetria anti-carry v5 (recência 35d, vitórias vs derrotas, suporte/blindados) por jogador."""
    by_pid: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if str(r.get("mode") or "") != "1v1":
            by_pid[int(r["profile_id"])].append(r)

    out: dict[int, dict[str, Any]] = {}
    for pid, team_items in by_pid.items():
        if not team_items:
            continue
        ref_now = _resolve_recency_anchor(team_items, now_ts)
        win_items = [x for x in team_items if x.get("won") is not None and int(x.get("won") or 0) == 1]
        loss_items = [x for x in team_items if x.get("won") is not None and int(x.get("won") or 0) == 0]
        avg_gap = blend_team_ally_elo_gap(team_items, now_ts=ref_now)
        win_gap = blend_team_ally_elo_gap(win_items, now_ts=ref_now) if win_items else avg_gap
        loss_gap = blend_team_ally_elo_gap(loss_items, now_ts=ref_now) if loss_items else avg_gap
        out[pid] = {
            "team_n": len(team_items),
            "win_team_n": len(win_items),
            "loss_team_n": len(loss_items),
            "avg_ally_elo_gap": round(avg_gap, 1),
            "win_ally_elo_gap": round(win_gap, 1),
            "loss_ally_elo_gap": round(loss_gap, 1),
            "avg_dmg_vs_ally": round(weighted_combat_avg(team_items, "dmg_vs_ally", 1.0, now_ts=ref_now), 3),
            "avg_kills_vs_ally": round(weighted_combat_avg(team_items, "kills_vs_ally", 1.0, now_ts=ref_now), 3),
            "avg_pcap_vs_enemy": round(weighted_combat_avg(team_items, "pcap_vs_enemy", 1.0, now_ts=ref_now), 3),
            "avg_veh_kd": round(weighted_combat_avg(team_items, "veh_kd", 1.0, now_ts=ref_now), 3),
            "carried_match_rate": round(weighted_combat_avg(team_items, "carried_match", 0.0, now_ts=ref_now), 3),
        }
    return out


def build_peer_elo_hints_from_combat_rows(
    combat_rows: list[dict[str, Any]],
) -> tuple[dict[int, float], dict[int, int]]:
    """Extrai hints de ELO ajustado e 1v1 dos jogadores BR presentes em `bg_combat_matches`."""
    adj_elos: dict[int, float] = {}
    elo_1v1: dict[int, int] = {}
    for r in combat_rows:
        pid = int(r.get("profile_id") or 0)
        my_elo = float(r.get("my_elo") or 0.0)
        mode = str(r.get("mode") or "").lower()
        if pid <= 0 or my_elo < 500.0 or mode not in MODE_ELO_OFFSET:
            continue
        adj = my_elo + MODE_ELO_OFFSET[mode]
        if adj > adj_elos.get(pid, 0.0):
            adj_elos[pid] = adj
        if mode == "1v1" and int(round(my_elo)) > elo_1v1.get(pid, 0):
            elo_1v1[pid] = int(round(my_elo))
    return adj_elos, elo_1v1


def compute_team_carry_profiles(
    arranged_pairs: list[tuple[int, int, int]],
    players_by_pid: dict[int, dict[str, Any]],
    smurf_owner_map: dict[int, int] | None = None,
    peer_adj_elos: dict[int, float] | None = None,
    peer_1v1_elos: dict[int, int] | None = None,
    arranged_teams_3v34v4: list[dict[str, Any]] | None = None,
) -> dict[int, dict[str, Any]]:
    """Mede dependência histórica em times arranjados 2v2, 3v3 e 4v4 (v5)."""
    if not arranged_pairs and not arranged_teams_3v34v4:
        return {}
    smurf_map = smurf_owner_map or {}
    p_adj = peer_adj_elos or {}
    p_1v1 = peer_1v1_elos or {}

    def _true_adj(pid: int) -> float:
        opid = smurf_map.get(pid, pid)
        return max(
            extract_player_best_adj_elo(players_by_pid.get(opid)),
            float(p_adj.get(opid) or 0.0),
        )

    def _best_1v1(pid: int) -> int:
        opid = smurf_map.get(pid, pid)
        return max(
            extract_player_best_1v1(players_by_pid.get(opid)),
            int(p_1v1.get(opid) or 0),
        )

    acc_2v2: dict[int, dict[str, Any]] = {}
    for p1, p2, won in arranged_pairs:
        w = 1 if int(won or 0) == 1 else 0
        for me, mate in ((int(p1), int(p2)), (int(p2), int(p1))):
            if me not in players_by_pid:
                continue
            if resolve_smurf_owner_name(me, players_by_pid[me]):
                continue
            s = acc_2v2.setdefault(
                me,
                {"tot": 0, "wins": 0, "carry_g": 0, "carry_w": 0, "smurf_g": 0, "gaps": []},
            )
            s["tot"] += 1
            s["wins"] += w
            my_adj = _true_adj(me)
            mate_adj = _true_adj(mate)
            my_1v1 = _best_1v1(me)
            mate_1v1 = _best_1v1(mate)
            gap_adj = (mate_adj - my_adj) if (mate_adj > 0.0 and my_adj > 0.0) else 0.0
            gap_1v1 = (mate_1v1 - my_1v1) if (mate_1v1 > 0 and my_1v1 > 0) else 0.0
            if mate_adj > 0.0 and my_adj > 0.0:
                s["gaps"].append(gap_adj)
            is_smurf_carry = (mate in smurf_map) and (gap_adj >= 60.0 or gap_1v1 >= 120.0)
            is_heavy_carry = (gap_adj >= 90.0) or (gap_1v1 >= 150.0) or is_smurf_carry
            if is_heavy_carry:
                s["carry_g"] += 1
                s["carry_w"] += w
            if is_smurf_carry:
                s["smurf_g"] += 1

    # v5 Regra 1: cobertura de times arranjados 3v3 e 4v4
    acc_3v4: dict[int, dict[str, Any]] = {}
    for team in (arranged_teams_3v34v4 or []):
        if not isinstance(team, dict) or team.get("has_smurf"):
            continue
        t_mode = str(team.get("mode") or "3v3").lower()
        if t_mode not in ("3v3", "4v4"):
            continue
        tot_g = int(team.get("total") or 0)
        if tot_g < 10:
            continue
        members = team.get("players") or []
        pids = [int(m.get("profile_id") or 0) for m in members if isinstance(m, dict) and int(m.get("profile_id") or 0) > 0]
        if len(pids) < 2:
            continue
        w_mode = ARRANGED_MODE_WEIGHT.get(t_mode, 0.65)
        for me in pids:
            if me not in players_by_pid:
                continue
            if resolve_smurf_owner_name(me, players_by_pid[me]):
                continue
            my_adj = _true_adj(me)
            if my_adj < 500.0:
                continue
            mate_adjs = [_true_adj(mp) for mp in pids if mp != me and _true_adj(mp) >= 500.0]
            if not mate_adjs:
                continue
            avg_mate_adj = sum(mate_adjs) / len(mate_adjs)
            gap_adj = avg_mate_adj - my_adj
            has_smurf_mate = any(mp in smurf_map for mp in pids if mp != me)
            is_carried_squad = gap_adj >= 85.0 or (has_smurf_mate and gap_adj >= 55.0)
            s3 = acc_3v4.setdefault(
                me,
                {"tot": 0, "tot_w": 0.0, "carry_g": 0, "carry_w": 0.0, "gap_num": 0.0, "gap_den": 0.0},
            )
            eff_g = float(tot_g) * w_mode
            s3["tot"] += tot_g
            s3["tot_w"] += eff_g
            s3["gap_num"] += gap_adj * eff_g
            s3["gap_den"] += eff_g
            if is_carried_squad:
                s3["carry_g"] += tot_g
                s3["carry_w"] += eff_g

    all_pids = set(acc_2v2.keys()) | set(acc_3v4.keys())
    out: dict[int, dict[str, Any]] = {}
    for pid in all_pids:
        s2 = acc_2v2.get(pid)
        s3 = acc_3v4.get(pid)
        tot_2 = int(s2["tot"]) if s2 else 0
        tot_3 = int(s3["tot"]) if s3 else 0
        if tot_2 < 12 and tot_3 < 10:
            continue

        if s2 and tot_2 >= 12:
            cg2 = int(s2["carry_g"])
            sg2 = tot_2 - cg2
            wr_c = (s2["carry_w"] / cg2) if cg2 > 0 else 0.0
            wr_s = ((s2["wins"] - s2["carry_w"]) / sg2) if sg2 > 0 else 0.0
            share_2 = cg2 / tot_2
            smurf_g = int(s2["smurf_g"])
            wr_lift = (wr_c - wr_s) if (cg2 >= 5 and sg2 >= 5) else 0.0
            avg_gap_2 = (sum(s2["gaps"]) / len(s2["gaps"])) if s2["gaps"] else 0.0
        else:
            share_2 = 0.0
            smurf_g = 0
            wr_c = 0.0
            wr_s = 0.0
            wr_lift = 0.0
            avg_gap_2 = 0.0

        if s3 and tot_3 >= 10 and s3["tot_w"] > 0.0:
            share_3 = s3["carry_w"] / s3["tot_w"]
            avg_gap_3 = s3["gap_num"] / s3["gap_den"] if s3["gap_den"] > 0.0 else 0.0
            cg3 = int(s3["carry_g"])
        else:
            share_3 = 0.0
            avg_gap_3 = 0.0
            cg3 = 0

        tot_team = (tot_2 if tot_2 >= 12 else 0) + (tot_3 if tot_3 >= 10 else 0)
        tot_carry_team = ((int(s2["carry_g"]) if (s2 and tot_2 >= 12) else 0) + cg3)
        carry_team_share = (tot_carry_team / tot_team) if tot_team > 0 else 0.0

        out[pid] = {
            "tot_2v2": tot_2 if tot_2 >= 12 else 0,
            "carry_2v2_share": round(share_2, 4),
            "smurf_carry_games": smurf_g,
            "wr_with_carry": round(wr_c, 4),
            "wr_without_carry": round(wr_s, 4),
            "carry_wr_lift": round(wr_lift, 4),
            "avg_2v2_mate_gap": round(avg_gap_2, 1),
            "tot_3v4": tot_3 if tot_3 >= 10 else 0,
            "carry_3v4_games": cg3,
            "carry_3v4_share": round(share_3, 4),
            "avg_3v4_mate_gap": round(avg_gap_3, 1),
            "tot_team": tot_team,
            "carry_team_share": round(carry_team_share, 4),
        }
    return out


def compute_2v2_carry_profiles(
    arranged_pairs: list[tuple[int, int, int]],
    players_by_pid: dict[int, dict[str, Any]],
    smurf_owner_map: dict[int, int] | None = None,
    peer_adj_elos: dict[int, float] | None = None,
    peer_1v1_elos: dict[int, int] | None = None,
    arranged_teams_3v34v4: list[dict[str, Any]] | None = None,
) -> dict[int, dict[str, Any]]:
    """Alias retrocompatível para `compute_team_carry_profiles`."""
    return compute_team_carry_profiles(
        arranged_pairs,
        players_by_pid,
        smurf_owner_map=smurf_owner_map,
        peer_adj_elos=peer_adj_elos,
        peer_1v1_elos=peer_1v1_elos,
        arranged_teams_3v34v4=arranged_teams_3v34v4,
    )


def compute_carry_adjustment(
    *,
    mode: str,
    eff_elo: float,
    best_1v1_elo: int,
    team_n: int,
    avg_ally_elo_gap: float,
    avg_dmg_vs_ally: float,
    avg_kills_vs_ally: float,
    carried_match_rate: float,
    arr_profile: dict[str, Any] | None,
    win_team_n: int = 0,
    win_ally_elo_gap: float = 0.0,
    loss_ally_elo_gap: float = 0.0,
    avg_pcap_vs_enemy: float = 1.0,
    avg_veh_kd: float = 1.0,
    peer_2v2_elo: int = 0,
) -> tuple[float, float, float]:
    """Calcula `(carry_mult, elo_deflation, carry_risk)` do Anti-Carry v5 calibrado."""
    mode_l = str(mode or "").lower()
    # 1) Fila 1v1 pura nunca sofre penalização de carry
    if mode_l == "1v1":
        return 1.0, 0.0, 0.0

    # v5 Regra 2: separa vitórias carregadas de derrotas solo (evita efeito lavagem)
    eff_ally_gap = float(avg_ally_elo_gap)
    if (
        win_team_n >= 3
        and float(win_ally_elo_gap) >= 25.0
        and (float(win_ally_elo_gap) - float(loss_ally_elo_gap)) >= 35.0
    ):
        eff_ally_gap = max(eff_ally_gap, 0.45 * eff_ally_gap + 0.55 * float(win_ally_elo_gap))

    # v5 Regra 4: escudo para carregadores de dano E suportes/controle de mapa + blindados
    is_support_carry = float(avg_pcap_vs_enemy) >= 1.25 and float(avg_veh_kd) >= 1.15
    if team_n >= 4 and eff_ally_gap <= -40.0 and (avg_dmg_vs_ally >= 1.12 or is_support_carry):
        return 1.0, 0.0, 0.0

    # v5 Regra 1: evidência histórica de carry em 2v2 E em times arranjados 3v3/4v4
    arr_sig_2v2 = 0.0
    arr_sig_3v4 = 0.0
    if arr_profile:
        if int(arr_profile.get("tot_2v2") or 0) >= 12:
            c_share = float(arr_profile.get("carry_2v2_share") or 0.0)
            smurf_g = int(arr_profile.get("smurf_carry_games") or 0)
            wr_lift = max(0.0, float(arr_profile.get("carry_wr_lift") or 0.0))
            if c_share >= 0.25 or smurf_g >= 12:
                share_f = max(0.0, min(1.0, (c_share - 0.22) / 0.45))
                smurf_f = min(1.0, smurf_g / 25.0)
                lift_f = min(1.0, wr_lift / 0.12)
                arr_sig_2v2 = min(1.0, 0.55 * share_f + 0.25 * lift_f + 0.20 * smurf_f)
                if float(arr_profile.get("carry_wr_lift") or 0.0) < -0.02 and smurf_g == 0 and eff_ally_gap <= 0.0:
                    arr_sig_2v2 *= 0.45

        tot_3v4 = int(arr_profile.get("tot_3v4") or 0)
        c_share_3v4 = float(arr_profile.get("carry_3v4_share") or 0.0)
        avg_gap_3v4 = float(arr_profile.get("avg_3v4_mate_gap") or 0.0)
        if tot_3v4 >= 10 and c_share_3v4 >= 0.30 and avg_gap_3v4 >= 60.0:
            if mode_l in ("3v3", "4v4") or eff_ally_gap >= 10.0:
                s_share = max(0.0, min(1.0, (c_share_3v4 - 0.25) / 0.50))
                s_gap = max(0.0, min(1.0, (avg_gap_3v4 - 55.0) / 140.0))
                arr_sig_3v4 = min(0.85, 0.55 * s_share + 0.45 * s_gap)

    arr_sig = max(arr_sig_2v2, arr_sig_3v4)

    # Evidência recente por partida (v5 Regra 4: dano 40% + abates 25% + captura 20% + blindados 15%)
    match_sig = 0.0
    if team_n >= 4 and eff_ally_gap >= 15.0 and (eff_ally_gap >= 25.0 or carried_match_rate >= 0.40):
        gap_f = max(0.0, min(1.0, (eff_ally_gap - 20.0) / 140.0))
        rate_f = max(0.0, min(1.0, (carried_match_rate - 0.25) / 0.50))
        dmg_c = max(0.25, min(1.80, float(avg_dmg_vs_ally)))
        kills_c = max(0.25, min(1.80, float(avg_kills_vs_ally)))
        pcap_c = max(0.25, min(1.80, float(avg_pcap_vs_enemy)))
        veh_c = max(0.25, min(1.80, float(avg_veh_kd)))
        contrib_score = 0.40 * dmg_c + 0.25 * kills_c + 0.20 * pcap_c + 0.15 * veh_c
        contrib_def = max(0.0, min(1.0, (1.02 - contrib_score) / 0.22))
        match_sig = min(1.0, 0.45 * gap_f + 0.35 * rate_f + 0.20 * contrib_def)

    # 3) Escudo de paridade solo 1v1: quem prova o mesmo nível no 1v1 (<=80 ELO) e sem dependência arranjada
    if best_1v1_elo > 0 and (eff_elo - float(best_1v1_elo)) <= 80.0 and arr_sig == 0.0:
        return 1.0, 0.0, 0.0

    carry_risk = max(arr_sig, match_sig, min(1.0, 0.65 * arr_sig + 0.55 * match_sig))
    if carry_risk < 0.15:
        return 1.0, 0.0, round(carry_risk, 3)

    # Deflação do ELO inflado em equipe em direção à âncora real (com guarda contra falsos positivos sem 1v1)
    elo_deflation = 0.0
    if best_1v1_elo > 0 and eff_elo > float(best_1v1_elo) + 70.0:
        excess = eff_elo - float(best_1v1_elo)
        elo_deflation = excess * min(0.55, 0.55 * carry_risk)
    elif best_1v1_elo == 0 and (eff_ally_gap >= 10.0 or arr_sig > 0.0):
        # v5 Regra 3: evita que "não jogar 1v1" vire atalho com teto baixo (85), sem punir especialistas solo de 4v4
        base_defl = max(85.0 * carry_risk, 175.0 * max(0.0, carry_risk - 0.15))
        if mode_l in ("3v3", "4v4") and int(peer_2v2_elo or 0) > 0 and eff_elo > float(peer_2v2_elo) + 90.0:
            peer_defl = min(180.0, (eff_elo - float(peer_2v2_elo)) * 0.45 * carry_risk)
            base_defl = max(base_defl, peer_defl)
        elo_deflation = min(195.0, base_defl)

    carry_mult = max(0.76, 1.0 - 0.22 * carry_risk)
    return round(carry_mult, 4), round(elo_deflation, 1), round(carry_risk, 3)


def build_shared_anti_carry_context(
    players_by_pid: dict[int, dict[str, Any]],
    combat_rows: list[dict[str, Any]],
    arranged_pairs: list[tuple[int, int, int]],
    extra_peer_adj_elos: dict[int, float] | None = None,
    extra_peer_1v1_elos: dict[int, int] | None = None,
    arranged_teams_3v34v4: list[dict[str, Any]] | None = None,
    now_ts: float | None = None,
) -> dict[int, dict[str, Any]]:
    """Constrói o contexto Anti-Carry v5 unificado por `profile_id` para o Ranking Unificado."""
    combat_adj, combat_1v1 = build_peer_elo_hints_from_combat_rows(combat_rows)
    peer_adj = dict(combat_adj)
    for pid, val in (extra_peer_adj_elos or {}).items():
        if float(val) > peer_adj.get(int(pid), 0.0):
            peer_adj[int(pid)] = float(val)
    peer_1v1 = dict(combat_1v1)
    for pid, val in (extra_peer_1v1_elos or {}).items():
        if int(val) > peer_1v1.get(int(pid), 0):
            peer_1v1[int(pid)] = int(val)

    smurf_owner_map, _ = build_smurf_owner_maps(players_by_pid, peer_adj_elos=peer_adj)
    team_summary = summarize_team_carry_from_rows(combat_rows, now_ts=now_ts)
    arr_profiles = compute_team_carry_profiles(
        arranged_pairs,
        players_by_pid,
        smurf_owner_map=smurf_owner_map,
        peer_adj_elos=peer_adj,
        peer_1v1_elos=peer_1v1,
        arranged_teams_3v34v4=arranged_teams_3v34v4,
    )

    context: dict[int, dict[str, Any]] = {}
    for pid, p in players_by_pid.items():
        ipid = int(pid)
        is_smurf = bool(p.get("is_smurf") or resolve_smurf_owner_name(ipid, p))
        eff_pid = smurf_owner_map.get(ipid, ipid) if is_smurf else ipid
        ts = team_summary.get(eff_pid) or {}
        context[ipid] = {
            "effective_pid": eff_pid,
            "team_n": int(ts.get("team_n") or 0),
            "win_team_n": int(ts.get("win_team_n") or 0),
            "loss_team_n": int(ts.get("loss_team_n") or 0),
            "avg_ally_elo_gap": float(ts.get("avg_ally_elo_gap") or 0.0),
            "win_ally_elo_gap": float(ts.get("win_ally_elo_gap") or ts.get("avg_ally_elo_gap") or 0.0),
            "loss_ally_elo_gap": float(ts.get("loss_ally_elo_gap") or ts.get("avg_ally_elo_gap") or 0.0),
            "avg_dmg_vs_ally": float(ts.get("avg_dmg_vs_ally") or 1.0),
            "avg_kills_vs_ally": float(ts.get("avg_kills_vs_ally") or 1.0),
            "avg_pcap_vs_enemy": float(ts.get("avg_pcap_vs_enemy") or 1.0),
            "avg_veh_kd": float(ts.get("avg_veh_kd") or 1.0),
            "carried_match_rate": float(ts.get("carried_match_rate") or 0.0),
            "arr_profile": arr_profiles.get(eff_pid),
        }
    return context
