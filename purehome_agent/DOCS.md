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
neste add-on. Ele controla a casa com as mesmas ferramentas do Assist, lembra do que o cliente conta (memória local) e
cuida da lista de compras.

### Ligar

1. Aba **Configuração** do add-on: ligue **Ligar o Walter**, escolha a **Persona** (walter ou luna), cole a
   **Chave da Anthropic** e salve. Reinicie o add-on.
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

Quando o Walter termina a frase com pergunta, o assistente continua ouvindo (o card `purehome-walter-card` e os
satélites de voz respeitam isso).

O uso do Claude (tokens) fica registrado em `/data/walter.db`, para o Portal cobrar depois.

### Problemas comuns do Walter

| Sintoma | O que fazer |
|---|---|
| Log: `sem a chave da Anthropic` | Preencha a Chave da Anthropic, salve e reinicie o add-on. |
| Walter responde "Minha chave de acesso ... foi recusada" | Chave inválida ou sem crédito na Anthropic. |
| Walter responde "Não consegui falar com o meu cérebro no add-on" | O add-on está parado ou com o Walter desligado. |
| Integração não aparece na busca | Reinicie o Home Assistant depois de iniciar o add-on com o Walter ligado. |

## Privacidade

O agente não envia senhas, nomes de usuários, câmeras nem histórico da casa para o portal. Com o Walter ligado, a frase
falada, a lista de entidades expostas ao Assist, a memória da casa e a de quem está falando, o nome do usuário do HA e
o nome e o cômodo do satélite vão para a Anthropic a cada conversa, para o Claude responder. A memória e os
consentimentos ficam só em `/data/walter.db`, no equipamento do cliente. A chave da Anthropic fica só nas opções do add-on. O token de acesso ao portal fica só em
`/data/agent.json` (dentro do add-on) e nunca aparece no log.
