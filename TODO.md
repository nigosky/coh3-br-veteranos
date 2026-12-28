# Lista de A Fazer — CoH3 Brasil Veteranos

## Pendentes
- [ ] **Widget "Radar Ao Vivo" no site `discordveteranos.com.br`:** exportar `portal_data/radar_live.json` a cada 5 min com os Veteranos no CoH3 / online na Steam para exibir um selo ao vivo no topo do site.
- [ ] **Mensagem curta fixada no canal do Radar ("Como aparecer ao vivo"):** guia de 3 linhas ensinando a deixar *Meu perfil* e *Detalhes dos jogos* como **Público** na Steam.

## Concluídos
- [x] **Arquivar os 4 repositórios antigos no GitHub:** `coh3-br-lobby-radar`, `coh3-br-tracker`, `coh3-br-ranking` e `coh3-br-scheduler` arquivados em modo somente leitura.
- [x] **Migrar o site `discordveteranos.com.br` (`nigosky/nigosky-coh3-br-hub`) para o monorepo:** todos os feeds JSON agora apontam para `nigosky/coh3-br-veteranos/main/portal_data`.
- [x] **Placar Histórico de Confrontos (`H2H`) nos Clássicos do Tracker:** faixa dourada `CLÁSSICO • VETERANOS` agora inclui automaticamente o histórico direto (`H2H`) entre os Veteranos em lados opostos.
- [x] **Faixa de quórum no topo do Radar Ao Vivo:** implementada em `radar/card_renderer.py` (destaque automático quando há 2, 3 ou 4+ Veteranos no CoH3).
- [x] **Link clicável discreto para o portal nos alertas:** adicionado `<https://discordveteranos.com.br>` no Radar, Boletim Diário + Jogo do Dia e Boletim Semanal (sem preview grande no Discord).
- [x] **Reformular visualmente todos os cards de alerta:** paleta mais limpa (`#090B10` / `#111622` / `#1F283A` / `#EAB308`), divisores sutis e rodapé unificado `DISCORD VETERANOS • discordveteranos.com.br`.
- [x] **Alinhar identidade visual ao site `discordveteranos.com.br`:** tokens unificados em `shared/theme.py` aplicados em Radar, Tracker e Boletins.
- [x] **Padronizar nomenclatura em todos os cards:** padrão único `[MÓDULO] • VETERANOS`, nomes de bots (`Veteranos • Radar`, `Veteranos • Partidas`, `Veteranos • Boletins`) e vocabulário unificado (`V - D`, `TAXA`, `SALDO ELO`, `veteranos`) + miniaturas reais de mapas e Battlegroups no Boletim Semanal.
- [x] **Estilizar melhor as bandeiras:** implementado em `shared/flags.py` (mastro metálico com ponteira dourada + efeito trêmulo ondulado 3D nos 3 módulos).
- [x] **Padronizar linhas, colunas e formatos no Tracker:** implementado em `tracker/card_renderer.py` (colunas fixas alinhadas e avatar circular exclusivo para Veteranos).
