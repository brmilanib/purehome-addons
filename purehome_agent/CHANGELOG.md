# Changelog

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
