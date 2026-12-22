# PureHome Agent

Conecta este Home Assistant ao **Portal PureHome**. Com ele, a equipe PureHome (e a sua revenda) acompanha a saúde do
equipamento e faz backup, atualização e busca de dispositivos à distância.

Também traz o **Walter**, o agente de voz da PureHome (veja a seção Walter abaixo).

O agente **só faz conexões de saída** (HTTPS para `www.purehome.com.br` e, com o Walter ligado, `api.anthropic.com`).
O Walter escuta só na rede interna do Home Assistant (porta 8099, não exposta). Não é preciso abrir porta no roteador,
configurar túnel nem acesso externo.

## Instalação (5 minutos)

1. No **Portal PureHome**, abra a instalação do cliente e clique em **Copiar** ao lado do **código de ativação**
   (formato `PH-XXXX-XXXX`, vale 7 dias e uma vez só).
2. No Home Assistant do cliente: **Configurações → Add-ons → Loja de add-ons**.
3. Menu **⋮** (canto superior direito) → **Repositórios** → cole
   `https://github.com/brmilanib/purehome-addons` → **Adicionar** → **Fechar**.
4. Recarregue a página da loja, procure **PureHome Agent** e clique em **Instalar**.
5. Aba **Configuração**: cole o código em **Código de ativação** e clique em **Salvar**.
   Deixe o **Endereço do portal** como está.
6. Aba **Informações**: deixe **Iniciar na inicialização** ligado e clique em **Iniciar**.
7. Em até 1 minuto a instalação aparece como **Online** no portal. Na aba **Log** do add-on deve aparecer
   `Equipamento conectado ao portal (instalação #...)`.

Depois do primeiro contato o agente guarda o token em `/data` e usa o token em todo reinício; o código não é mais usado e pode ficar na configuração.

## O que o portal consegue fazer

| Botão no portal | O que acontece neste Home Assistant |
|---|---|
| Backup agora | Cria um backup completo nos destinos já configurados em Configurações → Sistema → Backups (ex.: Google Drive e local). |
| Atualizar sistema | Se houver versão nova do Home Assistant Core, faz um backup antes e atualiza. Não atualiza o sistema operacional nem o Supervisor. |
| Buscar dispositivos | Lista as integrações que o Home Assistant descobriu na rede e aguardam configuração. |
| Aplicar configuração PureHome | Ainda não disponível nesta versão (o portal mostra erro, é esperado). |

A cada 60 s o agente envia: uso de CPU, memória e disco, versão do Home Assistant, IP local, data do último backup e
há quanto tempo o equipamento está ligado.

## Problemas comuns

| Mensagem no Log | O que fazer |
|---|---|
| `Sem código de ativação` | Cole o código na aba Configuração, salve e reinicie o add-on. |
| `Código de ativação inválido` / `expirado` / `já foi usado` | No portal, clique em **Gerar novo código**, cole o novo, salve e reinicie. |
| `Conexão com o Portal perdida…` | O portal recusou o token e o código da Configuração já foi usado. No portal, clique em **Revogar agente**, copie o novo código, cole em **Configuração**, salve e reinicie. Até lá o agente segue tentando sozinho, com espera crescente. |
| `Reconectando ao portal em … s` | Queda momentânea (rede, portal ou erro inesperado). O agente reconecta sozinho, sem precisar reiniciar. |
| `Acesso bloqueado antes de chegar ao portal (proteção da Vercel?)` | Só em testes da PureHome contra um preview: confira o Endereço do portal e a Chave de teste do preview. |
| `Portal indisponível ... Nova tentativa em ...` | Sem internet ou portal fora do ar. O agente tenta de novo sozinho (até a cada 5 min). |

Para trocar o equipamento de instalação: no portal, **Revogar agente**, e repita a partir do passo 5 com o novo código.

## Walter (agente de voz)

O Walter é um agente de conversa para o assistente de voz do Home Assistant. O cérebro é o Claude (Anthropic) e roda
neste add-on. Ele controla a casa com as mesmas ferramentas do Assist, lembra do que o cliente conta (memória local),
cuida da lista de compras, fala a previsão do tempo, pesquisa na internet e conhece os painéis da casa (mapa da casa).

### Ligar

1. Aba **Configuração** do add-on: ligue **Ligar o Walter**, escolha a **Persona** (walter ou luna), cole a
   **Chave da Anthropic** e salve. Reinicie o add-on.
   Opcional: cole a **Chave da OpenAI (reserva)**. Se o Claude recusar ou cair (crédito acabou, fora do ar), o
   pedido segue pela OpenAI e o Walter continua funcionando. Sem a chave, ele avisa que não conseguiu.
2. No Log deve aparecer `Walter ouvindo em http://...:8099` e `Integração Walter nova`.
   O add-on copia a integração para `custom_components/walter` e deixa um aviso no Home Assistant.
3. Reinicie o Home Assistant (**Configurações → Sistema → Reiniciar**).
4. **Configurações → Dispositivos e serviços → Adicionar integração → Walter PureHome**. Endereço e token já vêm
   preenchidos: só clique em **Enviar**.
5. **Configurações → Assistentes de voz**: abra o assistente (ex.: "Walter") e, em **Agente de conversa**, escolha
   **Walter**. Para o Walter controlar algo, a entidade precisa estar exposta ao Assist (aba **Expor**).

### O que ele faz nesta versão

| Pedido | O que acontece |
|---|---|
| "Liga o escritório", "fecha o portão" | Usa as ferramentas do Assist (só entidades expostas). |
| Primeira conversa depois de instalar | Se ainda não conhece ninguém, se apresenta e faz algumas perguntas, uma por vez (nome, quem mora ali, rotina, preferências). No fim pergunta se pode guardar; sem o sim, não grava nada. |
| "Vamos nos conhecer de novo", "cadastra uma pessoa nova" | Refaz o primeiro contato de quem está falando, ou faz o de outra pessoa. |
| "Sou o Bruno" | Passa a saber quem está falando até o fim da conversa. Pelo app ou painel do HA, usa o usuário logado. |
| "Lembra que eu gosto do escritório a 23 graus" | Guarda na memória local (`/data/walter.db`), como da pessoa ou da casa. A memória da casa entra em toda conversa; a de cada pessoa, só na conversa com ela. |
| "O que você sabe de mim?", "esquece isso" | Conta ou apaga o que guardou de quem está falando. |
| "Põe leite e pão na lista", "o que tem na lista?" | Usa a lista de compras nativa do HA (entidade `todo`). |
| "Vai chover amanhã?", "como está o tempo?" | Usa a entidade de clima do HA (`weather`). Sem nenhuma, adicione a integração **Met.no** (grátis) em Dispositivos e serviços. |
| "Quais as notícias de hoje?", "quanto foi o jogo?" | Pesquisa na web (no máximo 2 buscas por pergunta) e responde citando a fonte. Precisa da opção **Pesquisa na internet** ligada. |
| "Abre o YouTube na TV do escritório", "liga a tomada do painel" | Procura no **mapa da casa** e usa o mesmo comando do botão do painel, a cena, o script ou o serviço do aparelho. |
| "Abre o portão" (pelo mapa) | Antes de agir, pergunta "Posso abrir o portão?". Só age com o sim. |
| "Liga o painel, põe o show no YouTube em volume médio e deixa só os LEDs" | Executa os passos em ordem. Se a TV estiver desligada na tomada, liga, espera ela voltar (até uns 2 minutos) e segue sozinho. Não oferece gravar como cena. |
| "Cria a cena Show" (com todas as letras) | Cria o script "Walter · Show", com rótulo Walter e exposto ao Assist. Só administradores do HA (veja abaixo). |
| "O lustre faz parte das luzes do administrativo" | Grava o cômodo do aparelho no Home Assistant e, se for interruptor, passa a mostrá-lo como luz. Só administradores. Portão, porta, fechadura, alarme e tomada nunca viram luz. |

Quando o Walter termina a frase com pergunta, o assistente continua ouvindo (o card `purehome-walter-card` e os
satélites de voz respeitam isso).

O uso do Claude (tokens) e as buscas na web ficam registrados em `/data/walter.db`, para o Portal cobrar depois.

### Pesquisa na internet: custo e limite

- Cada busca custa **US$ 0,01** (preço da Anthropic), mais alguns tokens com o resultado. Uma pergunta costuma usar
  uma ou duas buscas.
- **Limite de buscas por dia** (padrão 50, ou seja, no máximo uns US$ 15 por mês por casa). Ao chegar no limite, as
  conversas novas seguem sem busca até a meia-noite, e o Walter avisa que a pesquisa acabou por hoje. O limite é
  conferido no começo de cada conversa: uma conversa já em andamento pode passar um pouco.
- Para desligar, desmarque **Pesquisa na internet** e reinicie o add-on.
- A busca precisa estar liberada na conta da Anthropic (Console, configurações de privacidade). Se não estiver, o
  Walter segue sem ela e o log mostra `A Anthropic recusou a busca na web`.

### Mapa da casa

Com a opção **Mapa da casa** ligada (padrão), o Walter lê pelo Home Assistant, a cada 10 minutos:

- os painéis (todos os dashboards) e o que cada botão faz ao tocar, segurar ou tocar duas vezes;
- os cômodos, os aparelhos e as entidades, inclusive as não expostas ao Assist (ficam de fora as desativadas, as
  ocultas e as de configuração/diagnóstico);
- as cenas e os scripts, com os apelidos dados no HA.

Um resumo por cômodo entra na conversa; o resto ele procura quando precisa. Regras de segurança:

| O quê | Regra |
|---|---|
| Portão, porta, fechadura, alarme (domínios `lock`, `alarm_control_panel`, classe garagem/portão/porta ou nome parecido) | Sempre pede confirmação antes. |
| Serviços de sistema (`hassio`, `shell_command`, `python_script`, reiniciar o HA, gravação, logs) | Nunca. |
| Serviço livre (sem botão no painel) | Só domínios de controle comum, e só para entidades que existem. |
| `androidtv.adb_command` | Só comandos que já estão num botão do painel, teclas (`HOME`, `BACK`, volume...), abrir um app instalado ou abrir um link do YouTube, Netflix ou Spotify. |

Aparelho atrás de tomada: com a tomada desligada, integrações como a Android TV / Fire TV ficam indisponíveis e não
reconectam sozinhas. Antes de mandar um comando para um aparelho indisponível, o Walter espera até 25 s e depois
recarrega a integração dele até 6 vezes (a cada 15 s). As cenas gravadas fazem o mesmo.

Cenas gravadas pelo Walter:

- ficam em **Configurações → Automações e cenas → Scripts**, com o nome "Walter · <nome>" e o rótulo **Walter**;
- são expostas ao Assist; dá para editar ou apagar como qualquer script;
- pelo app ou painel, só usuários **administradores** do HA gravam;
- pelos satélites de voz o Walter não sabe quem fala, então gravar fica desligado, a não ser que a opção **Gravar
  cenas pelos satélites de voz** esteja ligada.

Cópia local: a cada leitura o mapa é salvo em `/data/mapa_da_casa.json`, dentro do add-on. O arquivo e as cenas
gravadas (scripts do HA) ficam só no equipamento do cliente e entram no backup do Home Assistant (inclua o add-on
PureHome Agent no backup).

Para desligar, desmarque **Mapa da casa** e reinicie o add-on. O Walter volta a usar só as ferramentas do Assist.

### Problemas comuns do Walter

| Sintoma | O que fazer |
|---|---|
| Log: `sem a chave da Anthropic` | Preencha a Chave da Anthropic, salve e reinicie o add-on. |
| Walter responde "Minha chave de acesso ... foi recusada" | Chave inválida ou sem crédito na Anthropic. |
| Log: `Claude indisponível; respondido pela reserva` | O Claude recusou (muitas vezes, crédito acabou) e a OpenAI respondeu. Recarregue a Anthropic. |
| Walter responde "Não consegui falar com o meu cérebro no add-on" | O add-on está parado ou com o Walter desligado. |
| Integração não aparece na busca | Reinicie o Home Assistant depois de iniciar o add-on com o Walter ligado. |
| Walter diz que a casa não tem previsão do tempo | Adicione a integração **Met.no** em Dispositivos e serviços (usa a localização da casa) ou preencha **Entidade de clima**. |
| Walter diz que a pesquisa está desligada ou acabou por hoje | Ligue **Pesquisa na internet** ou aumente o **Limite de buscas por dia**. |
| Walter diz que só administradores gravam cenas | Peça pelo app ou painel com um usuário administrador, ou ligue **Gravar cenas pelos satélites de voz**. |
| A TV não liga depois da tomada | O Walter tenta por uns 2 minutos e registra no log `não ligou`. Confira se a integração Android TV conecta com a tomada ligada. |
| Walter não acha um botão que está no painel | O mapa é refeito a cada 10 minutos. Botões com modelo (`{{ }}`) no comando ficam de fora. |

### Reconhecer quem fala pela voz

1. Ligue **Reconhecer quem fala pela voz** (`voz_reconhecer`) nas opções do add-on e reinicie.
2. Em Configurações → Dispositivos e serviços → Walter PureHome → **Configurar**, escolha o reconhecimento de fala
   (STT) que a casa já usa.
3. Em Configurações → Assistentes de voz, troque o **Reconhecimento de fala** do assistente por **Walter Voz**.
4. Cada pessoa diz "Walter, aprende minha voz" pelo satélite e responde às perguntas.

**Como a voz é tratada (LGPD).** A voz é um dado biométrico, e por isso é um dado pessoal sensível.
- O Walter só cadastra depois de perguntar e ouvir um sim claro. A pergunta, a resposta e a hora ficam registradas no
  equipamento.
- O áudio não é guardado: cada frase vira na hora uma assinatura de voz (uma lista de 256 números) e o áudio é
  descartado. O Walter guarda só a média das assinaturas de cada pessoa.
- A finalidade é uma só: reconhecer a pessoa nesta casa.
- Tudo fica no equipamento do cliente (`/data/walter.db`). Nada vai para a PureHome, para a Anthropic nem para a
  internet.
- "Walter, esquece minha voz" apaga na hora, e a retirada do consentimento fica registrada. Desligar a opção para o
  reconhecimento sem apagar nada.

**Portão, porta, fechadura e alarme.** A voz serve para personalizar: sozinha, ela não abre nada. A opção
**Portão, porta, fechadura e alarme** (`acoes_sensiveis`) tem três valores:
- `app` (padrão): abrir, destrancar ou desarmar só acontece pelo app ou painel do Home Assistant, com o usuário logado.
- `voz`: aceita também uma voz reconhecida. Se a voz só parecer a de alguém, o Walter pergunta "É você, Bruno?", e o
  sim libera por 2 minutos.
- `livre`: qualquer satélite pode pedir, como antes da 1.8.0.

## Privacidade

O agente não envia senhas, nomes de usuários, câmeras nem histórico da casa para o portal. Com o Walter ligado, a frase
falada, a lista de entidades expostas ao Assist, a memória da casa e a de quem está falando, o nome do usuário do HA e
o nome e o cômodo do satélite vão para a Anthropic a cada conversa, para o Claude responder. Com o **Mapa da casa**
ligado, também vão um resumo dos cômodos, aparelhos, cenas, scripts e botões dos painéis, e os itens do mapa que ele
procurar na conversa; senhas, câmeras e histórico continuam de fora. Com a pesquisa na
internet ligada, o Claude transforma a pergunta em termos de busca, que vão para o serviço de busca da Anthropic; a
memória e os dados da casa não entram na busca, a não ser que façam parte da pergunta. A memória, os
consentimentos, as assinaturas de voz e a cópia do mapa da casa ficam só em `/data`, no equipamento do cliente. A chave da Anthropic fica só nas opções do add-on. O token de acesso ao portal fica só em
`/data/agent.json` (dentro do add-on) e nunca aparece no log.
