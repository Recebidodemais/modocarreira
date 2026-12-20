# Próximos marcos do Modo Carreira

1. **Importar dados A–C:** validar cobertura/licença, importar temporadas,
   clubes e elencos com IDs estáveis e proveniência.
2. **Relógio e calendário:** avanço diário transacional/idempotente, agenda
   persistente, linha do tempo e partidas importadas vinculadas ao save.
3. **Partidas e economia:** partidas continuam simuladas, reproduzíveis por seed
   e sem calibração técnica. Com elencos completos, onze jogadores por equipe
   usam resistência individual e condição persistente: partidas geram fadiga e
   dias livres recuperam energia; o motor simula até três substituições por
   equipe. Em saves com elenco importado, o usuário escolhe e salva 11 titulares
   para as próximas partidas; atletas que não estiverem mais ativos são
   substituídos automaticamente na escalação. Ratings só são aceitos como
   verificados com
   valor 1–100, origem REAL, confiança mínima de 0,9 e proveniência/licença
   datada; sem fonte elegível, a resistência é gerada e identificada como
   simulada. Formação e estilo de jogo são configuráveis por save e afetam
   posse, criação e desgaste em parâmetros iniciais ainda não calibrados.
   Funções individuais (armador, finalizador, infiltrador, contenção e
   equilibrado) têm adequação calculada por ratings técnicos verificados quando
   disponíveis; os demais atributos são simulados por save/jogador e rotulados.
   Efeitos das funções ainda não são calibrados. Condições de chuva, vento,
   calor e gramado bom/irregular/pesado são sorteadas deterministicamente por
   jogo, identificadas como simuladas e afetam chance de finalização e esforço;
   parâmetros não calibrados e sem dados meteorológicos/condição real do campo.
   O usuário pode agendar amistosos contra clubes importados; eles simulam
   resultado e ritmo físico, sem alterar tabelas nem continuidade de técnicos.
   O Time B possui escalação independente persistida, validação contra os 11
   titulares ativos do Time A e pode disputar amistosos; público e ingresso
   podem gerar estimativa bruta informada pelo usuário, sem lançamento no
   caixa. Torneios de base e gestão/desenvolvimento juvenil ainda não existem.
   O painel financeiro importa
   receita total/recorrente, folha estimada do elenco e dívida líquida da Footy
   Cap com moeda, data, confiança e citações por campo. Caixa e orçamento
   disponível não são publicados; não são inferidos de receita ou dívida. Não
   há saldo inicial, patrocínio, salários individuais ou contratos inventados,
   nem lançamentos financeiros mensais. A cobertura financeira confirmada é de
   20 clubes da Série A; dados das Séries B/C permanecem indisponíveis. Próximo:
   mercado e IA esportiva dos clubes.
4. **Mercado e IA esportiva dos clubes:** pesquisar atletas ativos de outros
   elencos importados e salvar alvos por carreira, com proveniência. O painel
   também avalia interesse de forma preliminar e explicável, usando traços
   determinísticos por save/jogador (SIMULATED), perfil técnico dos elencos e
   contagem de atletas na mesma posição. Confiança baixa: não promete minutos,
   não trata estar listado como disponibilidade e não envia propostas.
   A data final do contrato também ajusta o custo estimado de mudança quando
   conhecida; datas antigas exigem confirmação e não liberam negociação.
   Para brasileiros de 23–29 anos com nível técnico alto no modelo, a tela
   também pode sinalizar uma tendência simulada de considerar a Europa, sempre
   com confiança baixa e sem afirmar intenção real. O sinal não inicia
   negociação nem altera a avaliação doméstica enquanto a região do destino não
   for confirmada.
   Sportmonks documenta `start`/`end` no registro de elenco como início/fim do
   contrato, além de nacionalidade via `player.nationality`; agora esses campos
   são importados e exibidos com fonte/licença. Histórico de transferências
   inclui data, tipo, `amount` e estado concluído, mas `amount` não é
   documentado especificamente como taxa de transferência.
   Próximo: validar regras oficiais de janela por competição/ano e a licença
   contratada para exibição/redistribuição; obter fonte de caixa/orçamento
   disponível dos clubes brasileiros. Footy Cap publica receitas, salários de
   elenco, dívidas e outras figuras citadas, mas não caixa disponível brasileiro.
   Só com essas bases habilitar propostas/empréstimos com consentimento e
   efeitos financeiros. Sem dados, explicar o bloqueio. Depois, automatizar
   regras para clubes da IA e permitir decisões persistentes de staff.
5. **Mundo vivo:** o usuário é o técnico do clube escolhido; nenhum treinador,
   atributo ou bônus de staff é simulado para sua equipe. Escalação e tática
   refletem suas decisões. Para os clubes da IA, qualidades táticas, ofensivas
   e físicas são simuladas e afetam controle, criação e fadiga; eventos
   identificam quem controla cada equipe. Experiência, competências,
   reputação e retrospecto dos técnicos da IA persistem por clube e avançam
   junto às partidas, de forma idempotente. Progressão e efeitos não calibrados;
   nenhum técnico real recebe capacidade atribuída. Nomeações/reação automática
   da IA: a substituição exige cinco derrotas seguidas e retrospecto geral
   negativo (mais derrotas que vitórias e empates) na passagem do técnico. Usa
   apenas resultados persistidos da simulação; forma positiva protege contra
   decisão baseada numa sequência isolada. O anterior é preservado e motivo e
   forma são registrados na linha do tempo. Regra provisória e não calibrada;
   sem penalidade financeira ou impacto na equipe do usuário. Balanços
   confiáveis por clube ainda não existem para informar decisões financeiras.
   A primeira fatia da base persiste cinco prospectos simulados por safra e
   permite observar até dois por save, com relatório incerto após 14 dias.
   Talentos de potencial alto são raros e determinísticos por carreira; o
   potencial real fica oculto e não garante evolução. Jovens reais só aparecem
   quando a data de nascimento foi importada com origem REAL; isso não prova
   inscrição formal numa categoria. Ainda faltam desenvolvimento, promoção,
   inscrição em torneios de base, gestão independente de equipes e categorias
   reservas. Próximo: implementar ligas/tabelas completas, premiação e
   movimentação entre divisões somente com calendário e regulamentos por edição
   confirmados; validar janelas, consentimento e finanças antes de qualquer
   negócio; depois imprensa, torcida, seleções, carreira de pessoas e legado.
6. **Interface, calibração e entrega:** painéis integrados e cenários de
   aceitação T01–T24.

**Aceite para a IA esportiva:** com treinador fraco versus forte, perfil ofensivo
e controle da equipe mudam e o efeito aparece nos dados da partida, sem
predeterminar placar. Trocar treinador ou negociar jogadores deverá futuramente
alterar elenco, tática, finanças e resultados usando eventos persistentes.
O efeito é explicado por fatores observáveis — não roteirizado nem garantido.

## Importação Sportmonks

Execute `python import_sportmonks.py --year 2026` com
`SPORTMONKS_API_TOKEN`, `SPORTMONKS_BRAZIL_COUNTRY_ID` e
`SPORTMONKS_DATA_LICENSE` configurados no ambiente. O processo só publica as
temporadas se encontrar A, B e C sem ambiguidade e importar clubes e elencos;
uma falha deixa os dados ocultos e permite nova tentativa. A cobertura da Série
C e os direitos de uso precisam ser confirmados com o provedor antes de importar.
Configure o token somente como segredo do ambiente; nunca o cole em arquivos,
commits ou conversas. Acesso à API no plano gratuito não concede automaticamente
direito de redistribuir os dados no site.
As páginas da API documentam `nationality_id`, `date_of_birth` e os campos
`start`/`end` dos registros de elenco como datas contratuais. A importação agora
guarda nacionalidade e datas de contrato quando fornecidas, ligadas à fonte e à
licença configurada. Preencher `SPORTMONKS_DATA_LICENSE` não comprova por si só
direito de redistribuição; o plano atual começa em €29/mês para até cinco ligas
e a página de preços consultada não concede explicitamente esses direitos.
Confirmar a permissão comercial/de exibição com o provedor antes da publicação.
O calendário importa apenas data e participantes das partidas, não placares
reais. Os resultados da carreira serão simulados pelo futuro motor de partidas.

## Fontes alternativas verificadas em 2026-12-19

### Mercado e contratos

- [Sportmonks — Team Squad](https://docs.sportmonks.com/v3/endpoints-and-entities/endpoints/team-squads/get-team-squad-by-team-id.md):
  `start`/`end` são documentados como início/fim do contrato. `end: null`
  permanece "término não informado"; não é tratado como contrato sem prazo.
- [Sportmonks — Player](https://docs.sportmonks.com/v3/endpoints-and-entities/entities/team-player-squad-coach-and-referee.md):
  documenta `nationality_id` e `date_of_birth`; include aninhado
  `player.nationality` devolve a relação de nacionalidade.
- [Sportmonks — Transfers](https://docs.sportmonks.com/v3/endpoints-and-entities/entities/other.md):
  registra data, tipo, `amount` e `completed`; a documentação não define
  `amount` especificamente como taxa nem fornece contrato vigente.
- [Sportmonks — planos](https://www.sportmonks.com/football-api/plans-pricing/):
  Starter publicado a €29/mês para cinco ligas. A página lista acesso a dados
  profissionais, mas não esclarece licença para redistribuição em produto.
  Confirmar a permissão diretamente com o provedor.

Janelas da CBF variam por temporada/competição. A pesquisa não confirmou um
documento oficial acessível para as datas aplicáveis; nenhuma data será
presumida ou hardcoded. Validar o RGC/calendário oficial de cada edição antes
de habilitar negociações.

### Footy Cap — dados financeiros

O feed é reutilizável gratuitamente, inclusive em projeto comercial, com link
visível para Footy Cap e manutenção das fontes originais citadas. Atualize o
snapshot brasileiro com `python update_footycap_finances.py`. A importação
guarda receita total e recorrente, salários do elenco, salários auditados
quando disponíveis e dívida líquida. Valores nulos permanecem indisponíveis;
moeda, data, nível de confiança e fonte original são exibidos no painel.
O feed descreve receitas, salários de elenco, dívida e outras figuras citadas.
Campos `available` observados incluem alocações/GAM da MLS, não caixa livre dos
clubes brasileiros. O snapshot brasileiro cobre 20 clubes da Série A, não as
Séries B/C. Caixa e orçamento livre não são calculados desses campos.

- [football-data.org](https://www.football-data.org/pricing) tem plano grátis
  com 12 competições, incluindo a Série A brasileira, mas sem elencos; squads e
  escalações aparecem no plano de €29/mês. A lista grátis não inclui Série B
  nem C ([cobertura](https://www.football-data.org/coverage)).
- [TheSportsDB](https://www.thesportsdb.com/documentation) documenta busca e
  elenco de jogadores via API gratuita, com limites; os termos restringem a
  modalidade grátis a desenvolvimento/testes e exigem plano pago para uso
  comercial/publicação em lojas. A cobertura brasileira A–C não está garantida
  e não encontrei campo de overall documentado
  ([planos](https://www.thesportsdb.com/pricing),
  [termos](https://www.thesportsdb.com/docs_terms_of_use.php)).
- [Wikidata](https://www.wikidata.org/wiki/Wikidata:Licensing) publica dados
  estruturados sob CC0 e pode ajudar com identidade/biografia; afiliação a
  clubes é incompleta e não é uma fonte de ratings esportivos.
- [OpenLigaDB](https://www.openligadb.de/lizenz) oferece dados comunitários sob
  ODbL, sobretudo resultados/competições; cobertura e atualização variam, sem
  ratings ou elencos completos confirmados para o Brasil.
- [Sportmonks](https://www.sportmonks.com/football-api/plans-pricing/) inclui
  dados de elencos e estatísticas de jogadores, mas o preço publicado começa em
  €29/mês; o trial de 14 dias não é uma fonte grátis permanente. A cobertura
  A–C e os direitos de redistribuição precisam de confirmação contratual.

**Conclusão:** não foi encontrada uma fonte gratuita, aberta e licenciada que
garanta elencos completos das Séries A–C e ratings overall. Preferir estatísticas
observadas com proveniência; ratings overall ficam ausentes ou simulados até
haver fonte e licença adequadas. Dados explicitamente sem licença não serão
importados nem tratados como ratings verificados.
