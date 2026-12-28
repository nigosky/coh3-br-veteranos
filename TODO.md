# Lista de A Fazer — CoH3 Brasil Veteranos

Todos os itens planejados foram concluídos:

- [x] **Faixa de quórum no topo do Radar Ao Vivo:** implementada em `radar/card_renderer.py` (destaque automático quando há 2, 3 ou 4+ Veteranos no CoH3).
- [x] **Link clicável discreto para o portal nos alertas:** adicionado `<https://discordveteranos.com.br>` no Radar, Boletim Diário + Jogo do Dia e Boletim Semanal (sem preview grande no Discord).
- [x] **Reformular visualmente todos os cards de alerta:** paleta mais limpa (`#090B10` / `#111622` / `#1F283A` / `#EAB308`), divisores sutis e rodapé unificado `DISCORD VETERANOS • discordveteranos.com.br`.
- [x] **Alinhar identidade visual ao site `discordveteranos.com.br`:** tokens unificados em `shared/theme.py` aplicados em Radar, Tracker e Boletins.
- [x] **Padronizar nomenclatura em todos os cards:** padrão único `[MÓDULO] • VETERANOS`, nomes de bots (`Veteranos • Radar`, `Veteranos • Partidas`, `Veteranos • Boletins`) e vocabulário unificado (`V - D`, `TAXA`, `SALDO ELO`, `veteranos`) + miniaturas reais de mapas e Battlegroups no Boletim Semanal.
- [x] **Estilizar melhor as bandeiras:** implementado em `shared/flags.py` (mastro metálico com ponteira dourada + efeito trêmulo ondulado 3D nos 3 módulos).
- [x] **Padronizar linhas, colunas e formatos no Tracker:** implementado em `tracker/card_renderer.py` (colunas fixas alinhadas e avatar circular exclusivo para Veteranos).
