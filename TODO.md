# Lista de A Fazer — CoH3 Brasil Veteranos

Ideias aprovadas para backlog futuro (ainda não implementadas):

- [ ] **Faixa de quórum no topo do Radar Ao Vivo:** exibir aviso quando houver 2 ou 3 Veteranos jogando CoH3 simultaneamente (ex.: *"3 Veteranos no CoH3 agora — falta 1 para fechar 4v4!"*).
- [ ] **Link clicável discreto para o portal nos alertas:** incluir texto curto com `<https://discordveteranos.com.br>` logo abaixo dos cards de boletins e do Radar para levar tráfego direto ao site (sem gerar card de preview extra no Discord).
- [ ] **Reformular visualmente todos os cards de alerta:** redesenhar os cards (Radar, Tracker, Boletim Diário, Jogo do Dia e Resumo Semanal) com layout mais limpo, mais espaçamento e leitura ainda mais fácil.
- [ ] **Alinhar identidade visual ao site `discordveteranos.com.br`:** adotar a mesma paleta, tipografia, bordas, cartões e hierarquia visual do portal.
- [x] **Padronizar nomenclatura em todos os cards:** aplicado padrão único `[MÓDULO] • VETERANOS`, nomes de bots (`Veteranos • Radar`, `Veteranos • Partidas`, `Veteranos • Boletins`) e vocabulário unificado (`V - D`, `TAXA`, `SALDO ELO`, `veteranos`) + miniaturas reais de mapas e Battlegroups no Boletim Semanal.
- [x] **Estilizar melhor as bandeiras:** implementado em `shared/flags.py` (mastro metálico com ponteira dourada + efeito trêmulo ondulado 3D nos 3 módulos).
- [x] **Padronizar linhas, colunas e formatos no Tracker:** implementado em `tracker/card_renderer.py` (colunas fixas de avatar, bandeira, nome e pílula de Battlegroup alinhadas em todas as linhas).
