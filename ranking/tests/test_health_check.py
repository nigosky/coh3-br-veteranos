"""Testes unitários do monitor diário e auditoria de invariantes (health_check.py)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from anti_carry import ANTI_CARRY_VERSION
from health_check import EXPECTED_JSON_CHECKS, audit_ranking_invariants, evaluate_json_health


class TestHealthCheck(unittest.TestCase):
    def test_evaluate_json_health_fresh_stale_and_iso(self) -> None:
        now_ts = 1_800_000_000
        ok = evaluate_json_health(
            "ranking_unificado_br.json",
            {"updated_at": now_ts - 3600},
            ts_field="updated_at",
            max_age_hours=36.0,
            now_ts=now_ts,
        )
        self.assertTrue(ok["ok"])
        self.assertAlmostEqual(ok["age_hours"], 1.0, places=1)

        stale = evaluate_json_health(
            "times_arranjados_3v3_br.json",
            {"updated_at": now_ts - 40 * 3600},
            ts_field="updated_at",
            max_age_hours=36.0,
            now_ts=now_ts,
        )
        self.assertFalse(stale["ok"])

        iso_ok = evaluate_json_health(
            "campeoes_battlegroups_br.json",
            {"generated_at": "2027-01-15T06:00:00+00:00"},
            ts_field="generated_at",
            max_age_hours=36.0,
            now_ts=1_800_000_000,
        )
        self.assertTrue(iso_ok["ok"])

        missing = evaluate_json_health(
            "foo.json",
            {},
            ts_field="updated_at",
            max_age_hours=36.0,
            now_ts=now_ts,
        )
        self.assertFalse(missing["ok"])
        self.assertGreaterEqual(len(EXPECTED_JSON_CHECKS), 12)
        checks_by_name = {name: ts_field for name, _, ts_field in EXPECTED_JSON_CHECKS}
        self.assertEqual(checks_by_name.get("boletim_diario_br.json"), "generated_at")
        self.assertEqual(checks_by_name.get("campeoes_battlegroups_br.json"), "generated_at")

    def test_audit_ranking_invariants_passes_clean_and_catches_bugs(self) -> None:
        now_ts = int(time.time())
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            unified = {
                "updated_at": now_ts,
                "anti_carry_version": ANTI_CARRY_VERSION,
                "delta_baseline_date_brt": "2026-12-31",
                "rankings": [
                    {
                        "profile_id": 1001,
                        "steam_id": "76561198000001001",
                        "alias": "Alpha",
                        "br_rank": 1,
                        "skill_points": 2000.0,
                        "raw_skill_points": 2000.0,
                        "carry_mult": 1.0,
                        "carry_risk": 0.0,
                        "carry_sp_delta": 0.0,
                        "mode_max_elos": {"1v1": 1500},
                        "mode_effective_elos": {"1v1": 1500.0},
                        "inactive_fallback": False,
                        "is_custom": True,
                        "last_match_date": now_ts - 86400,
                        "prev_skill_points": 2000.0,
                        "sp_delta": 0.0,
                    },
                    {
                        "profile_id": 1002,
                        "steam_id": "76561198000001002",
                        "alias": "Beta",
                        "br_rank": 2,
                        "skill_points": 1400.0,
                        "raw_skill_points": 1400.0,
                        "carry_mult": 1.0,
                        "carry_risk": 0.0,
                        "carry_sp_delta": 0.0,
                        "mode_max_elos": {"2v2": 1200, "3v3": 1100},
                        "mode_effective_elos": {"2v2": 1200.0, "3v3": 1100.0},
                        "inactive_fallback": True,
                        "is_custom": True,
                        "last_match_date": now_ts - 60 * 86400,
                        "prev_skill_points": 1400.0,
                        "sp_delta": 0.0,
                    },
                ],
            }
            # 2v2=1200 -> 1300; 3v3=1100 -> 1100 (bonus 15% * 100 = 15) => 1315.0
            unified["rankings"][1]["skill_points"] = 1315.0
            unified["rankings"][1]["raw_skill_points"] = 1315.0
            unified["rankings"][1]["prev_skill_points"] = 1315.0

            comm = {
                "updated_at": now_ts,
                "anti_carry_version": ANTI_CARRY_VERSION,
                "by_profile_id": {
                    "2001": [1200.0, 1190.0, 10.0, 1100, 0, 0, 0, 1200.0, 1.0, 0.0, 0.0, 0, 0, 0, 0, None, 0],
                },
            }
            (d / "ranking_unificado_br.json").write_text(json.dumps(unified), encoding="utf-8")
            (d / "community_sp_deltas_br.json").write_text(json.dumps(comm), encoding="utf-8")
            for fn in ("times_arranjados_2v2_br.json", "times_arranjados_3v3_br.json", "times_arranjados_4v4_br.json"):
                (d / fn).write_text(json.dumps({"teams": [{"pair_key": "1_2", "avg_elo": 1250}]}), encoding="utf-8")
            bg = {
                "generated_at": "2026-12-31T15:00:00+00:00",
                "anti_carry_version": ANTI_CARRY_VERSION,
                "champions": [
                    {"faction": "american", "bg_name": f"BG {i}", "champion": {"profile_id": 1002 if i == 0 else 3000 + i, "alias": "Beta"}}
                    for i in range(28)
                ],
            }
            (d / "campeoes_battlegroups_br.json").write_text(json.dumps(bg), encoding="utf-8")

            errs, warns = audit_ranking_invariants(d, now_ts=now_ts, min_veteranos=2, min_community=1)
            self.assertEqual(errs, [])
            self.assertTrue(any(w["check"] == "battlegroups.inactive_champion" for w in warns))

            # Injeta regressões críticas: 1v1 deflacionado + entidade HTML + Veterano vazado na comunidade + fórmula errada
            unified["rankings"][0]["mode_effective_elos"]["1v1"] = 1480.0
            unified["rankings"][0]["alias"] = "Alpha &lt;3"
            unified["rankings"][0]["raw_skill_points"] = 1990.0
            comm["by_profile_id"]["1001"] = [1500.0, 1490.0, 5.0, 1200, 0, 0, 0, 1500.0, 1.0, 0.0, 0.0, 0, 0, 0, 0, None, 0]
            (d / "ranking_unificado_br.json").write_text(json.dumps(unified), encoding="utf-8")
            (d / "community_sp_deltas_br.json").write_text(json.dumps(comm), encoding="utf-8")

            errs2, _ = audit_ranking_invariants(d, now_ts=now_ts, min_veteranos=2, min_community=1)
            checks = {e["check"] for e in errs2}
            self.assertIn("unified.1v1_deflated", checks)
            self.assertIn("unified.alias_hygiene", checks)
            self.assertIn("unified.formula_raw", checks)
            self.assertIn("community.vet_leak", checks)
            self.assertIn("community.delta_math", checks)


if __name__ == "__main__":
    unittest.main()
