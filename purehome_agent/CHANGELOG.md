# Changelog

## 1.1.3

- **Corrige o erro 400 de thinking no 2º turno** ("Invalid signature in thinking block... The system prompt differs").
  O prompt de sistema agora é fixo; a hora, a memória e as informações do HA vão num bloco de contexto dentro da
  mensagem de cada turno, e o histórico só cresce.
- Os blocos de thinking dos turnos anteriores saem do histórico enviado; os do ciclo de ferramentas em andamento voltam
  intactos. Se a API ainda assim recusar um bloco de thinking, o Walter tenta de novo sozinho, sem os blocos.
- Erros viram "Não peguei essa, pode repetir?" em vez de "Tive um problema para pensar na resposta".
- Frase que é só a palavra de ativação ("Ei, Jarvis") não vai para o Claude: o Walter responde "Pois não?" e volta a
  ouvir. "Ei, Jarvis, liga a luz" vira só "liga a luz".

## 1.1.2

- **Conexão com o Portal mais resistente.** O token do agente fica salvo em `/data/agent.json` e é usado em todo
  reinício; o código de ativação só é usado no primeiro registro. Antes, qualquer 401 do portal apagava o token e o
  agente passava a tentar o código já usado ("Este código já foi usado") para sempre.
- Um 401 não apaga mais o token: o agente continua tentando com espera crescente (5 s, 10 s... até 5 min). Se houver
  um código novo na Configuração, registra de novo com ele.
- Token recusado e código já usado: o log mostra "Conexão com o Portal perdida. No Portal, clique em Revogar agente,
  copie o novo código e cole em Configuração."
- Reconexão automática: um erro inesperado (métricas, rede) não para mais o heartbeat nem o processo.

## 1.1.1

- A persona feminina se chama **Luna** (antes aparecia como Aluna). Quem tinha escolhido `aluna` passa a ser `luna` sozinho.

## 1.1.0

- **Walter**, o agente de voz da PureHome (desligado por padrão): integração `walter` com a entidade
  `conversation.walter`, cérebro no Claude (Haiku 5.5 por padrão) rodando no add-on.
- Controla a casa pelas ferramentas do Assist (só entidades expostas).
- Memória local em SQLite (`/data/walter.db`): lembrar, buscar e esquecer.
- Lista de compras pela entidade `todo` nativa do HA.
- Personas Walter e Aluna; continua ouvindo quando a resposta termina em pergunta.
- Registro de uso do Claude (tokens) para cobrança futura pelo Portal.
- O add-on instala e atualiza sozinho a integração em `custom_components/walter` (acesso à pasta de configuração).

## 1.0.0

- Primeira versão: registro pelo código de ativação, heartbeat (CPU, memória, disco, versão, IP, último backup),
  tarefas do portal (backup, atualizar Core, buscar dispositivos). "Aplicar configuração PureHome" ainda não disponível.
- Imagem base Python 3.13 (Alpine 3.22) para amd64 e aarch64.
- Opção "Chave de teste do preview" (só para testes contra preview protegido da Vercel). Bloqueio da Vercel não é tratado como revogação.
