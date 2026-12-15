# Changelog

## 0.6.0 — não lançado

Inventário de **100% dos componentes** e camada de consulta para agentes de IA (impacto de evolutivas e
rastreamento de problemas sem ler o vault inteiro). Construído sobre a 0.5.0 (ainda sem tag).

Origem pelo publisher (`scope.origem`, padrão ligado)
- Componente da Microsoft sem prefixo (web resources `Sales/…`, `AppCommon/…`, `cc_MscrmControls…`, Actions e flows
  dos apps) saía só com o nome e entrava no escopo com `all: true` — num ambiente real, ~80% das notas. Agora o
  catálogo diz a origem: soluções ocultas (`isvisible eq false`, novo `_solutions_hidden.json`) e publishers da
  Microsoft provam que é do produto e o componente sai; `scope.exclude_publishers` (ex. `[Power CAT]`) tira
  publishers inteiros. Sem prova, o componente **fica** (contado em `01 Ambiente`): customização gerenciada sem
  prefixo (HML/PRD), camada `Active` e não gerenciado (DEV) não se perdem.
- Web resource `cc_<controle>/…` herda a origem do controle PCF (PCF do cliente também gera `cc_`; o exemplo do yaml
  deixou de sugerir `exclude_prefixes: [cc_]`).
- Tabelas, colunas, formulários, papéis e option sets nativos continuam (dados e segurança); só os de publisher
  excluído saem. Sem catálogo (etapa desligada ou falhou), vale a regra por nome, como antes.
- Com `all: false`, componente de solução cujo publisher tem prefixo do escopo entra pela solução mesmo sem o prefixo
  no nome (antes, processo gerenciado "Squad - Aprovar…" sumia). As notas passam a listar as soluções visíveis de
  cada componente (antes `solucoes: []` para componente gerenciado fora de `scope.solutions`).
- Ribbon: só botões que chamam web resource do escopo; botão que só chama JS nativo é contado e ignorado (era a
  maior parte das dependências de botão e o hub `Main_system_library.js`). Botão nativo que chama JS do cliente fica.
- Palavra-chave casa no início de um trecho do nome (`Contoso - X`, `Contoso.Plugins`), não no meio: `sd` casava todo
  `msdyn…` e `ion` todo `…tion`.
- O escopo do manifest ganhou `origem`, `exclude_publishers` e `microsoft_publishers`: snapshot anterior não serve de
  base para `--completar`.

Mensagem da Action, versão do kit e extras efetivos
- **Mensagem da Action clássica com o prefixo do publicador.** O contrato gravava o `uniquename` do workflow, que
  vem sem o prefixo (`buscar` em vez de `contoso_buscar`), e a URL montada com ele não existe na Web API. Agora a
  mensagem vem do `sdkmessage` ligado ao workflow (`_sdkmessageid_value`); se o ambiente recusar a coluna, a
  consulta segue sem ela e a nota avisa que o nome é o do workflow, sem prefixo (também para snapshot anterior).
- **Versão do kit no vault.** `__version__` passou a 0.6.0 (estava em 0.4.0) e é gravada no manifesto
  (`kit_version`) e no frontmatter de `00 Índice` e `01 Ambiente` (`versao_kit`).
- **Extras efetivos.** `01 Ambiente` mostrava só o que veio em `extras:`; extra ligado pelo ajuste fino `deep:`
  (ex. `deep.users`) não aparecia, e o vault tinha `Usuários/` com `extras: []`. Agora lista os extras de fato
  ligados (`extras_efetivos` no manifesto; snapshot anterior calcula pelas opções gravadas) e, com dado pessoal
  coletado, abre com um aviso.

Revisão do PR #8
- **Redirecionamento ocupado por outro componente avisa.** Se o caminho era um redirecionamento (para o componente
  que agora está em outro nome) e um terceiro componente passa a ocupá-lo, a identidade anterior é o `para` do
  redirecionamento: com link manual antigo, a nota nova ganha o aviso "Nome reaproveitado" e `nome_anterior`.
  Antes, o link antigo abria o componente errado sem aviso. O próprio componente voltando ao nome antigo só
  sobrescreve o redirecionamento.
- **`conferir` aponta link que trocou de componente.** Link manual que abria um componente antes e outro depois, sem o
  aviso de nome reaproveitado, entra no resultado (código 1). A identidade de um redirecionamento é o `para` dele.

Revisão consolidada (antes do piloto)
- **Sem cobertura, sem remoção.** Etapa que falhou, foi parcial, não rodou ou não trouxe dados — ou que depende de
  uma assim (`DEPENDS`) — não remove nem move para órfãs as notas da pasta dela: hash íntegro prova que os arquivos
  estão inteiros, não que a coleta cobriu o inventário. As notas ficam como estavam e o render diz quantas e por
  quê. Achado segue as etapas da família dele.
- **Snapshot de outro ambiente é recusado** no render, antes de gravar (URL do manifesto × `environment.url`).
- **Edição durante o render.** O render guarda tamanho e data de cada arquivo do vault antes da cópia de trabalho e
  não publica se algo mudou até a troca (a edição seria perdida); pede para rodar de novo. A trava passa a valer
  também pelo destino real do vault (`.<pasta>.dvinv.lock` ao lado dele): duas configurações com `raw_dir`
  diferente e o mesmo vault se travam.
- **Redirecionamento pela chave.** O destino é refeito a cada render pelo componente (`para: <chave>`, seções em
  `secoes`): A → B → C leva a C; componente fora do inventário aponta para a nota órfã com a anotação.
- **Links relativos.** `../Processos/A.md`, `./A`, `[[../x/A]]` e `<…>` são resolvidos a partir da nota que tem o
  link. Formatos reconhecidos em `references/vault-schema.md`.
- **Nome reaproveitado avisa.** Quando outro componente ocupa o nome de uma nota que tem link manual antigo, a nota
  nova ganha o aviso "Nome reaproveitado" (com onde está o componente antigo) e a property `nome_anterior`, que o
  analista apaga ao revisar os links.
- **Correção de regressão:** `status: aberto`, gravado pelo próprio dvinv em todo achado, contava como curadoria e
  guardava todo achado resolvido como órfão.
- **`dvinv conferir`** compara o vault antes e depois de uma publicação: chaves, curadoria (properties e texto), links
  manuais que quebraram e derivados. Código 1 se algo se perdeu.

Correções da revisão do PR #6
- **Link manual para nota que saiu.** Quando a curadoria de uma nota vai para outra (nome mudou, duplicata juntada), o
  caminho antigo ganha uma nota de redirecionamento (`tipo: redirecionamento`, `para: <chave>`) com link para a nota
  nova e para cada seção do analista que estava ali (`[[<nota nova>#<seção>]]`). Ela fica só enquanto alguma nota
  escrita por pessoas apontar para ela — notas do time inteiras e, nas notas do dvinv, o que está abaixo do
  marcador manual, no vault todo (wikilink e link Markdown); sem link, sai no próprio render. Notas do time não são
  alteradas. Caminho antigo ocupado por outro componente não ganha redirecionamento.
- **Limite de caminho do Windows em UTF-16.** O orçamento do nome (reserva, verificação da raiz e nome temporário)
  conta como o Windows: emoji e outros caracteres fora do BMP valem 2. Antes, com `len()`, o nome parecia caber e
  passava do limite.

Correções da revisão do PR #5
- **Todas as notas da chave juntas.** Com duplicata (versão anterior do kit) e nome reaproveitado ao mesmo tempo, a
  cópia vazia movida virava a referência da chave: a nota ativa nascia vazia e a anotada ficava órfã com o
  componente ainda no inventário. Agora o render considera todas as notas antigas da chave: a base é a do caminho
  atual se tiver curadoria, senão a primeira antiga com curadoria; as outras saem.
- **Duas notas com curadoria não perdem nada.** Texto e properties da outra nota são juntados à base, em
  `### Trazido de <nota> (outra nota deste componente)`; property com valor diferente aparece ali, a da base vale.
- **Nome temporário no limite do Windows.** A nota tirada do caminho (`<nome> (n)`) é encurtada para caber no mesmo
  orçamento do resto do vault; antes, nome que já terminava em ` (2)` passava de 259 caracteres.
- **Snapshot anterior reclassificado no render.** Respostas com status por expressão gravadas como sucesso por um
  snapshot do PR #4 são reclassificadas ao renderizar (as respostas guardam status e campos); não é preciso
  recoletar. Snapshot do PR #3 ou anterior (sem os campos por resposta) precisa de `--only processes --completar`.

Correções da revisão do PR #4
- **Caminho reaproveitado não apaga curadoria.** Quando um componente saía do inventário e outro ganhava o mesmo nome
  de nota, a anotação do antigo ficava só em memória e a nota era sobrescrita. Agora a nota antiga vai para
  `<nome> (n)` antes de a nova ser gravada: se o componente dela ainda existe, a curadoria segue para a nota nova
  dele; se não, ela fica em `Notas fora do inventário atual` (com curadoria) ou é removida (sem).
- **Vault já duplicado.** Com duas notas da mesma chave (versão anterior do kit), o render preferia a cópia vazia do
  caminho atual; agora fica a que tem curadoria e a outra sai. Property preservada (`status`, `responsavel`…) conta
  como curadoria também para manter nota órfã.
- **Volta da publicação.** Cada backup é devolvido por conta própria (vault primeiro): o destino dos derivados preso
  não impede mais o vault de voltar. O que não voltar é dito na mensagem, com o caminho do anterior.
- **Status dinâmico.** Resposta com status por expressão (pode ser 200 ou 500) não entra mais na saída: fica em
  `### Respostas com status dinâmico`, com o próprio esquema. A saída é só a das respostas 2xx fixas.

Correções da revisão do PR #3
- **Publicação conjunta do vault e dos derivados.** O render apagava o vault anterior antes de publicar os derivados
  (`findings.json`, `dependencies.json`), e a troca dos derivados não tinha nova tentativa nem volta: uma falha
  deixava o vault novo com os derivados anteriores só no backup. Agora os dois vão para backup, os dois novos entram,
  e qualquer falha devolve os dois anteriores; os backups só são apagados com os dois publicados
  (`publish_together`).
- **Curadoria segue a chave do componente.** Status e anotação eram preservados pelo caminho do arquivo: quando o
  nome da nota mudava (encurtamento do Windows, componente renomeado, vault em outra pasta), ficavam duas notas para a
  mesma chave e a nova, usada pelos links, vinha sem curadoria. Agora a nota nova herda da antiga pelo `chave` do
  frontmatter e a antiga sai; caminho que era de outro componente não passa a curadoria dele adiante. O render
  avisa quantas notas mudaram de nome.
- **Contrato do flow.** Tipo em lista (`["string", "null"]`), inclusive em item de array, derrubava o parser
  (`TypeError`) e o flow perdia a análise inteira (gatilho, conectores, tabelas, estrutura). Agora vira
  `String (ou nulo)`, e falha do contrato vira lacuna sem afetar o resto. A saída é só a das respostas de sucesso
  (2xx ou status por expressão); campo com tipos diferentes entre elas mostra os dois (`Integer ou String`); as
  respostas de erro ficam em `### Outras respostas (erro)`, com os próprios campos.
- **Federação.** A mesma pasta em dois `--vault` (rótulos diferentes, caminho relativo ou pasta do ambiente e raiz)
  contava cada componente como presente em duas unidades. Agora é recusada.

Contrato de entrada e saída dos processos
- Nota de cloud flow e de Action clássica ganha `## Contrato (entrada e saída)`: como o processo é chamado (HTTP com
  método e caminho, Power Apps V2/v1, manual/child flow, Copilot Studio, evento Dataverse com colunas de filtro,
  agendamento, conector), a **entrada** (nome, tipo, obrigatório, descrição) e a **saída** (campos das ações
  `Response`, também dentro de condição, switch e loop, com o status de cada resposta). Fonte: o esquema do gatilho e
  da resposta no `clientdata`; na Action clássica, os argumentos `x:Members` do XAML (`InputEntities` e
  `CreatedEntities` ficam de fora; `Target` aparece como registro da ação vinculada) e o nome da mensagem, que é o
  que vai na URL da Web API. Gatilho Power Apps v1 não tem
  esquema: a entrada é inferida de `triggerBody()['…']` e a nota diz isso.
- Só nomes, tipos e obrigatoriedade: valor de exemplo e expressão do corpo nunca são gravados. Sem chamada nova à
  API (usa o `clientdata`/`xaml` que o coletor já lia); campo novo `contract` em `processes.json`, fora da
  comparação de mudanças com snapshot de versão anterior do kit. Para ganhar o contrato num vault existente sem
  refazer tudo: `dvinv.py all --config <yaml> --only processes --completar ultimo`.

Windows: caminho acima de 260 caracteres
- Com o vault numa pasta longa, o render parava no meio com `FileNotFoundError` ao gravar nota de nome longo
  (plugin step). No Windows o nome da nota agora encurta para o caminho absoluto caber em 259 caracteres (a conta
  usa a raiz do vault, não o pid: o nome não muda entre execuções); nomes iguais depois de encurtar ganham ` (n)`.
  Se a raiz for tão longa que o nome ficaria com menos de 40 caracteres, o render para antes de gravar e sugere
  `vault_root` curto, `subst` ou LongPathsEnabled. A cópia de trabalho passou a `.dvinv-render-<pid>` (sem o
  run_id), 16 caracteres a menos. Linux e macOS não mudam.

Federação de vaults (`onde-existe`, `federar`)
- Vários vaults (unidades de negócio, ambientes) lidos juntos, sem nova extração nem credenciais: `--vault`
  repetido, `ROTULO=pasta` ou só a pasta (do ambiente ou a raiz do vault, que entra com cada `Dataverse/<AMB>`).
- `onde-existe <alvo>`: o componente em cada unidade (chave, tipo, dependentes, nota) e onde não há resultado.
- `federar --saida <pasta>`: `00 Federação.md`, `Componentes federados.csv` (mesma chave em mais de uma unidade,
  com `Mesmo GUID`), `Coincidências de nome.csv` (mesmo tipo e nome, chaves diferentes) e `Soluções federadas.csv`
  (versão por unidade e divergência). Escopo de cada vault por padrão; `--todos` para o catálogo inteiro. Saída
  determinística; só esses quatro arquivos são regravados.
- Os nós vêm dos dois CSVs de cada vault (como em `buscar`), então a ponta de dependência sem linha em
  `Componentes.csv` também entra. Leitura declarada na nota: mesma chave é origem provável comum, nome igual é
  indício, ausência não prova ausência.
- Consultas de um vault só continuam com um `--vault`; mais de um é recusado com mensagem.

Camadas de solução por componente (extra `camadas`)
- Antes só tabelas: agora todos os componentes **gerenciados** do escopo — tabelas, colunas custom (nativas com
  `deep.solution_layers_columns`), relacionamentos, option sets, formulários, views, web resources, plugin steps,
  processos, papéis, apps model-driven e site maps. Alteração direta em PRD num formulário, view ou coluna fica na
  camada do próprio componente, não na da tabela: a versão anterior não via e o ALM-07 não aparecia.
- Onde a camada de cima é `Active`, grava as propriedades que ela altera e o valor imposto (aba *Atualizado* de
  *Ver camadas da solução*); data e versão não contam como alteração; código e XML de definição (`formxml`,
  `fetchxml`, `content`, `clientdata`…) só pelo nome; valores redigidos e truncados.
- Extração mais leve por componente: `$batch` (antes uma chamada por tabela), componente não gerenciado não é
  consultado (tem uma camada só) e as alterações vêm só da camada `Active` (`eq 'Active'`) — a tabela virtual ignora
  `ne` e `msdyn_order gt`, então pedir as de todas as camadas traria a camada de base inteira. Etapa de componente que
  não rodou nem foi herdada vira lacuna, sem puxar a etapa junto (`--only solution_layers` continua leve).
  `deep.solution_layers_max` passa a contar componentes (padrão 3.000; tabelas e formulários primeiro, colunas por
  último). Nomes de tipo conferidos num ambiente real (relacionamento é `EntityRelationship`).
- ALM-07 por componente, com as propriedades alteradas na evidência; ALM-09 novo (`Active` que só muda data e
  versão). Snapshot antigo (só tabelas) continua legível; o ALM-07 dele não é comparado com o novo formato (não vira
  "resolvido").
- Vault: seção *Camadas de solução* na nota de cada componente (na tabela, também os formulários, views, colunas e
  relacionamentos dela com camada `Active`), nota `13 Camadas de Solução` e `Camadas de solução.csv`.

Correções
- Uso de campos: a coluna "citada no erro" da agregação era procurada no texto que inclui o caminho da requisição —
  o fetchXml cita as colunas do lote, então colunas sem erro iam para paginação (o caminho lento). Agora só a
  mensagem da API.
- `tests/test_pipeline.py` voltou a passar (quebrado desde a otimização do uso de campos: o assert da tabela virtual
  pegava a lacuna nova de `field_usage`, e o item acima).

Uso de campos em base grande (de horas para minutos)
- Antes de medir, uma leitura de uma linha por tabela: tabela ilegível (provedor virtual quebrado, plugin com erro no
  RetrieveMultiple) vira uma lacuna só, em vez de dezenas de chamadas — o lote de agregação que falhava era dividido
  ao meio até cada coluna (~39 chamadas por lote de 20) e depois ainda tentava paginar. Tabela vazia sai com zero
  exato sem agregação; tabela virtual não é lida (uma lacuna `limitação` com a lista).
- Tabela acima de 50 mil registros: lê uma amostra (`field_usage.max_records`, padrão **50 mil**, antes 500 mil) e
  confirma por coluna, com uma leitura de uma linha (`$filter=<coluna> ne null&$top=1`), se a coluna com zero na
  amostra tem dado em algum registro. Zero confirmado continua elegível a *candidato a investigação de remoção*;
  `field_usage.json` ganha `zero_confirmed` e `found_beyond_sample`.
- Agregação: coluna citada no erro vai direto para paginação; após 8 lotes com erro a tabela inteira pagina.
- Progresso durante a paginação (a cada 30 s) e aviso de início do render; o fim da extração lista até 40 lacunas
  por etapa (todas continuam no manifesto e no log) — milhares de linhas faziam o fim parecer travado.

Uso e resíduos (preparação de migração e limpeza)
- Etapa nova `table_activity` (núcleo, `deep.table_activity`): data do último registro criado e do último alterado
  em cada tabela do escopo — duas leituras de uma linha por tabela, só a coluna de data. Sem `$batch` (pacote de
  ordenações estourava o tempo de proxy/VPN corporativo): cada leitura com 30 s e nenhuma nova tentativa, 2
  conexões, etapa interrompida após 3 cortes de conexão seguidos (o resto da extração segue) e tabelas acima de
  `deep.table_activity_max_records` (5 milhões) não consultadas. Bloqueada no
  perfil `metadata_only`. A nota da tabela mostra a última atividade (`ultima_atividade` no frontmatter).
- `apps` passa a guardar, para **todos** os apps model-driven (inclusive gerenciados), as tabelas e os formulários
  que cada um oferece (`availability`); `forms` grava o código do tipo (`type_code`).
- Achados novos: TAB-01 (tabela custom com registros e sem atividade há mais de `deep.inactive_days`, padrão 365,
  contados da data da extração), TAB-02 (tabela custom vazia), FRM-01 (formulário ativo fora de qualquer app
  model-driven — sinal indireto; o uso real exige telemetria) e FRM-02 (formulário inativo). Snapshot antigo, sem
  as etapas novas, deixa esses achados como "não comparado" na nota de mudanças.
- Nota `11 Candidatos a Limpeza` e `Candidatos a limpeza.csv`: tabelas paradas ou vazias, colunas sem dados,
  formulários inativos ou fora de apps, JS/PCF/variáveis sem uso, steps e flows desligados, cada um com a **onda**
  de remoção (quem usa sai antes de quem é usado), a situação, os bloqueios registrados pela plataforma e as
  referências encontradas pelo kit, mais o que não foi verificado. Citada no `00 Índice` e no `AGENT-INDEX`.
- Matriz de uso dos campos: a nota de cada tabela ganha **Uso dos campos** (quem usa cada coluna, nativa ou custom:
  formulários e views em quantidade; eventos onChange, JS, plugins, business rules, workflows, BPFs, actions e
  flows pelo nome) e **Gatilhos** (o que roda quando o campo muda — steps de Update por filtering attributes,
  workflows por campo do gatilho, flows por coluna de filtro, onChange; business rules como provável — e o aviso do
  que roda em qualquer alteração da tabela). Panorama do ambiente na nota `12 Matriz de Uso dos Campos` (resumo por tabela, campos com mais lógica, o que
  roda em qualquer alteração, gatilhos por campo); tudo em `Uso dos campos.csv`. `processes` passa a gravar
  `trigger_table` e `trigger_fields` do gatilho Dataverse dos flows, e workflows/actions/BPFs passam a reconhecer
  também colunas nativas, pela referência estruturada do XAML (`Attribute=`, `DataFieldName=`).
- Inventário extraído com versão anterior: `extract --only apps,table_activity,processes --completar ultimo` e
  `render`.

Prompts e boas práticas
- `references/boas-praticas.md`: 54 práticas do Microsoft Learn com a evidência no vault, o achado que as cobre,
  as regras correspondentes do solution checker e 14 lacunas priorizadas.
- `references/padrao-prompts.md` e `prompts/`: padrão de prompt e de resposta e cinco prompts — `/impacto-evolutiva`,
  `/diagnostico-erro`, `/revisao-performance`, `/melhorias-arquitetura`, `/planejar-evolucao`.
- O render grava os prompts e o catálogo em `.github/prompts/` do vault (o Copilot oferece cada um como `/nome`) e
  cita os comandos no `AGENTS.md` e no README. Arquivos do time na mesma pasta não são tocados.
- 11 regras novas, vindas das lacunas do catálogo: PLG-05 (step duplicado), PLG-06 (RetrieveMultiple de annotation
  ou estágio do CRM 4.0), PLG-07 (assembly em várias soluções), JS-07 a JS-11 (`refreshRibbon`, `window.top`,
  `window.open`, depuração, jQuery de `/_static/`), FLW-02 (gatilho sem filtro), FLW-03 (conector Dataverse legado) e
  ALM-08 (patch). As de JS leem o código já baixado; FLW-02 precisa de nova extração e, até lá, aparece como não
  comparável na nota de mudanças.
- `dvinv prompts --vault <raiz>` grava ou atualiza os prompts sem render. O render, o `check` e esse comando mostram
  quantos prompts estão no vault e qual cópia da skill está em uso; skill sem a pasta `prompts/` gera aviso, e os
  prompts são gravados mesmo quando o vault não tem `AGENT-INDEX.md`.

Removido
- Cache SQLite (`--sqlite`, `output.sqlite`, `inventario.sqlite`) e a planilha `Matriz de Dependências.xlsx`
  (`output.xlsx`): as consultas (`buscar`, `onde-usa`, `impacto`, `depende`) usam só o vault (`Componentes.csv` +
  `Dependências.csv`), que abre também no Excel. `output.sqlite`/`output.xlsx` num yaml antigo geram um aviso e são
  ignorados; a planilha deixada por versão anterior some do vault no próximo render. Lista de componentes sem
  dependente que passa do limite da nota 08 vai para `Sem dependentes.csv`.

Catálogo de 100% (coletor `catalog`, ligado por padrão)
- Lê todas as linhas de `solutioncomponent` (todas as soluções, inclusive as gerenciadas da Microsoft). No
  ESAB-TEST: 225 mil linhas, 121 mil componentes, 299 tipos.
- Nome de cada tipo: opção global `componenttype` + `solutioncomponentdefinitions` (tipos novos, ex.
  10249 → connectionreference) + tabela fixa para 69/80/172/181/183. Nome de cada componente: uma leitura
  id + nome por tipo na tabela de origem (metadados via EntityDefinitions/RelationshipDefinitions).
- Vault: `09 Catálogo de Componentes.md` (por tipo) e `Componentes.csv` (um por linha). Fora do escopo,
  componente não vira nota — fica no CSV e no índice.

Dependências da plataforma em lote (`platform_dependencies`, agora no núcleo)
- Lê a tabela `dependency` inteira em vez de `RetrieveDependentComponents` por componente (ESAB-TEST:
  844 mil arestas em ~3 min, sem throttling). Se a leitura em lote for negada, volta ao método antigo e
  declara a lacuna. Snapshot em formato compacto (nós + arestas).
- A matriz do vault mantém a semântica anterior (quem depende de componentes do escopo); o conjunto
  completo vai para o índice. Revela PCF usado fora de formulário (controle padrão de coluna/view).
- `RetrieveMissingDependencies` em paralelo (`parallel`, padrão 4): eram ~780 chamadas sequenciais no
  ESAB-TEST (6,5 min num dia normal; mais de 40 min com o servidor lento).

O vault é o produto (consulta sem binário, em qualquer clone do repositório)
- `Dependências.csv` vira índice textual: chave, GUID, tipo, nome e nota das duas pontas, arestas que tocam o
  escopo nos dois sentidos (sem as internas de metadados), ordem estável e LF. `Componentes.csv` ganha `Chave`.
- Uso de campos no grafo para todas as tabelas do escopo: evento de formulário, controle PCF, filtering
  attribute e imagem de plugin, campos de workflow/flow e `getAttribute` em JS → `onde-usa tabela.coluna`.
- `buscar`/`onde-usa`/`impacto`/`depende` leem os CSVs do vault (`consulta.py`); `--vault <pasta>` dispensa
  `inventory.yaml` e credenciais.
- `chave` e `id` (GUID) no frontmatter de toda nota de componente; `AGENT-INDEX` e `AGENTS.md` com receitas de grep.
- Notas órfãs de extrações anteriores: removidas sem curadoria; com curadoria, listadas em
  `Notas fora do inventário atual.md`. Aviso de arquivo > 50 MB.

Vault como repositório de conhecimento (`output.repo: true`)
- Um repositório por unidade de negócio (ex. `<programa>-<unidade>-knowledge`), com os ambientes em
  `Dataverse/<AMB>/`. O render mantém blocos `dvinv` no `README.md`, `.gitignore` e `.gitattributes` (texto do
  time preservado), desliga a planilha `.xlsx` por padrão e mostra o resumo do `git status`. Não commita.
- Render determinístico: listas de dependências, canvas e planilha em ordem estável, LF em tudo (código JS do
  Dataverse vem com CRLF) e data fixa nas entradas do `.xlsx`. Validado no ESAB-TEST: render → commit → render =
  "nenhuma mudança"; teste com duas sementes de hash diferentes exige arquivos idênticos.

Índice SQLite (desde então opcional — ver acima)
- Componentes (kit + catálogo), soluções, dependências (plataforma + inferidas), achados.
- Novos comandos só-leitura: `buscar`, `onde-usa`, `impacto` (CTE recursiva, `--profundidade`),
  `depende`. Saída compacta com o caminho da nota. Arestas internas de metadados (coluna → tabela) só
  com `--internas`. Texto do banco passa pela varredura de segredos antes de publicar (fail-closed).
- `AGENT-INDEX.md` gerado no vault: roteiro de leitura econômica, mapa de pastas e lista de arquivos
  grandes que não devem ser lidos inteiros. `references/indice.md` documenta comandos e esquema.

Tabelas virtuais (coletor `virtual_tables`)
- Todas as tabelas virtuais da org com provedor de dados, fonte (só id e nome do registro), nome
  externo e as classes de plugin do provedor por operação; seção na nota da tabela e em `03 Integrações`;
  no grafo, tabela → provedor → assembly/classe. Tabelas elásticas entram na contagem.

Site maps e SLAs (coletores `sitemaps` e `slas`)
- Site maps: lidos com `isappaware eq true` e `eq false` — sem filtro a API só devolve o clássico (ESAB-TEST:
  1 × 29). Nota por site map com Área → Grupo → SubÁrea, destino (tabela, web resource, dashboard, URL
  externa) e privilégios; no grafo, app → site map → tabela/web resource/host.
- SLAs: itens com aviso/falha, KPI (`msdyn_slakpis`), horário comercial e as colunas citadas no FetchXML de
  aplicável quando / sucesso / pausa; no grafo, SLA → tabela, SLA → coluna (por condição/KPI) e SLA →
  workflow de ação. `dvinv onde-usa tabela.coluna` passa a mostrar os SLAs que dependem da coluna.
- Bases **Site Maps** e **SLAs**; números no `00 Índice`.
- Achados novos: **NAV-01** (subárea com URL absoluta de org Dynamics — médio se for de outro ambiente;
  no ESAB-TEST, 2 site maps do TEST apontam para `esab-dev`) e **SLA-01** (SLA sem item ou tabela com mais
  de um SLA ativo; no ESAB-TEST, 3 SLAs ativos em `incident`).

Vault enxuto
- Sem `extraido_em` por nota: re-extrair sem mudança no ambiente não altera os arquivos (diff do Git
  limpo). A data fica em `00 Índice`, `01 Ambiente` e `AGENT-INDEX`.
- `08 Matriz`: "sem dependentes" limitado a 300 linhas; dependências ausentes resumidas por solução, lista
  completa em `Dependências ausentes.csv` (com nomes do catálogo). No ESAB-TEST a nota tinha 10,8 MB.
- `04 Segurança` e notas de BU: até 300 equipes listadas, todas em `Equipes.csv`. Com mais de 1.000
  equipes estruturais, só as que têm papel ou grupo do Entra viram nota.
- Web resource de terceiros ou acima de 150 KB não tem o código na nota (fica no snapshot).

Correção (falso positivo desde a 0.5.0)
- A varredura final de segredos abortava a publicação de qualquer snapshot com assembly de plugin
  assinado: `"publickeytoken": "<16 hex>"` casava com a regra de nome terminado em `token`. Agora a
  varredura aplica a mesma exceção que a redação já tinha (`NOT_SENSITIVE_KEYS`), **só** para o nome exato e
  o formato fixo do .NET (16 hexadecimais); outro valor nesse campo ou outro `…token` continua barrando.
  Achado na validação real (ESAB-TEST, 6 assemblies); a org fictícia dos testes usava token de 3 caracteres.

Validação real (ESAB-TEST, 2026-10-14)
- Extração completa em 29 min de coleta + 8 min de render (sem 429); 120.942 componentes em 299 tipos (109 mil
  com nome), 844 mil dependências da plataforma, 72 mil equipes. Markdown do vault: 41 MB → 10,5 MB; maior
  nota 230 KB (antes 10,8 MB). Consultas ao índice: < 1 s e 170 a 5.600 tokens por resposta.
- Ajustes saídos da validação: equipes fora do corte de notas não entram no grafo nem na nota do papel (só
  no índice); arestas internas de metadados ("Solution Internal") fora da matriz; GUID não duplicado no
  índice + VACUUM; Complex Control (sem RetrieveMultiple) fora do catálogo de nomes.

Núcleo e extras (uso em dois passos: `escopo`, depois `all`)
- O **núcleo** sempre roda e traz tudo o que foi customizado e se está em uso: entram por padrão privilégios por
  papel, ribbons, definições de processos e uso de campos (antes opt-in em `deep.*`). Sem níveis nem fases.
- **Extras** de diagnóstico, opt-in por `extras:` no yaml ou `--extras`: `saude` (plugin trace), `armazenamento`,
  `historico` (histórico de soluções, antes sempre ligado), `camadas`, `binarios`, `usuarios` (dado pessoal).
  Acrescentar a um inventário pronto: `--extras <...> --completar ultimo` refaz só as etapas dos extras.
- Saem `--deep` e `nivel:`/`--nivel` (yaml antigo com `nivel:` gera aviso e é ignorado). `deep:` fica como ajuste
  fino; se desligar parte do núcleo (bloco `deep:` copiado do exemplo antigo), o `dvinv` avisa.
- Componentes da Microsoft fora do escopo por padrão (`scope.exclude_microsoft: true`): prefixos dos publishers
  da Microsoft (`msdyn_`, `mscrm_`, `adx_`… — `scope.MICROSOFT_PREFIXES`) não entram nem por solução do escopo;
  ribbons de tabelas da Microsoft não são lidos. Tabela da Microsoft com coluna do cliente continua pelas colunas.
  Plugins do produto: assembly assinado com chave da Microsoft (`publickeytoken` 31bf3856ad364e35 e as do .NET) ou
  nome `Microsoft.`/`Adxstudio.` sai com classes e steps, inclusive steps não gerenciados registrados pelos apps.
  No ESAB-TEST: 409 de 437 assemblies da org são da Microsoft (todos com o mesmo token, muitos sem "Microsoft" no
  nome); os de cliente e de terceiros (assinados com chave própria) continuam pelas regras de escopo.
  Colunas: coluna criada por app da Microsoft (`msdyn_…` na conta) ou com prefixo de `exclude_prefixes` deixa de
  contar como customizada — não põe tabela nativa no escopo e não entra no uso de campos (que já ignorava colunas
  de sistema e virtuais).
  `escopo` e `01 Ambiente` mostram quantos componentes o filtro descartou por prefixo.
- Notas de versão automáticas: cada render gera `Mudanças desde a extração anterior.md` e `Mudanças.csv`,
  comparando com o snapshot completo anterior do ambiente — componentes novos, removidos e alterados (com o que
  mudou) e achados novos, resolvidos, que melhoraram ou pioraram, com as ocorrências corrigidas; resumo no
  `00 Índice`. Etapa que falhou ou rodou com opções diferentes (inclusive nas etapas de que depende) vira "não
  comparado"; campos voláteis e campos novos de uma versão do kit não contam como mudança. Validado no ESAB-TEST:
  sem falso positivo entre extrações com opções e versões diferentes do kit.
- Varredura de segredos sem perder a extração: o JSON gravado junta strings vizinhas (`"Authorization",\n
  "Content-Type"`) e isso casava o padrão de header de autenticação — falso positivo que só existe no arquivo, e a
  varredura final descartava horas de coleta. Agora cada arquivo é conferido ao ser gravado: o que só casa na forma
  gravada é redigido ali (`redact_serialized`, o valor vizinho vira «REDACTED»; chaves não mudam); se ainda sobrar,
  perde-se só aquela etapa (status `falhou`, lacuna declarada) e a extração segue. A varredura final cobre só o que
  não passou por essa conferência (fontes decompiladas, manifesto) — sem varrer de novo os ~140 MB de catálogo e
  dependências (ESAB-TEST: ~2 min a menos na publicação).
- `$batch` (OData) nas etapas de uma leitura por item — ribbons, privilégios por papel (antes em sequência),
  colunas e chaves por tabela, fórmulas, dependências por solução/componente: 20 GETs por requisição
  (`deep.batch_size`; 0 desliga), pacotes em paralelo. Recusado pelo proxy/serviço → uma chamada por item.
  Validado no ESAB-TEST (respostas idênticas às chamadas avulsas). Uso de campos: tabelas medidas em paralelo.
- `dvinv escopo`: pré-visualização (tabelas no escopo por motivo e prefixo + CSV) sem extrair — 58 s no ESAB-TEST.

Extração por partes e novos componentes
- `--completar <snapshot>` (ou `completar:` no yaml): roda o `--only` — ou, sem ele, só o que falhou/faltou — e
  herda os demais coletores do snapshot base (só ok/parcial, sha256 conferido, mesmo escopo/perfil/ambiente; senão
  recusa). Origem por coletor no manifesto e no `01 Ambiente`. `collectors:` no yaml = `--only`. Comando
  `snapshots` lista os snapshots e quantas etapas cada um tem íntegras. ESAB-TEST: completar a extração de ontem
  com 3 etapas novas levou 226 s (completa: 37 min).
- Colunas calculadas, rollup e fórmula: definição lida por coluna (tipo derivado do metadado) e colunas usadas
  no grafo (`onde-usa` mostra quem calcula a partir do campo). ESAB-TEST: 212 em 16 s.
- Mapeamentos entre tabelas (`entitymaps`/`attributemaps`): campo de destino depende do de origem.
- Comandos modernos (`appactions`): nota por comando, botão → tabela/JS/app no grafo.
- Histórico de soluções (`msdyn_solutionhistories`): `10 Histórico de Soluções` + CSV; achado ALM-06 (falhas nos
  últimos 90 dias). Camadas de solução por tabela (`deep.solution_layers`, desligado): achado ALM-07 (camada
  `Active` por cima das gerenciadas).
- README da skill com o guia "Como usar".

Desempenho e acompanhamento em ambientes muito customizados
- Leituras em lote (`get_many`) agora em paralelo (`parallel`, padrão 4): conteúdo de web resources, formxml,
  views, definições de processos e manifestos PCF. Antes eram lotes em sequência — num cliente, só o conteúdo
  de web resources passou de 2 h.
- Web resources: conteúdo reaproveitado do snapshot anterior quando o `modifiedon` não mudou (com análise e
  achados de segredo); só HTML e JS baixados por padrão (`deep.webresource_content_types`); bibliotecas de
  terceiros reconhecidas pelo nome não são baixadas (`deep.webresource_skip_names`, `[]` desliga) — lacuna
  declarada. ESAB-TEST: 1ª rodada 133 baixados em 3 s; 2ª rodada 0 baixados, 133 reaproveitados.
- Progresso com tempo decorrido e estimativa do restante (a cada 10% ou 30 s) em toda etapa por lotes.
- Log de cada `extract`/`render`/`all` com hora por linha em `out/<ambiente>/logs/dvinv-<data>-<comando>.log`.
- O log registra **cada chamada à API** (caminho, status, tamanho, tempo); o console avisa tempo limite e nova
  tentativa (antes eram silenciosos e a etapa parecia travada); leituras paginadas longas mostram linhas/páginas
  lidas a cada 30 s.
- Web resources: a análise local do conteúdo (segredos, redação, funções, JS — ~2 s por MB) mostra progresso
  com MB processados e estimativa; sem achado na varredura, a redação não roda de novo (mesmo resultado, metade
  do tempo); acima de `deep.webresource_max_bytes` (1 MB) os segredos são verificados mas conteúdo e análise não
  são guardados (lacuna declarada). Num cliente com ~10 mil web resources a etapa ficou 20+ min sem mensagem
  depois do download em 100%.
- Metadados das tabelas em lotes de 40 (`EntityDefinitions` com `$filter` por MetadataId + `$expand`), em
  paralelo, com nova tentativa tabela a tabela: a API não pagina metadados, e a resposta única com todas as
  colunas da org caía no meio (`ConnectionAbortError`) num cliente grande — derrubando o coletor `tables`, que
  define o escopo dos demais. Vale para a fase 1 de `tables` e para o catálogo 3/4. ESAB-TEST: 63 lotes em 11 s.
- Catálogo: subetapas 1/4–4/4 com contagens e tempo; nomes por tipo lidos em paralelo (ESAB-TEST: 287 tipos,
  de ~15 min estimados em sequência para 48 s; coletor de 518 s para 147 s).
- Ao fim de cada coletor, uma linha "N na org · M no escopo · processado…"; no fim da extração, tabela-resumo
  (etapa, na org, no escopo, processado/detalhe, status, tempo) — a mesma tabela vai para `01 Ambiente`.

Navegação e grafo por tipo
- `Mapas/<Tipo>.md` (hub com todos os componentes do tipo e o que usam; filtros prontos para o Graph view; grafo
  local mostra o tipo inteiro) e `Mapas/<Tipo>.canvas` (mapa visual fixo). Campos agrupados por tabela.
- `.obsidian/graph.json` com cores por tipo, criado só se não existir. A Obsidian CLI não tem comandos de grafo
  (e exige o app aberto) — por isso a visualização vem em arquivos do vault.

Windows
- Arquivos do vault e da comparação gravados sempre com LF (no Windows o Python gravaria CRLF e o diff contra um
  vault gerado no Linux mostraria todos os arquivos).
- Troca da pasta do vault com novas tentativas quando o Windows a mantém em uso (antivírus, Explorer, editor);
  persistindo, mensagem clara e vault anterior intacto. `AGENTS.md`/`README.md` abertos num editor viram aviso.
- Aviso de caminho longo (limite de 260 caracteres) e `scripts/validar-windows.ps1` (testes offline, check, render
  duas vezes sem diff, CRLF, consultas `--vault`, `core.longpaths`). Testes P0 simulam os dois comportamentos.

Execução por mais de um agente
- `AGENTS.md` na raiz do vault com bloco gerado (`<!-- dvinv:inicio -->`…`<!-- dvinv:fim -->`): ambientes,
  `AGENT-INDEX.md`, config, comandos do índice e regras de execução; texto fora do bloco preservado.
  `CLAUDE.md` criado com `@AGENTS.md` só se não existir (senão, aviso). Mesma instrução para Claude e Copilot.
- Trava `out/<ambiente>/.dvinv.lock` em `extract`/`render`/`all` (Claude Code e Copilot no mesmo
  projeto não publicam snapshots concorrentes). `INSTALL.md` explica a instalação única da skill para os dois.

## 0.5.0 — não lançado

Correções de segurança e confiabilidade. **Muda a estrutura de `out/`** (ver README da skill, "Estrutura de saída").

Snapshots imutáveis (P0-01, P1-05)
- Cada `extract` grava numa área de staging e publica, por rename atômico, um snapshot
  `<raw_dir>/<run_id>/` (run_id em UTC, ex. `20261009T203200Z`). O `manifest.json` traz run_id, perfil,
  status de cada coletor (`ok`/`parcial`/`falhou`/`sem-dados`/`nao-executado`) e a lista de arquivos com sha256.
- Antes, coletor que falhava deixava o JSON da extração anterior no `_raw/` e o render o tratava como
  atual. Agora coletor que falha não tem arquivo (e seus dados parciais são descartados), vira lacuna,
  e o render lê só os arquivos listados no manifesto do snapshot escolhido, conferindo o sha256.
- `render` usa o último snapshot íntegro (ou `--snapshot <dir|run_id>`); `findings.json` e
  `dependencies.json` saem do snapshot e vão para `_derived/<run_id>/`. O `diff` recalcula as dependências
  a partir do snapshot e aceita diretório, raiz `_raw` (último íntegro) ou run_id.
- Vários snapshots no mesmo dia coexistem (antes a cópia `_raw-AAAA-MM-DD` era feita uma vez por dia).
  `--no-snapshot` virou opção obsoleta e ignorada. Pastas no formato antigo ainda são lidas por
  `render --snapshot`/`diff`, com aviso de que não há verificação de integridade.
- `01 Ambiente` ganhou a tabela "Status dos coletores", o run_id e o perfil de coleta.
- DLLs e fontes decompilados de plugin ficam dentro do snapshot (`bin/`, `decompiled/`); o decompilado é redigido.

Segredos (P0-02)
- Redação estruturada: parâmetros de query sensíveis (`api_key`, `access_token`, `client_secret`, `code`,
  `sig`, `token`, `pwd`, `subscription-key`…), headers (`Authorization`, `x-functions-key`,
  `Ocp-Apim-Subscription-Key`, `x-api-key`), credencial em URL (`https://user:senha@host`), atribuições
  JS/JSON/YAML/.env de nomes sensíveis com ou sem aspas, e valores de chaves sensíveis em estruturas JSON.
  Nomes que só contêm a palavra (`tokenize(`, `tokenizer`, `secret_hits`) não são afetados.
- Lacunas, mensagens de `DataverseError` e prints de falha são redigidos na origem; o manifesto inteiro
  passa por `redact_tree`. Hosts HTTP de flows/JS não carregam mais `user:senha@`.
- Varredura final fail-closed: snapshot (JSON, decompilados), vault (MD, Bases, Canvas, CSV, XLSX) e
  derivados são varridos antes da publicação; se algo casar, o comando falha com o tipo e a linha (sem o
  valor) e o vault/snapshot anterior fica intacto.

Uso de campos (P0-03)
- Novo bucket `inconclusivo`: zero preenchido numa amostra parcial, medição que falhou ou qualquer fonte
  da matriz (forms, views, processos/flows, plugins, web resources, repositórios) ausente, com falha,
  parcial ou desligada — os motivos ficam em `inconclusive_reasons`.
- `candidato-seguro` só com contagem completa e todas as fontes medidas, e o rótulo passou a ser
  "candidato a investigação de remoção — confirmar integrações externas" (nunca "seguro").
- Formulários inativos entram como uso fraco (`forms_inactive`, bucket `sem-dados-uso-fraco`, FLD-02).
- FLD-01/02/03 ajustados; novo FLD-04 (info) lista as colunas inconclusivas. Notas `05 Uso de Campos` e
  de tabela mostram a cobertura e as fontes que faltaram.

Rede e autenticação
- P1-02: o cliente só segue `@odata.nextLink` e só envia o Bearer para URLs `https` do mesmo host/porta
  de `environment.url`; o contrário vira erro (`UnsafeUrlError`) antes de pedir o token.
- P1-03: device code não usa mais cache de token em texto puro. Padrão: token só em memória; opt-in
  `auth.devicecode_cache: true` usa apenas o cofre criptografado do sistema.

Perfil `metadata_only`
- `profile: metadata_only` no YAML ou `--profile metadata_only` desliga e trava (mesmo com `--deep`)
  `webresource_content`, `flow_definitions`, `process_definitions`, `plugin_binaries`, `field_usage`,
  `storage`, `plugin_trace` e `team_members`. `record_counts` continua permitido (contagem agregada, não lê
  registros). O perfil vai para o manifesto e para `01 Ambiente`.

Inventário: PCF, business units, equipes e usuários
- Novo coletor `pcf`: `customcontrols` + manifesto (namespace, versão, tipo, propriedades, Web API, domínios
  externos) e vínculos coluna → controle lidos do formxml (`controlDescriptions`). Nota por controle em
  `Componentes PCF/`, seção nos formulários da tabela, Base própria, arestas formulário → PCF e PCF → host
  externo. Colunas passadas como parâmetro do PCF contam como uso na matriz de uso de campos.
- `security` passa a ler os papéis das equipes (`teamrolescollection`) e a contar usuários ativos por BU.
  Notas por business unit (`Business Units/`) e por equipe owner/Entra ID (`Equipes/`); papéis ganham a
  seção "Atribuído a"; `04 Segurança` com links, contagens e papéis; arestas BU → BU pai, equipe → BU e
  equipe → papel. Equipes de acesso (por registro) ficam só na contagem.
- Novo coletor opt-in `users` (`deep.users`, dado pessoal, bloqueado em `metadata_only`): nome, UPN, BU,
  status, modo de acesso, licença, papéis diretos e via equipe, equipes. Nota por usuário ativo em
  `Usuários/` e Base **Segurança**.
- Novos achados: SEG-03 (equipe proprietária sem papel), SEG-04 (usuário de aplicação com System
  Administrator), SEG-05 (papel do escopo sem atribuição), PCF-01 (domínios externos), PCF-02 (PCF sem uso).

Testes
- `tests/test_regressao_p0.py` (unittest, offline): falha de coletor entre dois runs, snapshot adulterado,
  colisão de run_id, interrupção no meio, vetores de segredo em todas as saídas e no console, varredura
  bloqueando render/snapshot, amostra parcial, forms com falha, sem repositório, formulário inativo,
  nextLink para outro host, cache de token e perfil `metadata_only`.

## 0.4.0 — 2026-10-07

Validado contra um ambiente real de TEST (159 tabelas, 4 mil colunas custom, 900 processos):
extração completa caiu de **mais de 2 h para 22 min**, e o ambiente revelou bugs que a fixture não tinha.

Desempenho
- Conexões HTTPS reaproveitadas (keep-alive) e respostas gzip: 2,5× por chamada (medido a ~200 ms do datacenter).
- Até `parallel` (padrão 4) chamadas simultâneas em colunas por tabela, ribbons e dependências da plataforma.
- Busca em lote (`$filter=id eq … or …`) para componentes de soluções, conteúdo de web resources, formxml,
  fetchxml de views e definições de processos/flows. Views: 28 min → 33 s.
- Progresso no log das etapas longas; aviso explícito e contagem (`throttled_429`) quando o serviço pede espera.

Robustez (bugs encontrados no ambiente real)
- `systemform` não tem `modifiedon` (usa `publishedon`) — o coletor de formulários falhava inteiro.
- Tabela virtual derrubava o lote de `RetrieveTotalRecordCount`: virtuais são puladas e lote com erro é
  dividido até isolar a tabela; as falhas viram uma lacuna consolidada.
- `countcolumn` falha em colunas Money: elas (e qualquer coluna que falhe) vão para paginação, o resto segue
  por agregação.
- Membros de equipe acima de 50 mil vínculos: plano B por paginação de `teammemberships`.
- `groupby` de notas na org inteira estoura o tempo de SQL: plano B por tabela do escopo.
- Step em assembly fora do escopo quebrava a matriz de dependências.
- Bibliotecas `$webresource:<nome>` no formxml geravam falso "web resource inexistente".
- Senha de connection string com `$` no meio não era detectada.
- `git` recusava clones de outro dono (safe.directory) — branch/commit saíam vazios.
- Mensagens de erro da API agora aparecem nas lacunas (antes ficavam truncadas atrás da URL).

Escopo e relatório
- `scope.exclude_prefixes` e tabela "De onde veio o escopo" (motivo × prefixo) em `01 Ambiente`.
- DEP-01 consolidado num único achado; DEP-02 lista as 15 tabelas de maior impacto.
- `diff` do mesmo ambiente rotula os lados com data e hora.

## 0.3.0 — 2026-10-07

- **Matriz de dependências entre componentes**: grafo "A depende de B" com relações inferidas (steps,
  processos, flows → conexões/variáveis/Custom APIs/child flows/hosts, formulários e botões → JS,
  JS → tabelas/Custom APIs, Custom APIs, apps → tabelas, papéis → tabelas, lookups entre tabelas).
  Nota `08 Matriz de Dependências` (impacto por tabela, tipo × tipo, mais dependidos, externos, órfãos),
  seção **Dependências** (depende de / usado por) em cada nota, properties `dependencias`/`dependentes`,
  visão "Alto impacto" na Base de tabelas.
- Exportação **`Matriz de Dependências.xlsx`** (sem dependência externa) e `Dependências.csv`.
- `deep.platform_dependencies`: dependências registradas pelo Dataverse (RetrieveDependentComponents) e
  dependências ausentes por solução (RetrieveMissingDependencies). Achados DEP-01..03.
- Apps model-driven passam a registrar seus componentes (`appmodulecomponents`).
- `diff` compara também as dependências entre snapshots/ambientes.

## 0.2.0 — 2026-10-06

- **Uso de campos** (`deep.field_usage`): preenchimento real por coluna (agregação nativa, com
  paginação quando passa de 50 mil registros), matriz de uso (formulários, eventos, views, processos,
  flows, plugins, JS, repositório) e classificação em candidato seguro a remoção / sem dados na UI /
  sem dados com lógica / dados sem uso conhecido / em uso. Achados FLD-01..03.
- **Análise estática de JS**: Xrm.Page obsoleto, eval, endpoints SOAP/OData 2011, XHR síncrono,
  XrmServiceToolkit, jQuery, chamadas Xrm.WebApi, hosts externos e colunas lidas. Achados JS-01..06.
- **Estrutura de cloud flows**: árvore de ações, tipos, condições, tratamento de erro (runAfter
  Failed/TimedOut), colunas citadas. Achado FLW-01.
- **Definições de processos** (`deep.process_definitions`): colunas citadas no XAML/clientdata de
  workflows, business rules, actions e BPFs; varredura de segredos.
- **Armazenamento e auditoria** (`deep.storage`): maiores tabelas, notas e anexos de e-mail (quantidade,
  bytes com partição contra estouro de int32, tipos de arquivo), auditoria por tabela/ação e registro
  mais antigo. Achados STO-01, AUD-01.
- **Repositórios Git** (`repos:`): web resources idênticos/divergentes/sem fonte (com funções só de um
  lado), classes de plugin com/sem fonte, diff de métodos DLL decompilada × repo (com `ilspycmd`),
  segredos versionados, referências a colunas no código. Achados REPO-01..04.
- Segredos: novos padrões para `appSettings` .NET (`key="…Password" value="…"`) e connection strings.
- `--only` inclui automaticamente os coletores de que o escolhido depende.
- Notas novas: `05 Uso de Campos`, `06 Armazenamento e Auditoria`, `07 Repositórios`.

## 0.1.0 — 2026-10-06 (primeira versão)

Primeira versão.

- 17 coletores read-only: ambiente, soluções, tabelas/colunas/chaves, relacionamentos, option sets, web resources (com código), formulários (bibliotecas e eventos), views, ribbons, apps (model-driven, canvas, Copilot Studio), plugins (assemblies, classes, steps, imagens, DLLs), Custom APIs, service endpoints, processos (workflows, business rules, actions, BPFs, cloud/desktop flows), ALM (variáveis de ambiente, referências de conexão, conectores), segurança (BUs, papéis, privilégios, equipes, usuários) e saúde (plugin trace).
- Autenticação: Service Principal, MCP (cache do Dataverse CLI), Azure CLI e device code (`auto`).
- Vault Obsidian: notas com properties, 6 Bases, Canvas do ambiente, 21 regras de achados, preservação das edições do analista entre extrações.
- `diff` entre snapshots e ambientes.
- Redação de segredos em todas as saídas.
- Teste offline ponta a ponta (`tests/test_pipeline.py`).
