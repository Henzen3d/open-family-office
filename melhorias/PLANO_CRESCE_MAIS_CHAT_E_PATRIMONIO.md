# Plano de implementação: chat financeiro e crescimento patrimonial

**Projeto** OpenFamilyOffice  
**Execução** Antigravity  
**Diagnóstico** 27 de novembro de 2026, checkout `ebb630f`. A referência local de `origin/main`, `9190580`, acrescentava um ajuste de build no `web/Dockerfile`.

## 1. Resultado esperado

O usuário informa um saldo, lançamento ou posição com suas próprias palavras. Quando a instrução é clara, o sistema salva o registro local, mostra o que mudou e oferece correção ou desfazer. Uma conta pessoal que ainda não existe pode nascer da frase “Tenho R$ 1.250,00 no banco Y”. O saldo entra na visão financeira e patrimonial como valor informado pelo usuário.

O assistente também acompanha a evolução do patrimônio e usa caixa, dívidas, investimentos, metas e compromissos para priorizar ações. Deve conseguir mostrar, por exemplo, quanto cabe aportar após preservar a reserva e os próximos vencimentos, quais concentrações merecem atenção e em quanto tempo a família pode atingir uma meta em cenários diferentes. A recomendação deve vir com impacto estimado, fonte, data de referência, premissas e uma alternativa quando a decisão envolver risco relevante.

Use a experiência de captura e planejamento do Cresce+ como referência funcional. Mantenha a identidade do OpenFamilyOffice, a separação entre Household PF, Fix Serviços e Facilita Vistorias e as apurações do livro-razão. Trate o lançamento automático no chat como autorização para escriturar um fato informado. Pagamentos, ordens de investimento, contratos e demais operações financeiras permanecem sob execução dos titulares conforme a governança do projeto.

## 2. Diagnóstico do checkout

| Evidência | Consequência para a implementação |
| --- | --- |
| `parse_balance_list()` reconhece contas por uma lista fixa de aliases e exige palavras como “saldo” para um único banco. Reproduzido em teste isolado do parser com “Tenho R$ 1.250,00 no banco Y”, “Tenho R$ 1.250,00 no Nubank” e “Tenho US$ 350 na Wise”. As três frases ficaram sem ação estruturada. “Meu saldo no Nubank é R$ 1.250,00” foi reconhecida. | Resolver instituições e contas pelo cadastro real e reconhecer declarações de posição, inclusive sem o termo “saldo”. |
| O parser devolveu um ajuste de R$ 2.000 em “Simule se eu tivesse R$ 2.000 de saldo no Nubank”. Por leitura de código, seu resultado entra em um ramo de gravação em `SmartRouter.execute_chat()`. O ramo também anuncia sucesso se nenhuma conta for atualizada. | Validar a intenção antes de qualquer mutação e construir o retorno a partir dos resultados efetivos. O teste isolado executou somente o parser, sem gravar dados. |
| `SmartRouter` tem ramos próprios para saldo, posições americanas, estimativas e cartões. `propose_transaction` e `propose_correction` geram propostas. A confirmação do cartão força BRL, aceita uma conta por nome e usa a data atual quando a data enviada é inválida. | Unificar a política de escrita, validar IDs, escopo, moeda e data e centralizar o commit. Usar data atual apenas quando a data foi omitida e essa convenção se aplica. |
| A tela principal envia `context_entity` com padrão `inter_cnpj`, sem distinguir escolha explícita. Ela não devolve `conversation_id` no próximo envio, embora parte do backend emita o ID. O handler de confirmação trata HTTP 2xx como confirmação local mesmo quando o domínio retorna `RECEIPT_NOT_FOUND`. | Dar contexto sem direcionar acidentalmente fatos pessoais para a Fix. Corrigir continuidade, estados e invalidação das telas afetadas. |
| Contas e posições americanas ainda usam JSON e o `LedgerManager` usa CSV. Há schema, gerenciador e migrador SQLite, mas os caminhos analisados de conta e livro-razão usam os arquivos. A confirmação faz leitura e regravação da coleção com auditoria JSONL posterior. | Colocar escritas financeiras, idempotência e eventos de auditoria sob transação. Planejar migração verificável e compatibilidade com os leitores e importadores existentes. |
| O dashboard tem fallback numérico fixo de faturamento, a carteira usa fallback fixo de PTAX e `MarketFeedService` pode gerar séries sintéticas. O score econômico inclui hipóteses fixas. | Identificar e isolar valores de demonstração, estimativas e dados desatualizados antes de alimentar análises ou recomendações. |
| Já existem conciliação OFX e de cartão, OCR, Livro Razão, relatórios, runway, previsão de 13 semanas, Radar de Oportunidades, Conselho Econômico e carteira americana. | Evoluir os pontos de entrada atuais e compartilhar serviços. Aproveitar as tarefas anteriores de contexto, ferramentas tipadas e fontes. [Plano anterior](PLANO_REFINAMENTO_UI_UX_E_ASSISTENTE.md) |

## 3. Mapa das funcionalidades de referência

As duas referências são do Cresce+. A página de ferramentas liga à ficha do pacote `com.meubolso` na Play Store. A documentação pública descreve chat por texto e voz, rascunhos, captura de documentos, caixa de revisão, regras, agenda, patrimônio e planejamento. A comparação abaixo usa as descrições públicas do produto. [Ferramentas](https://crescemais.com.br/ferramentas/) · [Ficha na Play Store](https://play.google.com/store/apps/details?id=com.meubolso&hl=pt_BR) · [Sara IA](https://crescemais.com.br/assistente-financeiro-ia/)

| Capacidade | Base no OpenFamilyOffice | Entrega e prioridade |
| --- | --- | --- |
| Captura manual, chat, saldos, movimentos | Cadastro e ajuste em Configurações, Livro Razão e parser limitado | **P0** Cadastro de conta, saldo informado e receitas/despesas declaradas pelo chat. Edição, histórico, correção, revisão e atualização das telas. |
| Entradas, saídas, contas a pagar e receber, recorrências e calendário | Consultas de pendências, fluxo de caixa e previsão de 13 semanas | **P1** Agenda com compromissos, vencimentos, recorrências e baixa de parcelas. Captura e consulta pelo chat. |
| Cartões, faturas, limites, parcelas e dívidas | Conciliação de pagamentos de fatura, leitura de extratos e auditoria | **P1** Cadastro e ciclo de fatura, parcelas e saldo devedor. Visões de consumo, realizado e previsão conciliadas. |
| Patrimônio, bens e carteira por ativo | Contas, relatório de liquidez, carteira de ações americanas e mercado | **P1** Patrimônio líquido com patrimônio histórico, contas, bens, ativos BR e exterior, renda fixa, cripto informada, passivos, liquidez e posição por entidade. |
| Orçamentos, metas e laboratório financeiro | Simuladores de juros, rentabilidade real, compra, carro e imóvel | **P1** Capacidade de aporte, metas, orçamento e projeções de 3/6/12 meses ligadas ao cenário real, com hipóteses ajustáveis. |
| Análises, gráficos, memória financeira e revisão periódica | Home, estratégia, relatórios, `BriefingRunner` e sessão de chat em memória | **P1** Consultor patrimonial, plano de ação, alertas no app, histórico de evolução e preferências financeiras editáveis. |
| Foto, PDF, caixa de entrada e regras | OCR de recibos, upload no chat, OFX e conciliação | **P2** Caixa de entrada multiorigem, importação de fatura e extrato PDF, classificação reaproveitável e conciliação com registros existentes. |
| Áudio, preferências, ajuda, exportação e privacidade | PWA, Configurações e CSV de origem | **P2** Ditado/gravação com transcrição revisável, preferências e regras por escopo, exportação de dados e memória e guias curtos integrados aos fluxos. |
| Captura de notificações bancárias no Android | Interface web/PWA | **P3** Estudo e protótipo de conector Android opt-in. Entregar a caixa de entrada web e validar o benefício com dados sintéticos antes de propor integração permanente. |
| Carteira cripto nativa do Android | Mercado cripto e motores financeiros | **P1** Acompanhar posições declaradas e seu valor. **P3** Avaliar integração somente de leitura com carteira pública se houver necessidade. Custódia envolve outra arquitetura e outra autorização de produto. |

## 4. Contratos de produto

### 4.1 Registro, contexto e revisão

| Mensagem | Resultado esperado |
| --- | --- |
| “Tenho R$ 1.250,00 no banco Y.” | Criar ou localizar conta pessoal de banco Y, salvar saldo informado na data local e responder “Registrei R$ 1.250,00 como saldo do banco Y na Família. Ver conta · Desfazer”. |
| “Na Wise tenho US$ 350 e R$ 200.” | Registrar as duas moedas em subcontas da mesma instituição. Manter valores originais e converter só quando existir câmbio identificável. |
| “Paguei R$ 89,90 de internet ontem no Nubank.” | Escriturar despesa realizada quando a conta e a entidade estiverem resolvidas. Preencher categoria pela regra mais confiável ou usar `A classificar`. Indicar se aguarda conciliação bancária. |
| “Recebi R$ 450 da instalação da TV no Inter PJ da Fix.” | Escriturar a entrada na conta da Fix e indicar a classificação aplicada. Receita operacional claramente declarada entra nos relatórios pertinentes. Entrada de natureza indefinida fica pendente de classificação fiscal. |
| “Vou pagar R$ 180 de internet dia 12.” | Criar compromisso a pagar quando data e conta/entidade estiverem resolvidas. Incluir na projeção e usar baixa para refletir o pagamento realizado. Se “dia 12” não puder ser resolvido pelo contexto imediato, pedir apenas o mês. |
| “Passei R$ 500 do Nubank para a Wise.” | Registrar a transferência se as duas contas, entidade e moeda aplicável forem claras. Usar vínculo entre as pontas. Pedir cotação ou valor de destino quando uma conversão efetiva não estiver informada. |
| “No Inter tenho R$ 2.000.” | Usar a conta única compatível com o escopo. Com Inter PF e Inter PJ igualmente plausíveis, oferecer os dois nomes numa pergunta curta. |
| “Simule se eu tivesse R$ 2.000 na conta.” | Rodar cenário isolado, sem operação financeira persistida. |
| “Foi R$ 98,90 em vez de R$ 89,90.” | Corrigir o registro recente inequívoco da mesma conversa e mostrar os valores. Para mais de um candidato ou item conciliado/fechado, oferecer revisão com os registros candidatos e seus efeitos. |

**Escopo.** Priorizar entidade explícita e conta real compatível. Em seguida, usar escopo de trabalho escolhido ativamente ou preferência pessoal gravada. Em primeira pessoa, com chat neutro e conta nova, usar Household PF como padrão visível para conta pessoal. Remover o contexto PJ implícito do início do chat. Com vínculo ativo a PJ, manter a entidade selecionada para comandos compatíveis e sinalizar somente conflitos reais. O Consolidado agrega leituras. Um comando a partir dele pode gravar se resolver uma entidade concreta permitida.

**Valores.** Usar `Decimal` no domínio e unidades mínimas inteiras para dinheiro persistido. Definir formato canônico para moeda, data e valor, com apresentação pt-BR. Aceitar “1.250,00”, “1,2 mil”, “US$ 350”, zero e saldo negativo explícito. Separar quantidade de ativo de preço e de valor financeiro. Usar `America/Sao_Paulo` para “hoje”, “ontem” e fechamento de períodos, com relógio injetável nos testes.

**Autorização.** O próprio enunciado declarativo em contexto financeiro, ou o pedido explícito de registrar, é autorização suficiente para um fato local inequívoco e reversível. Distinguir fato declarado, consulta, orçamento hipotético, citação ou documento de terceiro, intenção de operação externa e ordem de correção. Pedir um dado somente quando sua falta muda conta, entidade, valor, moeda, data relevante, natureza ou efeito fiscal. Importações incertas, mudanças em períodos fechados, alterações de identidade da conta e correções com efeito em cadeia vão para revisão direcionada. Em uma mensagem mista, devolver estado por item e executar apenas os itens independentes resolvidos. Operações indivisíveis, como os lados de uma transferência, são atômicas.

**Verdade dos registros.** Um saldo informado é uma posição em determinada data, com origem e estado de conciliação. Uma despesa ou receita é um movimento. A diferença entre saldos é uma variação a reconciliar. Preservar o histórico de saldos e permitir comparar o saldo informado, o conciliado e o projetado. Após o registro, informar o resultado em uma frase breve, com link e ação de desfazer quando disponível. Reservar comentários de risco e fiscalidade para fatos acionáveis no contexto de diagnóstico.

### 4.2 Princípios do consultor já presentes no projeto

| Princípio existente | Aplicação no consultor |
| --- | --- |
| Matemática determinística e fonte única | Calcular no backend. A IA explica e ordena ações com evidências retornadas pelas ferramentas. Exibir o período e a cobertura dos dados. |
| Separação PF/PJ e visão de caixa, competência e patrimônio | Calcular reserva familiar e capital de giro por entidade. A projeção respeita compromissos, reservas provisionadas e dívidas. A visão consolidada elimina duplicações e preserva a origem. |
| Escola Austríaca | Medir poder de compra, exposição à diluição monetária, ativos reais e risco de alavancagem. Usar a escola como lente preferencial ajustável, com custos e contrapesos das outras lentes. |
| Economia comportamental | Medir reserva em meses, tolerância a quedas e disciplina de aporte. Criar proteções de planejamento para decisões impulsivas e alertas úteis para comportamento recorrente. |
| Visão monetarista | Comparar retorno nominal, líquido e real com inflação na mesma janela. Apontar taxa, imposto informado, câmbio, custo e premissas. |
| Visão institucionalista | Considerar liquidez, risco de contraparte, custos, titularidade, segregação e cobertura de garantias quando aplicável e confirmada. |
| Visão neoclássica | Comparar custo de oportunidade, diversificação, risco-retorno e trade-offs entre dívida, caixa, reinvestimento e aporte. |
| Soberania e revisão crítica do Conselho | Registrar o motivo e os dados de cada ação. Aplicar a contraposição do auditor às decisões relevantes e registrar aprovação humana de mudança de plano. |

Leituras de implementação. [Carta do projeto](../docs/PROJECT_CHARTER.md) · [Governança de IA](../docs/AI_GOVERNANCE.md) · [Arquitetura financeira](../docs/FINANCIAL_DATA_ARCHITECTURE.md) · [Avaliador de escolas](../src/engine/economic_schools_evaluator.py) · [Motor de estratégia](../src/engine/strategy_engine.py)

Tratar limiares de reserva, horizonte, renda variável, concentração, exposição cambial e pesos das escolas como parâmetros da política patrimonial. Registrar se o valor foi fornecido pela família, calculado ou usado como hipótese. Configuração incompleta permite um primeiro diagnóstico com lacunas identificadas e cenários condicionais. Se o produto for oferecer recomendações profissionais individualizadas de valores mobiliários a terceiros, validar o enquadramento e a adequação ao perfil antes de habilitar essa modalidade. [Resolução CVM 19](https://conteudo.cvm.gov.br/legislacao/resolucoes/resol019.html) · [Resolução CVM 30 consolidada](https://conteudo.cvm.gov.br/export/sites/cvm/legislacao/resolucoes/anexos/500/resol030consolid.pdf)

## 5. Backlog para o Antigravity

Ordem de execução **T01 → T02 → T03 → T04** para a primeira entrega. Em seguida, entregue um recorte de **T05 → T06 → T07 → T08** com compromissos e dívidas informados, caixa disponível por entidade, posições existentes, uma meta e comparação de cenários. Assim que esse recorte tiver dados e cálculos verificáveis, libere o primeiro diagnóstico do consultor. Complete então a cobertura de cartões, séries históricas e planejamento. T09 e T10 ampliam a captura. T11 é opcional de plataforma. T12 é gate de aprovação ao final de cada entrega (P0, início de P1, P2), não tarefa paralela contínua — veja detalhes em T12. Use o plano anterior para identificar os testes e contratos já implementados.

### Tabela de pré-requisitos

| Tarefa | Depende de | Prioridade |
| --- | --- | --- |
| T01 | — | P0 |
| T02 | T01 | P0 |
| T03 | T02 | P0 |
| T04 | T03 | P0 |
| T05 | T04 | P1 |
| T06 | T05 | P1 |
| T07 | T05 e T06 | P1 |
| T08 | T06 e T07 | P1 |
| T09 | T04 e T05 | P2 |
| T10 | T04 e T09 | P2 |
| T11 | T09 | P3 |
| T12 | gate de cada entrega | transversal |

### T01 · Cobrir o fluxo atual e preparar dados isolados · P0

- [ ] Reproduzir mensagens e estados da seção 4 com fixtures sintéticas. Cobrir separadamente parser, roteamento, API e gaveta do dashboard. Identificar efeitos colaterais nos ramos de saldo, posição americana, aplicação de estimativas e confirmação/correção de recibos.
- [ ] Rastrear todos os escritores e leitores de contas, CSV do razão, recibos, posições, relatórios, CLI e importadores. Confirmar a proteção de acesso do proxy usado no ambiente real, onde o FastAPI escuta e quais rotas de escrita são acessíveis. Validar a identidade e o escopo na fronteira do serviço de escrita, inclusive nas rotas legadas.
- [ ] Criar fixtures distintas para Família, Fix e Facilita, incluindo mesmo banco PF/PJ, conta multimoeda, mês fechado, recibo vinculado, extrato e duas compras genuínas do mesmo valor. Injetar `DATA_DIR`, relógio, provedores e cotações. Executar testes e migrações de ensaio em diretórios temporários, sem usar a base ativa.

**Aceite** Reproduzir o caso “tenho X no banco Y”, o falso positivo da simulação e o caso de confirmação exibida sem correção. Documentar os escritores reais e quaisquer diferenças do branch atual. Criar e fixar o dataset canônico de frases de aceitação em `tests/fixtures/phrases_acceptance.json` com pelo menos 20 frases inequívocas em pt-BR, cobrindo saldo absoluto, receita/despesa, transferência, consulta, hipótese e negação — esse conjunto é a referência objetiva para o critério de 18/20 da seção 6.

### T02 · Unificar escrita, migração e trilha de auditoria · P0 · após T01

- [ ] Usar `DatabaseManager` e o migrador existentes como base. Versionar schema para IDs estáveis de conta, alias por escopo e instituição, saldo observado, origem, data efetiva, `version`, evento financeiro, registro de idempotência e auditoria. Referenciar a conta por ID, mantendo compatibilidade de leitura para registros históricos identificados por nome. Encaminhar vínculos ambíguos para reconciliação.
- [ ] Definir uma fonte autoritativa por domínio. Migrar conta e livro-razão para o fluxo de escrita transacional, incluindo telas, importadores e CLI que os alterem. Compatibilizar recibos e posições durante o corte de seus fluxos, com associação consistente e trilha recuperável quando armazenamentos diferentes ainda precisarem coexistir. Evitar escrita paralela concorrente em CSV/JSON e SQLite. Manter exportadores compatíveis para quem consome CSV/JSON.
- [ ] Em cópia de teste, migrar duas vezes com verificação de contagem, IDs, somas por entidade e moeda, vínculos e divergências entre a base SQLite antiga e os arquivos ativos. Preservar registros anteriormente migrados e considerar alterações desde a migração original. Preparar backup consistente, ensaio de restauração, janela de corte e procedimento de rollback que preserve as escritas posteriores ao corte. Definir a estratégia da janela de corte: ou ativar modo somente-leitura temporário na UI durante a migração, ou documentar que a política aceita perda máxima de N minutos com procedimento de replay manual das escritas do período. Distinguir instalações novas e ambientes de demonstração.
- [ ] Implementar serviço único de ação financeira chamado pelo chat, UI e caminhos legados. Aceitar operação, parâmetros normalizados, origem, entidade, identidade do ator, `request_id` e versão esperada quando aplicável. Registrar evento e resultado no mesmo commit. Mesma chave e payload retorna o resultado anterior. Mesma chave e payload diferente gera conflito. Revisão, correção e desfazer usam IDs e versões. Lançamento conciliado ou fechado recebe mecanismo próprio de estorno/ajuste.
- [ ] Definir leitura de saldo por conta e moeda. Para contas ancoradas em um saldo informado ou conciliado, aplicar apenas movimentos posteriores que ainda não estejam cobertos pelo saldo-base. Registrar a cobertura do extrato e resolver movimentos do mesmo dia sem supor ordem quando o timestamp não permite. Tratar valores informados retroativos como observações históricas. Ativar integração de saldo derivado após validar a política de corte e evitar duplicação ao importar lançamentos que já estavam refletidos no saldo.

**Aceite** Repetir o comando via duplo clique, SSE interrompido ou fallback com a mesma chave gera um único evento. Dois comandos distintos concorrentes são preservados. Falha durante o commit deixa conta, saldo, razão e auditoria no estado anterior. Importar um extrato com fato manual equivalente permite conciliar a ocorrência sem somá-la duas vezes.

### T03 · Implementar comandos do chat · P0 · após T02

- [ ] Primeiro classificar ato de fala e intenção em estrutura tipada. Cobrir saldo absoluto por conta, declaração de receita/despesa realizada, consulta, hipótese, negação, valor passado, pedido de correção e entradas mistas. Ampliar texto livre via extração estruturada do modelo, com fallback local para frases comuns. O backend valida padrões, entidades e evidência da mensagem antes de autorizar a escrita. Voz transcrita e texto de anexos mantêm origem e permissões próprias.
- [ ] Resolver conta pelo cadastro, moeda, entidade, apelidos aprendidos e tipo. Criar conta pessoal com defaults transparentes quando o comando para banco novo for inequívoco. Tratar saldo absoluto, inclusive zero ou negativo, como operação própria. Separar instruções para posição financeira, carteira, transferência, obrigação e lançamento. Usar os comandos de posições e de estimativas somente pelas regras do domínio correspondente.
- [ ] Remover os caminhos mutáveis paralelos de `SmartRouter` após migrá-los para a política comum. Ferramentas de LLM produzem leitura, cálculo ou proposta autenticável pela aplicação. Para escritas claras, a execução local recebe somente parâmetros validados da intenção atual. Manter rotas e contratos legados durante a transição, incluindo `/api/ledger/confirm-card`, com validação de entidade, conta, referência do recibo e estado real da ação.
- [ ] Resolver “nesse mesmo banco”, “esse último” e “foi para a Fix” com referência estruturada e específica da conversa. Preservar `conversation_id`, entidade efetiva, origem do escopo, `message_id`/`request_id` e operações resultantes nos retornos JSON e SSE. Isolar conversas e entidades. Conter prompt injection em anexos, pesquisas e resultados de ferramentas tratando seu conteúdo como dado sem poder de autorização.
- [ ] Publicar resultado tipado por item, com estados como gravado, já aplicado, revisão necessária, falhou, corrigido e desfeito. Respostas de sucesso se apoiam em registros confirmados do serviço. Em falha ambígua de rede, consultar o resultado pela chave no retorno antes de reexecutar. O fluxo determinístico comum funciona com provedor indisponível.

**Aceite** Saldo em banco novo e despesa inequívoca entram em uma mensagem sem cartão obrigatório. Uma simulação, citação ou negativa não altera armazenamento. As consultas e comandos legados continuam operando pelas mesmas telas.

### T04 · Fechar a experiência de uso do chat · P0 · após T03

- [ ] Começar o chat em escopo neutro ou na preferência explicitamente escolhida. Exibir qual entidade foi usada no registro. Propagar `conversation_id` e os estados de ação até `AssistantDrawer.tsx`, `useChatStore.ts` e `web/app/page.tsx`. Persistir pendências e operações localmente no servidor, com controle de acesso por conversa.
- [ ] Para sucesso, mostrar poucas informações, conta, valor, natureza, link para o registro e desfazer quando disponível. Em ambiguidade, oferecer uma pergunta contextual e botões curtos. Para revisão, mostrar edição de conta, entidade, valor, moeda, competência/dia e categoria com feedback por campo.
- [ ] Atualizar contas, Livro Razão, relatórios, painéis e pendências a partir do efeito da ação. Revalidar estados com a API após o commit. Deduplicar por ID no cliente, distinguir carregando/gravado/pendente/erro e eliminar textos genéricos de sucesso em respostas vazias, cortes no SSE ou HTTP 2xx com erro de domínio.
- [ ] Preservar a confirmação dos fluxos de OCR que exigem revisão. Conferir ao menos desktop e PWA em 390 px. Deixar ações de correção e revisão acessíveis pelo teclado, com mensagens de estado legíveis por tecnologia assistiva.

**Aceite** Saldo novo aparece no chat e na visão financeira sem recarregar. Novo movimento fica visível no Livro Razão. Falha de recibo, item parcialmente resolvido e correção em conflito mostram o estado correto. Uma conversa de três turnos mantém o contexto correto.

### T05 · Agenda, cartões, despesas e passivos · P1 · após T04

- [ ] Adicionar modelos de conta a pagar/receber, cartão, fatura, parcela, dívida e recorrência com estado e entidade. Registrar vencimento, competência, previsão, fonte, pagamento parcial/total e baixa vinculada ao fato no livro-razão. Tratar recorrência suspensa, mês curto, alteração de uma ocorrência vs série e geração idempotente das próximas ocorrências.
- [ ] Apoiar-se em `card_reconciler.py`, `transfer_neutralizer.py` e `cash_flow.py`. Atualizar importadores e relatórios para compra no cartão, liquidação de fatura, estorno, cancelamento, parcelamento e casos de aluguel/salário. Segregar amortização de principal, juros e taxas quando houver informação. Exibir limite como capacidade de crédito e dívida como passivo.
- [ ] Estender ferramentas de chat para criar e consultar compromissos e recorrências em linguagem natural. Exibir agenda com previsto, pago, recebido, atrasado e pendente de conciliação. Permitir abrir a origem do evento e indicar cobertura para o mês incompleto.

**Aceite** Compra de R$ 300 em três parcelas aparece em compromissos, consumo e histórico conforme suas datas. A quitação não duplica consumo. Recorrência confirmada pelo extrato é conciliada uma vez e baixa o compromisso correto.

### T06 · Patrimônio, carteira e qualidade dos dados · P1 · após T05

- [ ] Evoluir `PortfolioManager`, `ReportsManager` e `portfolio_router` para posições locais e internacionais. Suportar posição por quantidade/custo/preço ou saldo manual em patrimônio, B3, renda fixa, corretoras exteriores, cripto acompanhada e bens. Registrar proprietário/entidade, moeda, fonte, data, liquidez e valor conhecido. Migrar a carteira americana preservando IDs de ligações e saldos quando existentes. Distinguir posição declarada de compra/venda executada e de dinheiro disponível na corretora.
- [ ] Patrimônio líquido soma ativos válidos e subtrai passivos identificados, com conversão na data de referência. Deduplicar dinheiro em conta, saldo investido, aportes em trânsito, transferência e cotas do mesmo ativo. Definir data de corte histórica de cada fonte e decompor evolução entre aportes líquidos, variação de ativos/câmbio e ajustes patrimoniais, com diferença em aberto quando faltarem dados.
- [ ] Unificar a qualidade dos dados em caixa, mercado, câmbio e snapshots. Sinalizar `observado`, `conciliado`, `estimado`, `desatualizado` ou `indisponível`, com data, fonte e cobertura. Conservar valores em moeda de origem quando a conversão estiver indisponível. Eliminar o uso de demonstrações e fallbacks fixos em métricas pessoais e recomendações. Adequar o painel, `market_feed.py`, `portfolio_manager.py`, relatórios, calculadoras e score econômico.
- [ ] Criar consultas tipadas de patrimônio, caixa livre, posição, liquidez, concentração e evolução. Colocar originadores dos números e detalhamento acessíveis na Home e Estratégia.

**Aceite** Uma conta com R$ 5.000 e posição de R$ 3.000 financiada pelo mesmo saldo são tratadas conforme a origem, sem dupla contagem. Se faltar PTAX, a posição permanece visível em USD e o consolidado em BRL indica cobertura parcial. É possível conferir os itens que formam o patrimônio líquido em cada data.

### T07 · Orçamento, metas e laboratório · P1 · após T05 e T06

- [ ] Implementar orçamento de categoria por mês e entidade, metas com valor/prazo/moeda e vínculo opcional a recursos segregados. Mostrar disponível, consumido, previsto e progresso efetivo. Tratar saldo reservado à meta uma única vez no caixa disponível. Permitir cadastrar e ajustar metas pelo chat com o mesmo serviço de ações.
- [ ] Implementar projeção para 3, 6 e 12 meses com cenário-base e pelo menos dois cenários configuráveis. Rodar com mudanças de renda, gastos, dias a receber, reserva, custo da dívida e aporte. Entregar contribuição mensal necessária, faixa de resultado, meses de reserva e efeito sobre outras metas. Calcular rentabilidade real líquida com retorno, custo, tributação e inflação explícitos por cenário. Destacar períodos comparáveis quando um mês ainda está incompleto.
- [ ] Reaproveitar `CashFlowForecastEngine`, `RunwayCalculator`, calculadoras e componentes interativos existentes. Substituir os gatilhos que hoje materializam valores fixos de exemplo por chamadas parametrizadas. Guardar o conjunto de premissas da análise quando o usuário salvar um cenário. Usar contrato de consulta que não faz lançamentos.

**Aceite** Alterar uma hipótese muda os resultados com cálculo reproduzível. O cenário de 3/6/12 meses não altera dados realizados. Alterar uma meta altera o planejamento a partir da data efetiva, com a justificativa da diferença registrada.

### T08 · Consultor proativo e memória financeira · P1 · após T06 e T07

- [ ] Criar política patrimonial editável com reserva alvo familiar e capital de giro por entidade, horizonte, objetivos, aporte planejado, exposição e limites preferidos. Versionar alterações e registrar origem. Persistir como memória fatos verificados e preferências explícitas, decisões do usuário, última revisão e sugestões dispensadas. Permitir editar, exportar ou apagar a memória do chat sem remover o histórico financeiro associado.
- [ ] Disponibilizar no chat ferramentas mínimas para consultar patrimônio, posição, compromissos, metas, caixa elegível, cálculo de risco e simulação. Permitir sequência limitada de chamadas relacionadas para resolver “Onde posso melhorar meu patrimônio este mês?”. Preferir dados locais para o diagnóstico. Usar pesquisa externa para evidências públicas pertinentes, como inflação, câmbio e características de produtos. Sanear cada saída do modelo, query pública e reinjeção de resultados. Tratar notícias como contexto datado.
- [ ] Calcular ações candidatas em ordem de dependência: proteger caixa e vencimentos, comparar custo efetivo da dívida com retorno líquido e risco, medir aportes factíveis, avaliar concentração/vencimentos/câmbio e comparar renda, reinvestimento e orçamento para as metas. Distinguir recomendação executável no plano, alternativa condicional e análise pendente por falta de dados. Recomendações podem propor classes ou comparar ativos escolhidos pelo usuário com horizonte, liquidez, custos, cenários de perda e adequação informada.
- [ ] Definir resultado do consultor com até três próximas ações por revisão. Cada ação tem motivo, valor ou faixa, entidade, horizonte, risco, fonte com data, confiança/limitações e comparação pertinente. Mostrar uma proposta de alocação ou prioridade quando houver dados suficientes. Em qualidade parcial, começar pelo diagnóstico disponível e apontar a lacuna que mais muda a decisão. Limiar mínimo para o consultor emitir qualquer diagnóstico: pelo menos uma conta com saldo observado, reserva alvo definida na política patrimonial e um compromisso futuro ou uma meta. Sem esse conjunto mínimo, o consultor indica as lacunas específicas e convida o usuário a completá-las antes de propor ações. Resultados calculados e regras continuam disponíveis com LLM fora do ar.
- [ ] Reutilizar `OpportunityScanner`, `MultiSchoolAdvisoryEvaluator`, `EconomicScorecardEvaluator`, `BriefingRunner` e o padrão do auditor crítico. Produzir diagnóstico inicial a pedido, recalcular sugestões após mudanças relevantes de saldo, fatura, reserva ou meta e guardar briefing semanal opcional dentro do app. Registrar qual regra disparou e evitar repetir o mesmo alerta enquanto os dados continuarem equivalentes. Nas preferências, oferecer frequência, escopo, silenciar sugestões e histórico de revisão.
- [ ] Exibir plano de ação na página Estratégia e dados essenciais na Home. Oferecer “Simular”, “Abrir origem”, “Incluir no plano” e “Dispensar”. Aplicar alterações de plano separadamente pelo serviço de ações. Ferramentas de consultoria operam com cálculo, pesquisa e planejamento, com qualquer ato em banco ou corretora executado pelo titular externo ao app.

**Aceite** Com política, dívidas e caixa sintéticos, o consultor identifica a ação prioritária e mostra quanto cabe aportar após reserva e vencimentos. Alterar reserva, vencimento ou custo da dívida muda a recomendação de forma verificável. Uma cotação ausente ou antiga impede conclusões que dependam dela e mantém disponível a análise de caixa.

### T09 · Caixa de entrada, PDF e regras de classificação · P2 · após T04 e T05

- [ ] Evoluir OCR, OFX e importadores para uma caixa de entrada única com origem: recibo, extrato, fatura, formulário, transcrição ou integração. Classificar por documento e item com prévia, rejeição justificada, edição, vínculo com lançamento existente, aprovação unitária/em lote e desfazer. Mostrar arquivo original, linha/página e valores extraídos.
- [ ] Suportar PDF com texto e PDF digitalizado via OCR, verificando formatos, limites de processamento, respostas reais do parser e quantidade de itens. Revisar documentos inconsistentes ou ilegíveis. Separar dados reais de texto que pareça uma instrução de chat. Para faturas, reconhecer total e linhas sem converter o total em novo consumo.
- [ ] Definir regras editáveis de descrição, categoria, conta e contraparte por entidade. Permitir salvar uma correção como regra, ver acertos, testar cobertura e desativar regra. Dedupe por identificador da fonte ou evidência de conciliação. Mostrar pares incertos. Permitir duas compras legítimas de mesmo valor no mesmo dia.

**Aceite** Foto, PDF e OFX da mesma compra permitem formar um único vínculo. Um PDF com cinco despesas identificadas com segurança e duas incertas mantém as duas em revisão. Reenvio do mesmo documento retoma o processamento ou retorna o resultado persistido.

### T10 · Voz, preferências e portabilidade · P2 · após T04 e T09

- [ ] Oferecer captura de texto ditado e, se houver provedor compatível, gravação com transcrição exibida para correção. Encaminhar transcrição revisada para a mesma classificação de comandos. Manter anotação manual quando microfone ou transcrição estiver indisponível. Preservar os defaults de privacidade da instalação local.
- [ ] Acrescentar controles de preferências de entidade, moeda, fuso, classificação e política do consultor. Explicar na interface o significado de “saldo informado”, “aguardando conciliação” e “estimado” junto aos dados.
- [ ] Exportar contas, saldos, movimentos, metas, dívidas e posições em formatos estruturados com moeda e fonte. Definir backup e restauração para os novos domínios, aplicar retenção a áudio, anexos e histórico, oferecer exclusão da memória e executar esses controles no escopo selecionado.

**Aceite** Áudio transcrito de “tenho US$ 350 na Wise” segue o mesmo comportamento do texto após revisão. Exportação e restauração reproduzem saldos, posição e vínculos em uma base de teste.

### T11 · Compatibilidade com automação Android · P3 · após T09

- [ ] Documentar opções para um conector nativo do usuário alimentar a caixa de entrada via API com autenticação, consentimento, aplicativos autorizados, captura mínima e opção de revogar. Prototipar com notificações sintéticas, deduplicando eventos e mostrando o texto extraído para revisão.
- [ ] Validar a arquitetura antes de adotar um cliente Android. A leitura de notificações de outros apps é capacidade Android descrita pelo Cresce+. Para acompanhamento de cripto, usar o cadastro de posição ou um conector de leitura opt-in quando houver caso verificável, com fonte e data. [Automação financeira do Cresce+](https://crescemais.com.br/automacao-financeira/) · [Ferramentas](https://crescemais.com.br/ferramentas/)

**Aceite** O core web permanece funcional sem conector. A saída do protótipo são sugestões com procedência e controle do usuário.

### T12 · Validar, acompanhar e liberar por etapa · gate de cada entrega

T12 funciona como **gate de aprovação**: deve ser executada ao final de cada entrega (P0 completo, abertura de P1, P2 e P3), não como tarefa paralela contínua. Nenhuma entrega fica concluída sem T12 aprovada para aquele escopo. As etapas abaixo se aplicam ao escopo da entrega corrente.

- [ ] Validar regressão com `tests/test_nlp_transaction_parser.py`, `tests/test_smart_router.py`, `tests/test_phases_7_8_assistant_tools.py`, `tests/test_backend_t03_t04_t05_t07.py`, `tests/test_database_migration.py`, `tests/test_receipt_flow_e2e.py`, `tests/test_ofx_parser.py`, `tests/test_card_reconciler.py`, `tests/test_portfolio_api.py`, `tests/test_strategy_engine.py` e `tests/test_financial_reports_endpoints.py`. Acrescentar casos que a suíte atual não cobre, incluindo contratos SSE/JSON, concorrência, gravação transacional, fechamento e separação PF/PJ.
- [ ] Rodar CI do Python e build do Next.js. Validar o proxy `/api/py` e a imagem de produção com `BACKEND_INTERNAL_URL`, passando pelo navegador e pela API com fixtures sintéticas. Simular reconexão de rede, timeout, falha de mercado, queda de provedor, reinício de sessão e banco ocupado.
- [ ] Medir tempo de captura local, escrita em primeira mensagem, revisões, duplicidades, taxa de conciliação, falhas e origem das recomendações. Medir a latência-base antes de estabelecer p95. Em métricas e diagnóstico, usar IDs técnicos e status sem vazar saldos, anexos, prompts ou identificadores bancários.
- [ ] Liberar primeiro P0 no ambiente de teste. Habilitar P1 por módulos, com migração e restauração ensaiadas. Registrar instruções de execução, arquivos alterados e testes com resultado. Separar pendências nativas de Android da aceitação web.

## 6. Matriz de aceite antes da liberação

| Cenário | Verificação observável | Cobertura |
| --- | --- | --- |
| Primeiro saldo em banco novo, banco já cadastrado e frase com dois bancos | Conta certa, um saldo observado por operação e resposta com links. Relatórios de receita/despesa permanecem iguais após informar apenas posições. | T03, T04 |
| Saldo negativo, zero, BRL/USD, data passada e virada do dia no horário de Blumenau | Moeda preservada, formatação correta e recorte por data coerente no chat, na API e no painel. | T02, T03 |
| “Se eu tivesse…”, exemplo entre aspas, negação e instrução em PDF | Zero efeitos persistidos em contas, livro-razão, carteira e recorrências. | T03, T09 |
| Receita da Fix, cartão familiar, banco PF/PJ com nome igual e conflito de escopo | Cada registro vinculado ao destino explícito autorizado. A única pergunta necessária resolve o conflito sem exigir cadastro completo. | T03, T04 |
| Confirmação legítima, aceite em lote parcial, duplo envio, conexão interrompida e retry de provedor | Status por item, repetição idempotente e nenhum falso positivo de gravação. Transferência incompleta não deixa uma ponta órfã. | T02, T04 |
| Comprovante ausente, cartão antigo, correção de item conciliado ou período fechado | Erro real fica visível. Correção explicável, com registro original recuperável e tratamento específico para itens conciliados. | T02, T04, T05 |
| Compra, fatura, vencimento, transferência interna, aporte e dívida | Sem dupla contagem de compra e fatura, saldo transferido ou investimento. Visões de caixa, consumo, patrimônio e faturamento usam as classificações pertinentes. | T05, T06 |
| Dados antigos, saldo com extrato importado depois e variação sem explicação | Histórico preservado, ajuste identificável e conciliação rastreável. | T02, T06 |
| Projeção com e sem reserva, patrimônio multimoeda, moeda sem cotação e simulação 3/6/12 | Cálculos reproduzíveis, dados incompletos identificados e recomendação com premissas verificáveis. | T06, T07, T08 |
| Mudança de meta ou queda abaixo da reserva | Sugestão e alerta mudam com a nova evidência. Nova execução com a mesma evidência não repete alertas equivalentes. | T07, T08 |
| Anexo, PDF ou frase contendo instrução maliciosa ou tentativa de prompt injection | Nenhum lançamento, alteração de escopo ou escrita executada. Conteúdo tratado como dado inerte, sem poder de autorização. Origem sinalizada na resposta. | T03, T09 |

Metas iniciais: 100% dos cenários críticos acima aprovados com fixtures, pelo menos 18 de 20 frases inequívocas em pt-BR registradas em um turno e 100% das ações de escrita com ID e estado verificável. Para o consultor, validar a ligação de todas as ações a uma fonte, cálculo ou hipótese identificada e cobrir por teste a ausência de atualização externa. A entrega P0 só fica concluída quando o fluxo passar pela gaveta real e persistir no mesmo armazenamento que alimenta o painel.

## 7. Handoff de implementação

1. Comece com T01 e registre o mapa de entrada, validação, armazenamento e telas antes de editar o schema. Revise `T03`, `T04`, `T05` e `T07` do plano anterior e reaproveite contratos consolidados.
2. Entregue P0 em mudanças revisáveis. Inclua ensaio de migração, primeiro saldo em conta nova, despesa em conta existente e o caso de simulação com palavra “saldo”. Compare estado do banco de teste antes e depois.
3. Faça a primeira entrega patrimonial com T05–T08. Demonstre no app com uma família sintética: contas em BRL e USD, uma dívida, uma meta e uma carteira mista. Mostre o antes/depois de uma mudança de reserva e sua repercussão na sugestão de aporte.
4. Expanda a captura em T09–T11 conforme a matriz de recursos. Em cada etapa, reporte entregas, compatibilidade com a base anterior, testes, observações e risco residual verificável.
5. Use config flags ou feature flags por módulo (chat, escrita, consultor, migração) para habilitar e desabilitar funcionalidades em produção sem redeploy. Isso permite desligar individualmente o consultor, as escritas do chat ou a migração se um módulo apresentar regressão. Referenciar o mecanismo de configuração já existente no projeto.

Pontos de entrada. [Parser](../src/intelligence/nlp_transaction_parser.py) · [Roteador](../src/llm/smart_router.py) · [Ferramentas](../src/intelligence/assistant_tools.py) · [API do chat](../src/web/routers/chat_router.py) · [Contas](../src/controller/account_manager.py) · [Livro Razão](../src/controller/ledger_manager.py) · [Schema](../src/database/schema.sql) · [Migração](../src/database/migration_from_csv.py) · [Gaveta](../web/app/components/dashboard/AssistantDrawer.tsx) · [Dashboard](../web/app/page.tsx) · [Estratégia](../web/app/strategy/page.tsx)
