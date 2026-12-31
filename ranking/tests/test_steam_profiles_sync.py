"""Testes unitários da rotina de varredura de avatares e nomes Steam (`steam_profiles_sync.py`)."""

from __future__ import annotations

import unittest

from steam_profiles_sync import (
    DEFAULT_PLACEHOLDER_HASH,
    build_avatars_payload,
    sanitize_steam_avatar_url,
    sanitize_steam_personaname,
)


class TestSteamProfilesSync(unittest.TestCase):
    def test_sanitize_steam_avatar_url(self) -> None:
        ok = "https://avatars.steamstatic.com/abc123def456_full.jpg"
        self.assertEqual(sanitize_steam_avatar_url(ok), ok)
        # Bloqueia HTTP, host externo, placeholder padrão e entradas inválidas
        self.assertEqual(sanitize_steam_avatar_url("http://avatars.steamstatic.com/a_full.jpg"), "")
        self.assertEqual(sanitize_steam_avatar_url("https://evil.example/a_full.jpg"), "")
        self.assertEqual(
            sanitize_steam_avatar_url(f"https://avatars.steamstatic.com/{DEFAULT_PLACEHOLDER_HASH}_full.jpg"),
            "",
        )
        self.assertEqual(sanitize_steam_avatar_url(""), "")

    def test_sanitize_steam_personaname(self) -> None:
        self.assertEqual(sanitize_steam_personaname("  Novo\u202e   Nick\x00  "), "Novo Nick")
        self.assertEqual(sanitize_steam_personaname("MiiNu &lt;3"), "MiiNu <3")
        self.assertEqual(sanitize_steam_personaname("A &amp; B &quot;C&quot;"), 'A & B "C"')
        self.assertEqual(len(sanitize_steam_personaname("A" * 120)), 64)
        self.assertEqual(sanitize_steam_personaname("   "), "")

    def test_build_avatars_payload_merges_and_preserves_existing(self) -> None:
        sid_old = "76561197963172584"
        sid_new = "76561198014985380"
        existing = {
            "by_steam_id": {sid_old: "https://avatars.steamstatic.com/old_full.jpg"},
            "by_profile_id": {"79327": "https://avatars.steamstatic.com/old_full.jpg"},
            "names_by_steam_id": {sid_old: "NickAntigo"},
            "names_by_profile_id": {"79327": "NickAntigo"},
        }
        fetched = {
            sid_new: {
                "avatar": "https://avatars.cloudflare.steamstatic.com/new_full.jpg",
                "name": "NomeSteamAtual",
            },
        }
        out = build_avatars_payload(
            existing=existing,
            fetched_by_sid=fetched,
            sid_to_pids={sid_new: [366826]},
            now_ts=1_800_000_000,
        )
        self.assertEqual(out["total_avatars"], 2)
        self.assertEqual(out["total_names"], 2)
        # Preserva entrada anterior ausente no lote atual
        self.assertEqual(out["names_by_profile_id"]["79327"], "NickAntigo")
        # Atualiza nova entrada por steam_id e profile_id
        self.assertEqual(out["names_by_steam_id"][sid_new], "NomeSteamAtual")
        self.assertEqual(out["names_by_profile_id"]["366826"], "NomeSteamAtual")
        self.assertEqual(
            out["by_profile_id"]["366826"],
            "https://avatars.cloudflare.steamstatic.com/new_full.jpg",
        )


if __name__ == "__main__":
    unittest.main()
