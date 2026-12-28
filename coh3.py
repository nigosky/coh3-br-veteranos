#!/usr/bin/env python3
"""CLI Unificada CoH3 Brasil — Veteranos (Radar + Tracker + Ranking + Scheduler + Portal).

Permite executar, testar, auditar segurança e sincronizar os 4 sistemas e o portal
`discordveteranos.com.br` a partir de um único ponto de comando.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from shared.paths import (
    PLAYERS_ROSTER_PATH,
    PORTAL_DATA_DIR,
    RADAR_DIR,
    RANKING_DIR,
    REPO_ROOT,
    SCHEDULER_DIR,
    SUSPECTED_FOREIGN_BR_PATH,
    TRACKER_DIR,
)
from shared.portal_sync import sync_portal_data
from shared.security import contains_secret_pattern

FORBIDDEN_PRIVATE_DIRS = ("escritorio-literario", "folio-upload")
FORBIDDEN_FILE_SUFFIXES = (".secret",)
FORBIDDEN_FILE_NAMES = (".env", ".env.secret", ".env.local")


def _run_module(cwd: Path, script: str, extra_args: list[str]) -> int:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    cmd = [sys.executable, str(cwd / script), *extra_args]
    res = subprocess.run(cmd, cwd=str(cwd), env=env, check=False)
    return int(res.returncode)


def cmd_test(target: str) -> int:
    suites: list[tuple[str, Path, list[str]]] = [
        ("radar", RADAR_DIR, ["-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]),
        ("tracker", TRACKER_DIR, ["-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]),
        ("ranking", RANKING_DIR, ["-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]),
        ("scheduler", SCHEDULER_DIR, ["-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]),
    ]
    selected = suites if target == "all" else [s for s in suites if s[0] == target]
    if not selected:
        print(f"[ERRO] Módulo de teste desconhecido: {target}", file=sys.stderr)
        return 2

    overall_rc = 0
    for name, cwd, args in selected:
        print(f"\n=== [TESTES] Módulo: {name} ===")
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(REPO_ROOT)
        res = subprocess.run([sys.executable, *args], cwd=str(cwd), env=env, check=False)
        if res.returncode != 0:
            overall_rc = res.returncode
    return overall_rc


def cmd_security_audit() -> int:
    """Auditoria rígida de segurança: zero segredos, zero symlinks, zero pastas privadas, JSONs válidos."""
    errors: list[str] = []

    for private_dir in FORBIDDEN_PRIVATE_DIRS:
        if (REPO_ROOT / private_dir).exists():
            errors.append(f"Pasta privada proibida detectada no repositório público: {private_dir}")

    skip_dirs = {".git", "__pycache__", ".venv", "venv"}
    text_exts = {".py", ".yml", ".yaml", ".json", ".md", ".txt", ".sh", ".bat", ".csv", ".toml"}

    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        root_p = Path(root)
        for fname in files:
            fpath = root_p / fname
            rel = fpath.relative_to(REPO_ROOT).as_posix()
            if fpath.is_symlink():
                errors.append(f"Symlink proibido detectado: {rel}")
                continue
            lower_name = fname.lower()
            if lower_name in FORBIDDEN_FILE_NAMES or lower_name.endswith(FORBIDDEN_FILE_SUFFIXES):
                errors.append(f"Arquivo de segredo local não pode estar no repositório: {rel}")
                continue
            if fpath.suffix.lower() not in text_exts:
                continue
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                errors.append(f"Erro ao ler {rel}: {exc}")
                continue
            # Ignora arquivos de teste unitário que testam propositalmente o redactor com tokens fictícios
            if "/test_" in f"/{rel}" or fname.startswith("test_") or "/tests/" in f"/{rel}":
                continue
            if contains_secret_pattern(content):
                errors.append(f"Padrão de segredo/Webhook/token detectado em: {rel}")
            if fpath.suffix.lower() == ".json":
                try:
                    json.loads(content)
                except json.JSONDecodeError as exc:
                    errors.append(f"JSON inválido em {rel}: {exc}")

    for required_json in (PLAYERS_ROSTER_PATH, SUSPECTED_FOREIGN_BR_PATH):
        if not required_json.is_file():
            errors.append(f"Arquivo compartilhado obrigatório ausente: {required_json}")

    if errors:
        print("[SECURITY AUDIT] FALHAS ENCONTRADAS:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("[SECURITY AUDIT] OK — Zero segredos, zero symlinks, zero pastas privadas, todos os JSONs válidos.")
    return 0


def cmd_sync_all(force: bool) -> int:
    """Executa Radar, Tracker, Ranking e Portal Sync em sequência (ideal para aplicar mudanças globais)."""
    radar_args = ["--verify-webhook"] + (["--force"] if force else [])
    tracker_args = ["--once", "--verify-discord"]
    ranking_args = ["--force"] if force else []

    steps: list[tuple[str, Path, str, list[str]]] = [
        ("Radar (Webhook 1)", RADAR_DIR, "lobby_radar.py", radar_args),
        ("Tracker (Webhook 2)", TRACKER_DIR, "monitor.py", tracker_args),
        ("Ranking (Webhook 3)", RANKING_DIR, "run_ranking.py", ranking_args),
    ]
    overall = 0
    for label, cwd, script, args in steps:
        print(f"\n=== [SYNC-ALL] {label} ===")
        rc = _run_module(cwd, script, args)
        if rc != 0:
            print(f"[SYNC-ALL] Aviso: {label} retornou código {rc}", file=sys.stderr)
            overall = rc
    count, _ = sync_portal_data(PORTAL_DATA_DIR)
    print(f"\n=== [SYNC-ALL] Portal discordveteranos.com.br: {count} JSONs sincronizados ===")
    return overall


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="coh3.py",
        description="CLI Unificada CoH3 Brasil — Veteranos (Radar + Tracker + Ranking + Scheduler + Portal)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (
        ("radar", "Executa o Radar de Lobby Ao Vivo (repassa argumentos extras ao lobby_radar.py)"),
        ("tracker", "Executa o Monitor de Partidas (repassa argumentos extras ao monitor.py)"),
        ("ranking", "Executa o Ranking Unificado BR (repassa argumentos extras ao run_ranking.py)"),
        ("boletim", "Executa o Boletim Diário dos Veteranos (run_daily_recap.py)"),
        ("battlegroups", "Executa o painel Campeões por Battlegroup (run_battlegroups.py)"),
        ("roster", "Gerencia a base única shared/players_roster.json (manage_roster.py)"),
        ("precheck", "Executa o Smart Pre-Check (scheduler/precheck.py)"),
        ("discovery", "Executa descoberta diária da comunidade BR (discover_br_community.py)"),
        ("verify-foreign", "Verifica contas VPN/estrangeiras (foreign_br_verifier.py)"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("args", nargs=argparse.REMAINDER, help="Argumentos repassados ao módulo")

    p_portal = sub.add_parser("sync-portal", help="Sincroniza todos os JSONs públicos em portal_data/ para discordveteranos.com.br")
    p_portal.set_defaults(_handler="sync-portal")

    p_all = sub.add_parser("sync-all", help="Sincroniza os 3 webhooks (Radar, Tracker, Ranking) + Portal em cascata")
    p_all.add_argument("--force", action="store_true", help="Força republicação nos 3 webhooks")

    p_test = sub.add_parser("test", help="Executa a suíte de testes unitários")
    p_test.add_argument("module", nargs="?", default="all", choices=("all", "radar", "tracker", "ranking", "scheduler"))

    sub.add_parser("security-audit", help="Executa auditoria completa anti-vazamento e integridade")

    ns = parser.parse_args(argv)
    cmd = ns.command

    if cmd == "test":
        return cmd_test(ns.module)
    if cmd == "security-audit":
        return cmd_security_audit()
    if cmd == "sync-portal":
        count, absent = sync_portal_data(PORTAL_DATA_DIR)
        print(f"[PORTAL SYNC] {count} arquivo(s) sincronizado(s) em {PORTAL_DATA_DIR}.")
        if absent:
            print(f"[PORTAL SYNC] Ausentes/opcionais: {', '.join(absent)}")
        return 0
    if cmd == "sync-all":
        return cmd_sync_all(force=bool(ns.force))

    dispatch_map: dict[str, tuple[Path, str]] = {
        "radar": (RADAR_DIR, "lobby_radar.py"),
        "tracker": (TRACKER_DIR, "monitor.py"),
        "ranking": (RANKING_DIR, "run_ranking.py"),
        "boletim": (RANKING_DIR, "run_daily_recap.py"),
        "battlegroups": (RANKING_DIR, "run_battlegroups.py"),
        "roster": (RADAR_DIR, "manage_roster.py"),
        "precheck": (SCHEDULER_DIR, "precheck.py"),
        "discovery": (RADAR_DIR, "discover_br_community.py"),
        "verify-foreign": (RADAR_DIR, "foreign_br_verifier.py"),
    }
    cwd, script = dispatch_map[cmd]
    extra = list(ns.args)
    if extra and extra[0] == "--":
        extra = extra[1:]
    return _run_module(cwd, script, extra)


if __name__ == "__main__":
    sys.exit(main())
