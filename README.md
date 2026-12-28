# CoH3 Brasil — Veteranos (Monorepo Unificado)

Repositório único e endurecido que reúne os 4 sistemas da comunidade brasileira de **Company of Heroes 3** + sincronização automática com o portal **[discordveteranos.com.br](https://discordveteranos.com.br)**:

1. **`radar/`** — Radar de Lobby Ao Vivo (Webhook 1: `DISCORD_LOBBY_WEBHOOK_URL`) + Orquestrador 5 em 5 min
2. **`tracker/`** — Monitor de Partidas & Estatísticas (Webhook 2: `DISCORD_WEBHOOK_URL`)
3. **`ranking/`** — Ranking Unificado, Times 2v2/3v3/4v4, Boletim Diário e Campeões por Battlegroup (Webhook 3: `DISCORD_RANKING_WEBHOOK_URL`)
4. **`scheduler/`** — Smart Pre-Check integrado ao ciclo de 5 min do Radar (elimina loop 24/7 duplicado e tokens PAT)
5. **`shared/`** — Fonte única de verdade (`players_roster.json`, `suspected_foreign_br.json`, `security.py`, `paths.py`, `portal_sync.py` e `assets/` deduplicados)
6. **`portal_data/`** — Base pública validada e sincronizada automaticamente para o site `discordveteranos.com.br`

---

## Como os 3 módulos conversam entre si

- **Leitura local em < 1 ms:** `tracker/`, `ranking/` e `scheduler/` leem `shared/players_roster.json`, `shared/suspected_foreign_br.json`, `radar/state.json` e `radar/br_community.json` diretamente do disco (com fallback HTTPS endurecido mantido para compatibilidade).
- **Propagação imediata em qualquer mudança (`sync_on_change.yml`):**
  - Alterou `shared/` ou `coh3.py` → dispara **imediatamente os 3 webhooks** (Radar + Tracker + Ranking) e atualiza `portal_data/`.
  - Alterou `radar/`, `tracker/` ou `ranking/` → dispara imediatamente o webhook correspondente.
- **Orquestração interna sem PAT (`radar_sync.yml`):** o ciclo de 5 min executa o Radar e o `precheck.py` no mesmo tick; havendo novas partidas, dispara `tracker_monitor.yml` e `ranking_suite.yml` usando apenas o `GITHUB_TOKEN` efêmero.
- **Alterações no Roster ou Verificação VPN:** qualquer adição/remoção pelo `painel_comandos.yml` ou detecção de conta VPN em `community_maintenance.yml` atualiza `shared/`, `portal_data/` e propaga na hora para os 3 webhooks.

---

## Comandos Unificados (`coh3.py` e GitHub Actions)

### Local / Antigravity
```bash
python3 coh3.py roster validate
python3 coh3.py test all
python3 coh3.py security-audit
python3 coh3.py sync-portal
python3 coh3.py sync-all --force
```

### GitHub Actions (`Painel Único de Comandos`)
Acesse **Actions → Painel Único de Comandos — CoH3 Brasil Veteranos → Run workflow** para disparar qualquer ação dos 4 módulos (`sync-all-webhooks`, `radar-force-sync`, `tracker-weekly-summary`, `ranking-force-update`, `boletim-diario-now`, `battlegroups-now`, `roster-add-veterano`, etc.).

---

## Secrets necessários no GitHub (`Settings → Secrets and variables → Actions`)

| Secret | Obrigatório | Uso |
| :--- | :---: | :--- |
| `DISCORD_LOBBY_WEBHOOK_URL` | Sim | Webhook 1 — Canal do Radar de Lobby Ao Vivo |
| `DISCORD_WEBHOOK_URL` | Sim | Webhook 2 — Canal do Tracker de Partidas |
| `DISCORD_RANKING_WEBHOOK_URL` | Sim | Webhook 3 — Canal do Ranking Unificado |
| `DISCORD_DAILY_RECAP_WEBHOOK_URL` | Opcional | Canal dedicado do Boletim Diário (fallback: Ranking) |
| `DISCORD_BATTLEGROUPS_WEBHOOK_URL` | Opcional | Canal dedicado dos Battlegroups (fallback: Ranking) |
| `STEAM_WEB_API_KEY` | Opcional | Enriquecimento de presença/avatares/VAC na Steam |

> **Zero PAT necessário:** `TRACKER_DISPATCH_TOKEN` e `RANKING_DISPATCH_TOKEN` não precisam mais ser criados manualmente — o monorepo usa exclusivamente o `GITHUB_TOKEN` efêmero por execução.

---

## Integração com `discordveteranos.com.br`

Todos os 16 JSONs consumidos pelo site são validados (integridade JSON + varredura anti-vazamento) e publicados em `portal_data/`. No projeto do site, basta apontar ambas as bases para:

```text
https://raw.githubusercontent.com/nigosky/coh3-br-veteranos/main/portal_data
```

---

## Segurança Endurecida (Repositório Público)

- `permissions: {}` no topo de todos os workflows (privilégio mínimo por job).
- Todas as GitHub Actions fixadas por SHA imutável de 40 caracteres.
- Zero `pip install`: apenas Python stdlib + `python3-pil` e fontes via `apt` oficial assinado GPG.
- `shared/security.py` único com TLS 1.2+, HTTPS-only, bloqueio de redirecionamentos (anti-SSRF), streaming anti-Gzip-Bomb (CWE-409), redaction automática de segredos em logs/tracebacks, anti-CSV-injection e escrita atômica `O_NOFOLLOW`.
- Auditoria automática (`coh3.py security-audit`) antes de todo commit bloqueando webhooks, chaves API, tokens GitHub, symlinks e arquivos privados.
