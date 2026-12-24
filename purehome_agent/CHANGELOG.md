# Changelog

## 1.16.32

- **"Liga" nunca abre porta nem portão.** Pedir "liga o portão" (ou o portãozinho, ou a porta de rolo) agora faz o Walter
  perguntar antes; o "sim" abre. Só "abre", "abrir" ou "abra" abrem direto. Motivo: "liga o telão" foi transcrito como
  "liga o portãozinho" e o portão abriu. O alarme continua ligando com "liga o alarme". Ninguém é bloqueado: quem está na
  casa segue podendo abrir.

## 1.16.31

- **Busca do YouTube no cartão do telão.** A integração Walter ganhou a ação `walter.buscar_youtube`: devolve a lista
  de vídeos (título, canal, duração e foto) lendo a página de resultados do YouTube pela rede da casa, sem chave de API
  e sem custo. O cartão do telão mostra a lista e toca o vídeo escolhido naquele aparelho. Precisa reiniciar o Home
  Assistant uma vez para a integração nova entrar.

## 1.16.30

- **Portas, portões e a loja inteira: as mesmas conferências em todos os caminhos.** Antes, dependendo do caminho, uma
  frase mal ouvida ou um "não" podia abrir ou fechar. Agora toda rota (Home Assistant, ferramentas do Walter, caminho
  rápido, cenas e scripts) confere a frase no mesmo lugar. Frase clara funciona de primeira; na dúvida, pergunta uma vez.
  Quem está na casa continua podendo abrir: nenhuma trava é por pessoa.
  - "Não é para abrir o portão", "abriu o portão." e "ele ficou fora da cena fechar loja" não abrem nem fecham nada.
  - "Pode fechar, só as cortinas", "menos a porta" ou "hoje às seis" não fecham a loja inteira: ele pergunta.
  - "Sim" só vale para a porta que foi perguntada. "Pode fechar" logo depois de abrir fecha a mesma porta.
  - Combinado que abre, fecha, liga ou desliga a loja, ou "tudo", não dispara mais por uma frase curta ("tchau").
  - "Abre a porta do banheiro" não abre outra porta. Interruptor de luz com "porta" no nome não é porta.
- **O atalho do volume só age quando a frase é só sobre volume.** "Fecha o portão, volume 30%" mudava o som e esquecia o
  portão; "corta o volume em 10%" punha em 10%; "volume 30% às oito" mudava na hora. Agora essas frases vão para o
  modelo. "Volume 50%", "abaixa o som pra 20%" e "som baixinho" continuam diretos, e a fala diz o volume que ficou.
- **"Para" cancela o que estava marcado** naquele aparelho e diz o que cancelou. "Silêncio" e "cala a boca" só calam o
  Walter. O que já tinha começado não para, e ele avisa.
- **Calibragens de 15/12 a 21/12** que esperavam publicação (PRs 68, 71, 73, 74, 75 e 76).

## 1.16.29

- **"Volume 50%" sem passar pelo modelo.** Volume com número ou nível ("volume 50%", "som baixinho", "volume médio")
  vai direto ao Home Assistant: o código já escolhia a barra e o valor, mas mandava o pedido ao Claude (cerca de 77 mil
  tokens) só para ele repetir a escolha. Volume relativo ("aumenta um pouco", "tá alto"), dois pedidos na mesma frase
  ou volume junto de YouTube continuam com o Claude.
- **A lista da casa fica no cache por 1 hora.** As regras do Walter e a lista de aparelhos do Home Assistant agora são a
  parte fixa do pedido, guardada no cache da Anthropic por 1 hora. Antes a lista ia na mensagem, depois do horário, e
  era gravada de novo a cada conversa: a revisão de 22/12 estimou que cerca de 73% do custo era essa regravação.
- **No Portal, pedido resolvido no código aparece como "Frase decorada"** (antes aparecia como Claude), sem custo.
- O custo de cada pedido passa a contar a gravação de 1 hora pelo preço certo (o dobro da entrada).

## 1.16.28

- **Custo de cada pedido no Portal.** Cada pedido que passa pelo modelo (Claude ou a reserva da OpenAI) agora vai ao
  Portal com quanto custou, em dólar, somando todas as chamadas daquele pedido. A página **Pedidos ao Walter** mostra
  uma coluna **Custo** e, no topo, o total e a média dos pedidos listados. Pedido pelo caminho rápido ou por frase
  decorada fica sem custo (não usa o modelo pago). O valor é calculado pela tabela de preços de cada modelo; a conta
  oficial continua sendo a do painel da Anthropic.
- **Loja passa do Opus para o Sonnet 5.5.** Em 22/12 um pedido pelo Claude custava em média US$ 0,16 (uns 90
  centavos), quase tudo de entrada: cerca de 77 mil tokens por pedido (instruções, aparelhos da casa, mapa e memória)
  no Opus. O Sonnet custa metade por token. A troca é na opção **Modelo do Claude** da Configuração do add-on
  (`claude-sonnet-5-5`); para voltar, `claude-opus-5-5`. A coluna de custo mostra se ficou mais barato.

## 1.16.27

- **Reserva pela OpenAI.** Quando o Claude recusa ou cai (o crédito da Anthropic acabou em 22/12 e o Walter parou de
  entender tudo que não era frase curta), o mesmo pedido vai para um modelo da OpenAI, com as mesmas ferramentas da
  casa, e o Walter segue funcionando. Opções novas: **Chave da OpenAI (reserva)** e **Modelo da reserva** (padrão
  `gpt-6.1-terra`). Sem a chave, nada muda. O log avisa cada vez que a reserva respondeu.

## 1.16.26

- **Telão ligando não para mais na tela da conta do YouTube.** Logo depois de ligar o telão, o Fire TV ainda está
  acordando e não tem nenhuma tela em foco. O Walter entendia isso como "outra tela na frente do YouTube", tentava
  duas vezes e desistia antes de passar da tela "Quem está assistindo?". Agora ele acorda o Fire TV, espera 10
  segundos, abre o vídeo de novo e segue até o perfil e o vídeo tocando.
- **Confere antes de abrir.** Em qualquer casa com Fire TV ou Android TV, antes de abrir o vídeo o Walter pergunta à
  TV se ela já acordou. Dormindo, ele manda acordar e espera ela responder (até 30 segundos); só então abre o vídeo.
  A recuperação acima fica como segunda proteção.

## 1.16.25

- **A casa é uma só.** O que o Walter fez há pouco (últimos 30 minutos) por um aparelho entra na conversa de qualquer
  outro: quem pediu, de onde, o que pediu e o que ele respondeu. "Por que tá tocando Queen?" no Mac agora sabe que foi
  pedido no tablet e por que ele escolheu. Entram só os pedidos que mudaram algo na casa; combinado pessoal ("quando eu
  disser...") não aparece para os outros. Fica só na memória do add-on e some quando ele reinicia.
- **Duas telas no mesmo cômodo.** "Coloca um show aí no YouTube" na Diretoria ia sempre para a TV LG, mesmo desligada,
  porque o script do telão não tem cômodo. Quando a TV do cômodo e o telão servem e a pessoa não disse qual, o Walter
  usa a que está ligada e, com as duas desligadas, pergunta em qual.
- **TV desligada liga antes de abrir o YouTube.** A TV LG desligada recusava a troca para o YouTube (erro 500) e o show
  não abria. Agora o add-on liga a TV, espera ela responder e só então abre o app.

## 1.16.24

- **"O som tá alto" não aumenta mais o som.** A frase "acha o som um pouquinho alto" (era "abaixa o som", mal ouvida)
  fez o volume ir para o nível "alto". Agora "tá alto", "muito alto", "mais alto", "um pouco baixo" e parecidas não
  viram um nível fixo: reclamação de som alto baixa, de som baixo aumenta, e sem dar para saber o Walter pergunta.
- **Um volume só por cômodo.** Onde o cartão do painel tem um receiver, "aumenta" e "abaixa" mexem nele, 10 pontos por
  vez (5 em "um pouquinho"), e o Walter fala o mesmo número que aparece na barra do cartão, de 0 a 100%. Antes, pedidos
  sem número iam para a barra antiga do Fire TV, que tem outro número.

## 1.16.23

- **Memória fixa (passo 1 da memória da casa).** O que mandaram mudar na casa fica numa categoria própria (`mudanca`):
  incluir um aparelho numa cena, gravar uma cena e marcar uma luz de cômodo. Esses itens vão sempre no contexto, com a
  data, fora do limite das 40 lembranças recentes, e nunca são resumidos nem apagados sozinhos (só com "esquece").
  As inclusões em cena feitas antes passam para a memória fixa na primeira vez que o add-on abre.
- **Combinado da cena não é mais pulado.** "Desliga a diretoria e fecha a loja" rodou a cena e esqueceu o backlight,
  mesmo com o combinado "ao fechar a loja, desligar também o backlight" na memória da casa. Agora, quando uma cena
  roda, o combinado que fala dela volta junto com o resultado, e o Walter cumpre na mesma hora.

## 1.16.22

- **Volume pelo som de verdade.** Quando um cartão do painel tem `receiver` (o cartão do telão), "volume 50%" vai para
  o receiver com `media_player.volume_set`, respeitando o teto do cartão (`volume_max`, padrão 60%). Antes ia para a
  barra antiga do Fire TV: ela já estava em 50, nada mudou e o Denon ficou em 14%.
- **Conta do YouTube mais rápida.** No YouTube e sem vídeo tocando, o Walter aperta OK na hora (é a tela "Quem está
  assistindo?"), mesmo quando a Fire TV não acabou de ligar. Antes ele apertava play às cegas primeiro e perdia uns
  20 segundos.

## 1.16.21

- **Telão e TV sempre pelo Claude.** "Ligar telão no Vintage Culture" foi pelo caminho rápido e ligou só a tomada do
  painel; o telão liga por script (telas e Fire TV juntos). Pedido que cita telão, tela, TV ou televisão não usa mais o
  caminho rápido nem frase decorada.

## 1.16.20

- **Resposta veloz.** Opção nova `resposta_veloz` (desligada por padrão): o Claude responde no modo rápido da
  Anthropic, até 2,5 vezes mais rápido, com o mesmo modelo e o mesmo esforço, pelo dobro do preço (só Claude Opus 5.5).
  Se a Anthropic recusar por limite de uso, aquele pedido sai na velocidade normal; se o modelo não tiver o modo, ele é
  desligado até reiniciar. O uso registrado marca "veloz" no modelo, para separar o custo.

## 1.16.19

- **O Walter muda a cena quando a pessoa pede.** "Quando eu fechar a loja, desliga o backlight junto" só virava uma
  anotação na memória; o script "Fechar loja" (e o botão do painel) continuava sem o backlight. A ferramenta nova
  `cena_incluir` põe o aparelho dentro da cena ou rotina que já existe (ligar ou desligar), guarda a versão anterior
  em `/data/cenas_antes/` e anota na memória. Só administrador (ou satélite com "Gravar cenas pelos satélites");
  nunca portão, porta, fechadura nem alarme; aparelho que já está na cena não é repetido.

## 1.16.18

- **Pedido de vídeo sempre executa.** "Liga o Vintage Culture no YouTube" respondeu "já está tocando" sem fazer nada:
  o telão tinha sido desligado um minuto antes por outro aparelho, e a conversa do pedido não sabia. Agora, quando a
  pessoa pede para tocar um vídeo e nada foi executado, o Walter é cobrado e faz o pedido de novo, do zero (ligar o
  aparelho, abrir o vídeo, volume). Perguntas ("quer o show ou o clipe?") continuam valendo.

## 1.16.17

- **A luz ensinada por voz nasce no cômodo certo.** Ao ensinar "o backlight faz parte das luzes da loja", o cômodo ia
  só para o interruptor; a luz criada por cima dele ficava sem cômodo e "as luzes da loja" não a pegavam. Agora o
  cômodo é gravado também na luz nova.

## 1.16.16

- **Não diz mais "não posso ajudar" depois de ter feito.** Às vezes o modelo recusa a resposta sem motivo depois de a
  ação dar certo ("acender backlight" ligou a luz e o Walter disse que não podia). Agora, se a ação foi feita, ele
  responde "Feito." e a recusa fica registrada no log.
- **Tomada que é luz pode ser ensinada como luz do cômodo** quando o nome diz que é luz ("Backlight Tomada", "Tomada
  do abajur"). Tomada de aparelho continua barrada.

## 1.16.15

- **Conserto urgente da 1.16.14.** A ferramenta nova entrou em modo estrito e passou do limite da Anthropic: todo
  pedido que ia para o Claude voltava com erro e o Walter respondia "não peguei essa". A ferramenta deixou de ser
  estrita, e um teste trava o número de ferramentas estritas.
- "Para, para", "não, para" e "chega, chega" agora calam na hora, como o "para" sozinho (antes iam para o modelo).

## 1.16.14

- **Aprende por voz o que é luz de cada cômodo.** "Walter, o lustre faz parte das luzes do administrativo": ele grava
  o cômodo do aparelho no Home Assistant e, se for interruptor, passa a mostrá-lo como luz. A partir daí "acende as
  luzes do administrativo" pega o lustre por qualquer caminho. Só administrador (mesma permissão das cenas). Portão,
  porta, fechadura, alarme e tomada nunca viram luz.

## 1.16.13

- **Não oferece mais gravar cena.** No fim de um pedido composto o Walter perguntava "quer que eu grave isso como uma
  cena?". A pergunta saiu do código: cena só com comando claro ("cria a cena show").
- Testes: dois deles dependiam da data do dia (previsão do tempo com datas fixas; hábito que em sexta e sábado virava
  "nos dias de semana") e passaram a falhar desde 11/12. Agora não dependem mais do calendário.

## 1.16.12

- **Fala primeiro, faz em seguida.** Em comando ("liga", "apaga", "põe", "aumenta"...) o Walter responde logo
  ("Beleza, deixa comigo.", "Opa, pode deixar."...) e executa em seguida; o resultado entra na mesma fala. Antes ele
  só falava alguma coisa depois de 2 s. Frase repetida, que responde em menos de meio segundo, segue saindo sozinha.
  Portão, porta, fechadura e alarme ficam de fora, porque podem voltar com pergunta de confirmação.
- **Primeiro contato em duas perguntas.** Só o nome e se a pessoa mora ou trabalha aqui, e o "posso guardar?". Rotina e
  preferências ele aprende aos poucos: de vez em quando (uma em cada cinco conversas, com quem ele já conhece), depois
  de atender o pedido, faz uma pergunta leve e guarda a resposta.

## 1.16.11

- "Desliga as luzes do administrativo" apagou a diretoria: a conferência "a pessoa disse o que o script mexe?" lia
  as regras da casa como uma linha só, e uma palavrinha em comum ("as") bastava para ligar qualquer cômodo à
  diretoria. Agora ela lê frase a frase e ignora palavras de até duas letras.

## 1.16.10

- Cenas só com comando claro: o Walter não oferece mais "quer que eu grave isso como uma cena?". Ele grava quando
  a pessoa manda ("cria a cena show") e, se faltar, pergunta só o nome.
- Cena com vídeo na TV sai sempre com a espera do aparelho e o OK na tela da conta do YouTube, mesmo quando foi
  gravada com a TV já ligada. Antes, essa cena falhava ao rodar com o telão desligado.

## 1.16.9

- Atalho rápido recusado pelo Home Assistant: o modelo rápido às vezes mandava o tipo do aparelho como classe
  ("climate"), o Home Assistant recusava o pedido e ele caía no Claude, uns 3 segundos mais lento. A classe que o
  Home Assistant não aceita agora sai antes do envio.
- Histórico: pedido que o Home Assistant recusou no atalho aparece como do Claude, sem a ação que não rodou.
- Calibragem de 09/12: "apaga as luzes da loja" não desliga as tomadas do cômodo; "que horas são" sem modelo;
  "esse fica aceso" vira preferência guardada.

## 1.16.8

- Respostas menos repetidas: no caminho rápido, a confirmação é sorteada entre as do pedido e um conjunto geral
  ("Tá na mão.", "Missão cumprida.", "Resolvido."...), sem repetir nenhuma das cinco últimas. Antes, uma frase já
  decorada voltava sempre com as mesmas duas ou três respostas.
- Mais humor: o Walter varia as palavras da confirmação e solta de vez em quando um comentário leve ligado ao
  momento. Sem graça quando algo falha, com portão, porta, fechadura ou alarme, ou com a pessoa irritada.
- Palavra mal ouvida ("horloja" para "ar loja", "armidéia" para "ar Midea"): antes de pedir para repetir, o Walter
  vê se ela soa como um aparelho da casa. Se só um combina e é coisa do dia a dia, ele faz e diz o que entendeu; se
  dois combinam, pergunta entre eles. Portão, porta, fechadura e alarme nunca por dedução.
- Histórico de pedidos: o que ele faz direto pela casa (ligar e desligar pelo nome) e pelas ferramentas próprias
  (volume, vídeo, sequência) passa a aparecer em "o que fez". Em 08/12 "ligar letreiro loja" acendeu o letreiro e o
  histórico mostrava "nada".

## 1.16.7

- "Abre o portão e fecha em 20 segundos", "desliga a TV daqui a 10 minutos": o Walter marca a parte que fica para
  depois (de 1 segundo a 1 hora) e executa sozinho. O que está marcado some se o add-on reiniciar.
- Abrir portão, porta, fechadura ou desarmar alarme com atraso não é permitido: abrir é só na hora, com a pessoa pedindo.
- Pedido com "segundos" ou "minutos" não vai mais pelo caminho rápido nem é aprendido como frase simples (em 08/12
  "pode abrir o portão, em 20 segundos pode fechar" tinha sido aprendido como "abrir o portão").

## 1.16.6

- Abrir portão, porta, fechadura ou desarmar alarme: se a frase chega sem o verbo claro, ou logo depois de outra
  resposta no mesmo aparelho de voz (até 30 s, quando ele pode ter ouvido sem a palavra de ativação), o Walter pergunta
  antes e só abre com o sim. Em 08/12 um som da sala virou "Ape a porta de rolo" e a porta de rolo abriu.
  Fechar não muda, e o pedido claro com a palavra de ativação continua abrindo direto.

## 1.16.5

- "Para", "parar", "chega", "cala a boca", "silêncio": o Walter não manda o pedido para modelo nenhum, não executa
  nada, esquece a pergunta que estava no ar e responde só "Tá.". "Para a música" continua sendo um pedido normal.
  O corte do som no meio da fala é feito pelo aparelho de voz ("Ei Walter" durante a resposta).

## 1.16.4

- Temperatura do ar: com mais de um ar na casa, ele só manda para o que a pessoa disse ou para o do cômodo em que ela
  está; senão pergunta qual. Em 08/12 "coloca o ar em 24 graus" foi para o ar da loja.
- Ar fora do ar no Home Assistant não vira mais "Pronto": ele avisa que o aparelho não está respondendo.
- Ar por infravermelho ligado no controle aparece desligado no Home Assistant. Antes da temperatura o Walter manda o
  modo frio, então o pedido funciona com o ar ligado ou desligado.

## 1.16.3

- Desligar um cômodo inteiro pede confirmação quando a pessoa não disse "tudo". Em 08/12 "desligar o ar da diretoria"
  chegou transcrito como "Desligar a diretoria" e a sala inteira foi desligada. Agora ele pergunta "Desligo tudo aí,
  ou só uma coisa?".
- Histórico dos pedidos: cada pedido respondido (o que ele ouviu, por onde decidiu, o que executou e o que respondeu)
  vai para o portal a cada minuto, para calibrar o agente. O áudio não é enviado.

## 1.16.2

- Na dúvida, o Walter pergunta. Em 08/12, "Pode fechar, já saí" (logo depois de abrir o portão) rodou o script de
  fechar a loja. Agora um script só roda quando a pessoa disse o que ele mexe ("loja", "portão", "diretoria"), nesta
  frase ou no que se falava há pouco; o que a casa ensinou vale ("escritório e diretoria são o mesmo lugar").
- O caminho rápido não decide mais pedido que não diz o quê ("pode fechar", "fecha aí"): vai para o Claude, que sabe
  o que acabou de ser mexido. Se o Claude escolher um script que ninguém citou, o comando não sai e ele pergunta.

## 1.16.1

- Manutenção pelo portal: o Home Assistant não aceita cômodo na entidade principal de um aparelho ("set the area on
  its device instead"). Nesse caso o Walter grava o cômodo no aparelho, e a entidade acompanha.

## 1.16.0

- Manutenção pelo portal: o cômodo e o nome de cada aparelho podem ser mudados na lista técnica do portal. O Walter
  busca o pedido em até 1 minuto (o heartbeat avisa que há mudança esperando), grava no registro do Home Assistant,
  cria o cômodo se ele ainda não existir e devolve ao portal o resultado de cada mudança.
- Nome de portão, porta, fechadura e alarme não muda pelo portal.
- O portal passa a receber só o cômodo que está no Home Assistant. O cômodo deduzido do painel vai como sugestão,
  para o técnico aceitar. Vai também a hora da última mudança de estado de luzes, tomadas, ventiladores e chaves.

## 1.15.2

- Tabela da casa: "desliga" logo depois de "liga" respondia "Já está desligado" e deixava o aparelho aceso, porque
  o aparelho ainda não tinha avisado o Home Assistant. Por 8 segundos depois de um comando do Walter, o pedido
  seguinte no mesmo aparelho é sempre enviado.

## 1.15.1

- Tabela da casa: a proteção de "liga a TV" (não cair na tomada "LED TV") tirava da tabela qualquer pedido com uma
  palavra em comum com um aparelho de outro tipo. Agora só vale quando o pedido inteiro cabe no nome desse aparelho.

## 1.15.0

- **Mapa da casa no portal.** Nova opção "Mapa da casa no portal" (ligada por padrão). O add-on manda ao portal
  PureHome a lista de aparelhos da casa (nome, cômodo, tipo, estado e se está exposto ao assistente) quando o mapa
  muda e de hora em hora. Na página da instalação a equipe vê a casa por cômodo e cadastra outros nomes para cada
  aparelho ("telão", "tv grande"); o Walter busca esses nomes em até 10 minutos e passa a entender.
- Para a lista não sair da casa, desligue a opção.
- Tabela da casa, correções das revisões:
  - a trava de portão, porta, fechadura e alarme vale também pelos apelidos do aparelho (do Home Assistant e do
    portal), não só pelo nome;
  - "liga a TV" não cai mais na tomada "LED TV": palavra que é nome de um aparelho que a tabela não comanda não é
    resolvida por ela;
  - palavra só parecida ("sacada" x "escada") não age sozinha: o Walter confirma ("Você quis dizer X?");
  - a resposta ao "qual você quer?" vale 1 minuto, e frase que começa com verbo é pedido novo; "os dois" só vale
    quando foram lidas duas opções; "a do quarto" é o cômodo, não a quarta opção;
  - "apaga a sanca e a luz" (dois pedidos) e "as luzes" (plural) seguem para a cena/script ou o Claude; lustre e spot
    em tomada contam como luz, como no resto do Walter;
  - frase que a casa combinou como gatilho segue o combinado; nome do Home Assistant vence apelido igual;
  - um aparelho fora do ar não impede os outros ("Pronto. X está fora do ar agora.");
  - para responder "está ligado?", por 8 segundos vale o comando que o Walter acabou de mandar.
- Portal: o estado só sai da casa para luzes, tomadas, ventiladores e chaves; fechadura, alarme e portão vão sem
  estado. Os apelidos do portal ficam gravados na central e valem mesmo com o portal fora no reinício.

## 1.14.0

- **Tabela da casa.** O Walter monta uma tabela dos aparelhos expostos (nome, apelidos, cômodo, tipo) com índice de
  busca por palavra, a partir do mapa da casa. Ligar, desligar e "está ligado?" são resolvidos nela, sem modelo:
  - um aparelho só: age na hora, direto no Home Assistant, e confere o estado antes ("Já está ligado.");
  - dois a quatro: pergunta como a Alexa, lendo as opções ("Tenho 3 com esse nome: A, B e C. Qual você quer?"), e
    entende "o da cozinha", "o segundo", "o último" e "todos";
  - "a luz" de um cômodo com uma luz só é essa luz; com várias, segue para a cena/script do cômodo, como antes.
- Ordem de busca: cômodo falado na frase, depois o cômodo do satélite, depois a casa inteira. Tolera erro de
  transcrição em palavras de cinco letras ou mais.
- Aparelho fora do ar: "X está fora do ar agora." em vez de dizer "Pronto".
- Só entram luzes, tomadas, ventiladores e chaves expostas ao Assist. Portão, fechadura e o que o dono não expôs
  continuam fora; tomada chamada "Portão" passa pela mesma trava.
- O resto continua igual: frases decoradas, modelo rápido e Claude.

## 1.13.2

Correções da segunda opinião (revisão externa de 07/12).

- **Segurança**
  - A trava de portão, porta, fechadura e alarme passa a usar o tipo de verdade do aparelho também nos pedidos que
    vão pelo Claude: uma fechadura chamada "Social" não passa mais como luz por nenhum caminho.
  - Frase decorada é conferida de novo contra a casa a cada uso: se o aparelho saiu ou mudou, o Walter decide de novo.
  - Sem a lista de aparelhos para conferir o alvo, o atalho não age: o pedido vai para o Claude.
- **Acerto**
  - Cômodo que a pessoa falou e a casa não tem ("TV do porão") não liga o aparelho de outro cômodo.
  - Sem o resultado do Home Assistant, o Walter não repete a ação: avisa que não recebeu a confirmação.
  - Depois de um "não era isso", a frase fica com o Claude de vez.
  - Falha na frase de espera não cala mais a resposta.
- Reinicie o Home Assistant depois de atualizar o add-on.

## 1.13.1

Correções da revisão do caminho rápido (07/12).

- **Segurança**
  - "Liga tudo na garagem" (só o cômodo, sem aparelho nem tipo) passa a contar como ação de portão, porta,
    fechadura e alarme: antes passava pela trava e o Home Assistant mexia em tudo do cômodo.
  - A trava decide pelo tipo de verdade do aparelho: uma fechadura chamada "Social" não passa mais como luz.
  - Só script exposto ao Assist é disparado sem espera; os outros voltam a ser recusados pelo Home Assistant.
- **Acerto**
  - Consultas com qualquer nome (agenda, lista de tarefas) nunca são decoradas como comando.
  - Pedidos relativos ou pessoais ("aumenta a luz", "desliga ela", "minha luz") vão sempre ao Claude.
  - Nome repetido em cômodos diferentes exige o cômodo; "TV do quarto" não vira mais a TV da sala.
  - "Apaga as luzes" sem aparelho nem cômodo vai ao Claude; luz de cômodo sem script também (ele sabe das tomadas).
  - "Não era isso" tira a frase do caminho rápido de vez, até o Claude acertar.
  - Quem tem combinados pessoais com o Walter não usa o atalho.
  - Lição nova revê as frases pelo cômodo também, e mudar as Instruções extras revê as frases do assunto.
  - Certeza fora de 0 a 1 não passa. Script que não consegue começar volta como erro, em vez de "Pronto".
- **Velocidade e simplicidade**
  - Portal lento ou fora: o atalho sai da frente por 1 minuto, em vez de custar 2 s por comando.
  - Frase já decorada não regrava o arquivo; perguntas não consultam mais o banco antes da hora.
  - "Liga a tomada do carro" não dispara mais a frase de câmera.
  - Menos código repetido na conversa com o portal.
- Reinicie o Home Assistant depois de atualizar o add-on.

## 1.13.0

- **O caminho rápido aprende.**
  - As frases que deram certo ficam gravadas em disco e continuam valendo depois de reiniciar o add-on.
  - O modelo rápido recebe o que a casa já ensinou ao Walter (apelidos, correções, combinados): "quando eu falar
    telão é a TV da recepção" passa a valer também nos comandos rápidos.
  - Memória em módulos: uma lição nova só faz o Walter rever as frases decoradas que falam do mesmo assunto (ensinou
    algo sobre o telão, ele revê só as frases do telão); todo o resto do que aprendeu continua valendo.
  - Quando o Claude resolve, com uma única ação, um comando simples que o atalho não pegou, o Walter guarda a
    solução: da próxima vez a mesma frase vai direto. Pedidos relativos ("aumenta um pouco") nunca são decorados.
  - "Não era isso" faz o Walter esquecer a frase decorada do pedido anterior.

## 1.12.3

- Caminho rápido: o Walter confere o aparelho antes de mandar o comando. Nome quase igual é trocado pelo nome exato
  do Home Assistant ("Led mesas de trabalho" vira "Led mesas de trabalho escritório") e o cômodo deixa de ir junto;
  aparelho que não existe ou nome ambíguo vai direto ao Claude, sem a recusa do Home Assistant no meio.

## 1.12.2

- Caminho rápido mais certeiro: o modelo rápido agora recebe as "Instruções extras" da casa (ex.: "escritório e
  diretoria são o mesmo lugar") e a regra de que "a luz do cômodo" são todas as luzes dele. Certeza mínima de 0,85.
- Lista de aparelhos enviada ao modelo rápido bem menor (uma linha por aparelho), para caber no limite por minuto da
  conta da Groq.

## 1.12.1

- Caminho rápido: comandos de luz ("acende a luz do escritório") estavam indo direto ao Claude por uma trava a mais
  na 1.12.0. Agora passam pelo modelo rápido, com o cômodo do satélite como contexto.

## 1.12.0

- **Caminho rápido: comando simples não espera o Claude.** Nova opção "Caminho rápido" (ligada por padrão).
  "Acende a luz do escritório", cenas e scripts são decididos por um modelo rápido na nuvem (Groq, pelo portal
  PureHome) e a confirmação já vem pronta, sem a segunda consulta à IA. A mesma frase, da segunda vez em diante, nem
  passa pelo modelo. Perguntas, câmera, conversa, pedidos compostos e qualquer dúvida seguem pelo Claude, como antes.
- Segurança: o modelo rápido só pode escolher uma ferramenta que o Home Assistant já expõe, com os campos que ela
  aceita; pouca certeza, erro do Home Assistant ou demora de mais de 2 s caem no Claude. A trava de portão, porta,
  fechadura e alarme vale igual.
- O texto do pedido e a lista de aparelhos expostos passam pelo portal até a Groq e não são guardados. Para desligar,
  desmarque "Caminho rápido".
- Cada decisão aparece no log ("Rápido (420 ms): ..."), para medir o acerto.

## 1.11.2

- **Scripts respondem na hora, como a Alexa.** Script de ação (cenas, "desligar luzes da diretoria", abrir portão) é
  disparado e o Walter já responde, sem esperar o script terminar (o da diretoria leva uns 10 s). Scripts de consulta
  (verificar_, consultar_, ver_, estado_, status_) continuam esperando, porque devolvem o que o Walter vai falar.
- Reinicie o Home Assistant depois de atualizar o add-on.

## 1.11.1

- **Frase de espera mais cedo, curta e variada.** Pergunta de câmera (carros, alguém, pessoa, câmera) faz o Walter
  falar na hora ("Deixa eu olhar a câmera.", "Já olho a câmera."...), sem esperar o cérebro decidir; o resto ganha a
  frase depois de 2 s em vez de 2,5 s. São 8 frases de cada tipo, curtas, e a mesma não sai duas vezes seguidas.
- Reinicie o Home Assistant depois de atualizar o add-on.

## 1.11.0

- **O Walter não fica mais mudo quando demora.** Se a resposta passar de 2,5 s, ele fala na hora uma frase de espera
  ("Opa, deixa eu dar uma olhada na câmera agora, aguarda só um instante, tá?" quando vai olhar a câmera; "Opa, só um
  instante, estou analisando isso agora..." nos outros casos), e a resposta vem logo depois, na mesma fala. Respostas
  rápidas continuam sem frase. Precisa de voz (TTS) com fala em fluxo, como o Piper; sem isso nada muda.
- Para valer, reinicie o Home Assistant depois de atualizar o add-on (a integração Walter é atualizada no reinício).

## 1.10.2

- **Perguntar se o portão está aberto funciona pelo satélite de voz.** A trava de segurança de portão, porta,
  fechadura e alarme também barrava só *olhar* (o script "verificar portão" e a leitura de estados). Agora só abrir,
  fechar, trancar e desarmar continuam travados; consultar fica liberado.

## 1.10.1

- **Vigia: escolhe a IA sozinho.** Com "Vigia: IA que confirma" vazio e sem IA preferida no Home Assistant, a 1.10.0
  falhava em toda confirmação. Agora usa a primeira entidade ai_task da casa.
- **Vigia: cada consulta à IA aparece no log** ("movimento há 52 s; a IA disse: NAO..."), para ajustar a sensibilidade
  com a câmera de verdade. Câmera fora do ar também aparece (uma vez, e de novo quando volta).

## 1.10.0

- **Vigia do portãozinho.** Nova opção "Vigia: câmera". O add-on compara as fotos da câmera aqui mesmo, sem custo, e
  quando alguém fica parado ali mais de "Vigia: segundos parado" (padrão 45 s), manda uma foto à IA do Home Assistant
  para confirmar se é uma pessoa esperando. Quem só passa na calçada e carro na rua não contam. Confirmado, o Walter
  avisa nos satélites e nos celulares escolhidos, e espera 5 minutos antes de avisar de novo. Até 200 consultas à IA
  por dia; as fotos não são guardadas.
- Corrigida a tradução da opção "Portão, porta, fechadura e alarme" (o texto quebrava o arquivo de traduções).

## 1.9.0

- **Fala na nuvem (mais rápida).** Nova opção "Fala na nuvem" na integração Walter (Configurar). Ligada, o áudio do
  pedido vai pelo portal da PureHome para o Whisper large-v3-turbo na nuvem, em menos de um segundo, no lugar dos ~7 s
  do Whisper no próprio equipamento. O add-on usa o mesmo acesso que já tem ao portal; nenhuma chave nova no cliente.
- **O STT da casa vira reserva.** Se a nuvem falhar, demorar mais de 10 s ou o pedido passar de 30 s, o mesmo áudio vai
  na hora para o STT escolhido nas opções, como antes. O áudio não é guardado em lugar nenhum.
- No assistente de voz, use o STT **"Walter Voz"** para valer a opção.

## 1.8.2

- **"Põe X no YouTube" troca o vídeo de verdade.** Na Fire TV, a página de busca não trocava o vídeo que já estava
  tocando nem dava play. Agora o add-on pega o primeiro vídeo da busca (lendo a página de resultados do YouTube, sem
  chave e sem custo) e abre o link direto, que troca e começa a tocar. Se não conseguir, abre a busca como antes.
- **O OK depois da busca é pulado** quando o vídeo já abriu direto (no vídeo, ele pausaria).
- **"Continuou o vídeo antigo" agora conta como falha**, e não como "tocando". O Walter não diz mais que deu certo
  quando a TV seguiu no vídeo de antes.

## 1.8.1

Correções de segurança do reconhecimento de voz e do bloqueio de portão, porta, fechadura e alarme.

- **Scripts expostos também são barrados.** Um script como "abrir portão", que chega ao Walter sem argumentos, passava
  pelo bloqueio. Agora o nome da própria ferramenta também é conferido.
- **Portão pela área inteira.** Um pedido de "abrir" cover de um cômodo, sem nome e sem dizer que é cortina, agora conta
  como sensível, porque pode incluir o portão.
- **Ninguém toma o lugar de quem já tem voz.** Se alguém disser o nome de uma pessoa que já tem a voz guardada (ou
  disser "eu sou o Bruno" antes), o Walter não grava a voz nova por cima. Só a própria pessoa, reconhecida pela voz,
  refaz o cadastro.
- **Apagar a voz de outra pessoa só pelo app.** "Esquece minha voz" vindo de uma voz que o Walter não reconhece não
  apaga mais nada pelo nome. Pelo app do Home Assistant, com o usuário logado, continua dando.
- **Modelo de voz num endereço fixo.** O arquivo do modelo foi republicado no GitHub e o build passou a falhar na
  conferência do SHA-256. Agora ele vem de um commit fixo do Hugging Face, com o mesmo arquivo (e o mesmo hash) de antes;
  as vozes já cadastradas continuam valendo.

## 1.8.0

- **Reconhecer quem fala pela voz** (opção `voz_reconhecer`, desligada por padrão).
  - "Walter, aprende minha voz" começa o cadastro. O Walter pergunta o nome, se ainda não souber, e pede o
    consentimento: "Posso guardar como a sua voz soa, só para te reconhecer aqui em casa?".
  - Só um sim claro vale, e quem decide isso é o código, não o modelo. O sim e a recusa ficam registrados.
  - Depois a pessoa diz 4 frases curtas.
- **Só a assinatura da voz.** Cada frase vira na hora uma assinatura de voz (um embedding de 256 números, calculado no
  próprio equipamento com o modelo WeSpeaker ResNet34). O Walter guarda só a média das assinaturas e nunca guarda
  gravações.
- **Reconhecimento em cada pedido.** O pedido que vem do satélite é comparado com as vozes cadastradas. O resultado é
  "voz reconhecida", "parece o Bruno, mas sem certeza" ou "pessoa da casa não identificada". Pelo app, continua valendo
  o usuário logado (`context.user_id`).
- **"Walter, esquece minha voz".** Apaga na hora a assinatura de quem está falando. Se o Walter não souber quem é,
  pergunta o nome. A revogação fica registrada.
- **Portão, porta, fechadura e alarme** (opção `acoes_sensiveis`). A voz serve para personalizar; sozinha, não abre
  nada.
  - `app` (padrão): essas ações só acontecem pelo app ou painel do HA, com o usuário logado.
  - `voz`: aceita também uma voz reconhecida. Com uma voz só parecida, o Walter pergunta "É você, Bruno?", e o sim
    libera por 2 minutos.
  - `livre`: o comportamento de antes, quando qualquer satélite podia pedir.
- **Integração.** Nova entidade de STT, "Walter Voz", que embrulha o STT da casa. O texto continua vindo do STT de
  verdade, e o add-on recebe só uma cópia do áudio para calcular a assinatura. Para ligar:
  1. Escolha o STT nas opções da integração.
  2. Troque o STT do assistente de voz por "Walter Voz".
- **Imagem do add-on em Debian trixie**, com Python 3.13. O motor do modelo de voz (onnxruntime) não existe para
  Alpine. O modelo (26,5 MB, Apache-2.0) é baixado no build, com URL e SHA-256 fixos, e não fica no repositório.
- **Custo do modelo.** Com o modelo carregado, o add-on usa cerca de 60 MB a mais de memória. Medido num Apple M4, cada
  assinatura gasta perto de 16 ms de CPU por segundo de áudio. O áudio que vai para a assinatura tem no máximo 10 s, e o
  modelo só carrega com `voz_reconhecer` ligado.

## 1.7.0

- **Aprender com os erros.** Os pedidos que falham ficam registrados no equipamento por 90 dias, com a frase, o tipo e
  um detalhe curto. Os tipos são:
  - erro de uma ferramenta;
  - uma sequência que parou no meio, também quando roda em segundo plano;
  - um vídeo que não começou a tocar pela conferência da sessão de mídia;
  - "disse que fez sem fazer";
  - um pedido que terminou em "não consegui".
- **"Não era isso".** Quando a pessoa corrige o Walter ("não era isso", "você errou", "tá errado"…), o pedido anterior
  do mesmo aparelho, dos últimos 10 minutos, é registrado junto com a resposta que o Walter deu. O Walter pede
  desculpas e faz o certo, ou pergunta o que era.
- **Relatório semanal.** O resumo dos últimos 7 dias, por tipo, por ferramenta e pelas frases que mais falharam, vai
  para três lugares:
  - o arquivo `walter_relatorio_semanal.json`, na pasta de dados do add-on;
  - o sensor `sensor.walter_aprendizado` no Home Assistant;
  - a rota `/v1/relatorio`, para o Portal.
- O Walter não altera o próprio código: ele só registra e relata, e quem corrige é a PureHome.

## 1.6.0

- **Hábitos.** Cada pedido que muda algo na casa fica registrado no equipamento do cliente, com a pessoa, a frase, a
  hora e o que foi feito. Nada sai da casa.
- **Favoritos.** As cinco frases mais pedidas de cada pessoa no último mês entram no contexto. Assim o Walter entende
  "o de sempre", e o Portal poderá mostrá-las depois.
- **Sugestões de automação.** O Walter percebe quando a mesma pessoa pede a mesma coisa no mesmo horário, com até meia
  hora de diferença, em quatro dias ou mais das últimas duas semanas. Então oferece, uma vez e sem insistir: "Percebi
  que todo dia por volta das 19h você pede 'desliga o escritório'. Quer que eu faça isso sozinho?".
  - **Sim** cria a automação `automation.walter_…` no Home Assistant, com o horário e os dias da semana. Só vale o sim
    de um administrador do HA pelo app, ou o sim pelo satélite quando a opção "Gravar cenas e automações pelos
    satélites" está ligada. O sim de outra pessoa fica guardado até um administrador confirmar.
  - **Não** encerra a sugestão de vez.
  - **Depois** oferece de novo em uma semana.
  - Portão, porta, fechadura e alarme nunca viram automação.
- **Gravar como cena, garantido.** Depois de um pedido composto que deu certo, a pergunta "Quer que eu grave isso como
  uma cena? Qual nome?" não depende mais do modelo lembrar. Ela só aparece para quem pode gravar.

## 1.5.0

- **Correções viram preferência permanente.** Frases como "fala mais curto", "não me chama de senhor", "prefiro a luz
  mais baixa" ou "da próxima vez avisa antes" ficam guardadas sem a pessoa precisar dizer "lembra". Quem decide é o
  código, não o modelo. Vão para a memória de quem está falando ou, se ninguém foi identificado, para a da casa.
  Pedidos para agora, como "fala mais alto a TV" ou "para de tocar", não contam.
- **Combinados por voz.** "Quando eu disser 'cheguei', liga a sala" fica guardado. Depois, quando a mesma pessoa diz
  só "cheguei", o Walter faz o combinado sem perguntar. O combinado de uma pessoa não vale para outra.
- **Combinados sempre no contexto.** As preferências e os combinados de quem fala entram em todo pedido, num bloco
  próprio, mesmo quando a memória já tem muitas lembranças.
- **"O que você sabe de mim?"** traz só a memória daquela pessoa, sem a da casa nem a de outras pessoas. Se o Walter
  não souber quem está falando, pergunta o nome antes.
- **"Esquece isso"** apaga a última coisa guardada na conversa, nunca uma lembrança de outra pessoa.
- **Pessoa nova pelo app.** Quando fala um usuário do Home Assistant que ainda não está ligado a ninguém da casa, o
  Walter oferece se conhecerem. Depois de um "agora não", não oferece de novo por 7 dias.
- No primeiro contato nada é gravado antes do "posso guardar?", como já era.

## 1.4.5

- **Aparelho do YouTube decidido no código.** Quando o pedido é de YouTube ou vídeo e não diz onde, o próprio add-on
  escolhe o aparelho e manda a escolha pronta para o Claude, sem depender do modelo. Ele escolhe quando existe um só
  destino com botão de YouTube no painel (na TV ou num script que liga tudo, como o telão), ou quando todos ficam no
  mesmo cômodo. Se houver destinos em mais de um cômodo, vale o do cômodo de onde veio o pedido. Se a pessoa citar um
  aparelho ou cômodo, quem decide continua sendo o modelo.
- **Cômodo das luzes sem perguntar.** Em "deixa só os LEDs" sem cômodo, vale o cômodo do satélite de onde veio o
  pedido. Se o satélite não tiver cômodo, vale o do aparelho escolhido para o vídeo.
- **Volume pela barra do painel.** Em "volume médio", "baixinho", "alto" ou "N por cento", o add-on acha a barra de
  volume do painel (input_number ou number com "volume" no nome, do cômodo do aparelho ou a única da casa) e calcula
  o valor pela faixa: médio é 50%, baixinho 20% e alto 75%, arredondados ao passo da barra. O Walter usa essa barra
  com set_value, e não teclas de volume. Sem barra no painel, segue com o volume_level do media_player.
- **Vídeo ou app na TV sempre pelo executor.** Com o YouTube já tocando, o modelo tinha chamado `servico_chamar`
  com o link do vídeo sem o app, e a Fire TV abriu "Abrir com". Agora `servico_chamar` com `am start` ou `monkey`, e
  `atalho_executar` num botão de YouTube, seguem pelo mesmo caminho do `acoes_executar`. Esse caminho põe o pacote do
  YouTube da TV no link, passa dos diálogos e confere a sessão de mídia.
- **O vídeo que já tocava não conta como o novo.** Antes de abrir, o Walter anota o título que está tocando. Só
  confirma quando a sessão de mídia mostra outro título. Enquanto o vídeo antigo segue na tela, ele espera sem apertar
  play, que pausaria esse vídeo. Se no fim continuar o mesmo título, o resultado diz isso.
- O Walter não pede mais para a pessoa "conferir na tela": quem confere é o add-on.
- Essas escolhas aparecem no log como "Decidido para este pedido".

## 1.4.4

- **Passa da tela "Quem está assistindo?" do YouTube.** Com a TV recém-ligada na tomada, o YouTube abre pedindo o
  perfil e perde o vídeo. Agora o Walter confere se o vídeo está mesmo tocando, pela sessão de mídia da TV (estado
  "tocando" e o título do vídeo). Se aparecer o seletor de perfil, ele aperta OK (o primeiro perfil já vem marcado),
  espera e abre o vídeo de novo; se o vídeo estiver parado, manda play. Só diz que está tocando com essa confirmação,
  e o título aparece no resultado.
- O seletor é reconhecido pelo texto da tela. Como o YouTube da Fire TV pode esconder esse texto, também conta como
  seletor a TV recém-ligada, no YouTube e sem vídeo na sessão de mídia.
- **Aviso "Não foi possível detectar o seu controle remoto"** (Fire TV sem controle pareado, logo depois de ligar):
  também sai com OK. Enquanto o app pedido não estiver na frente, o Walter reconhece os diálogos conhecidos, aperta OK,
  espera e reabre o vídeo. Numa tela desconhecida, só reabre o vídeo, porque um OK na tela inicial abriria outro app.
- **Usa os botões do controle do painel.** OK e play/pause são apertados pelos botões do controle remoto do painel
  daquela TV (ex.: ● e play/pause do card da TV), achados no mapa pelo comando ou pelo nome. Sem botão no painel, manda a
  tecla direto.
- Vale também quando o YouTube é aberto por um botão ou script (ex.: o script que liga o telão e abre o YouTube): o
  Walter acha a TV do mesmo cômodo ou da mesma vista do painel e confere nela.
- Antes de conferir, ele espera a TV voltar e recarrega a integração Android TV, agora até 8 vezes.
- Pedidos com YouTube rodam em segundo plano, porque a conferência leva de 10 a 40 segundos. O resultado vai para a
  conversa seguinte e, se falhar, para uma notificação no HA.
- Cena gravada a partir de um pedido com a TV desligada: se não estiver tocando 8 s depois de abrir, aperta OK e abre
  de novo.

## 1.4.3

- **Vai direto para o telão.** Um botão de YouTube no painel que chama um script (ex.: liga a tomada do telão e abre
  o YouTube) agora conta como o aparelho preferido, mesmo com a TV indisponível porque a tomada está desligada. Um script
  com YouTube no nome também conta. Com um só preferido, o Walter não pergunta em qual TV.
- **Cômodo pelo painel.** Entidades sem cômodo no Home Assistant ganham o cômodo da vista do painel em que aparecem,
  quando a vista tem o nome de um cômodo (ex.: vista "Escritório"). Isso vale para luzes, botões e a busca.
- **"Só os LEDs" sem afirmar o que não leu.** A lista de luzes lê o estado de cada luz na hora (o mapa guarda o de até
  10 minutos atrás). Interruptores de parede (nome ou aparelho com luz, spot, 2x2, interruptor...) contam como luz.
  Outros switches aparecem à parte, e o Walter não mexe neles sem ter certeza. LEDs sem cômodo no HA também aparecem.
  O Walter só fala do estado das luzes que leu.

## 1.4.2

- **O vídeo do YouTube abre de verdade.** O link era mandado sem dizer qual app, e a Fire TV ficava na tela "Abrir
  com". Agora o Walter põe no fim o app do YouTube daquela TV (o do botão do painel que abre o YouTube nela; numa Fire TV
  sem botão, `com.amazon.firetv.youtube`). Uns 5 segundos depois, ele pergunta à TV qual app está na tela: só diz que
  está tocando se for o YouTube. Se ficou no "Abrir com" ou em outro app, ele diz.
- **Vai direto para a TV certa.** Sem aparelho no pedido, o aparelho com botão de YouTube no painel é o preferido e o
  Walter vai direto nele. TVs que só têm o YouTube na lista de fontes entram quando a pessoa cita a TV ou o cômodo. Se
  perguntar, usa os nomes do cliente (vista do painel, apelidos).
- **"Deixa só os LEDs".** Ferramenta nova que lista as luzes do cômodo separadas em LEDs (inclusive tomadas/switches com
  LED no nome) e outras luzes. O Walter apaga só as outras luzes acesas e liga os LEDs apagados: nunca desliga um LED
  nem apaga tudo para religar.
- Em segundo plano, o Walter diz só que está ligando o aparelho, sem prometer que o vídeo vai tocar; o resultado
  (inclusive o que foi conferido na tela) vai para a notificação e para a conversa seguinte.

## 1.4.1

- **O Walter não diz mais "pronto" sem ter feito.** Na 1.4.0, um pedido composto por voz terminou com "Pronto." sem
  nada acontecer: a resposta do Claude foi cortada pelo limite de tokens (raciocínio + uma lista grande de passos) e,
  sem texto, o add-on respondia "Pronto." por padrão. Agora:
  - resposta cortada é repetida uma vez com mais espaço; se cortar de novo, ele diz que não conseguiu;
  - resposta sem texto vira "Não consegui fazer isso agora..." quando nada foi executado;
  - se ele disser que fez ("pronto", "liguei", "coloquei"...) sem nenhuma ferramenta ter mudado algo, o add-on
    cobra o Claude para executar de verdade ou dizer o que não conseguiu; se insistir, a resposta vira "não
    consegui".
- **TV desligada na tomada sem passo que a liga:** em vez de esperar 2 minutos à toa, o Walter recebe na hora as
  tomadas, scripts e botões do painel do mesmo cômodo (ou com nome parecido) e monta de novo pondo primeiro o que liga.
- **Pedido em segundo plano:** o Walter diz que está ligando, não "pronto". Se falhar, aparece uma notificação
  "Walter" no Home Assistant, e na conversa seguinte ele sabe em que passo parou.
- **Onde tocar.** O mapa lista os aparelhos que abrem o YouTube (por botão do painel ou pela lista de fontes da TV).
  Se o pedido não diz onde ("coloca no YouTube..."), o Walter usa o único aparelho com YouTube, ou o do cômodo de onde
  veio o pedido; se ficar em dúvida, pergunta ("no telão ou na TV da sala?").
- **Log para depurar:** cada pedido, cada ferramenta (com os argumentos e o resultado resumido), cada ferramenta do
  Assist pedida ao HA e a resposta final aparecem no log do add-on (nível INFO).

## 1.4.0

- **Mapa da casa.** O Walter lê os painéis do Home Assistant (todos os dashboards), os cômodos, os aparelhos, as
  entidades (inclusive as que não estão expostas ao Assist), as cenas e os scripts. Com isso monta um mapa do que
  existe em cada cômodo e do que cada botão do painel faz, e usa esse mapa para atender pedidos como "abre o YouTube
  na TV do escritório" com o mesmo comando do botão. O mapa é refeito a cada 10 minutos.
- Ferramentas novas: buscar no mapa, apertar um botão do painel e chamar um serviço do HA. O serviço livre só vale
  para domínios de controle comum (luz, tomada, clima, mídia, cortina, cena, script etc.) e para entidades que
  existem na casa.
- **Segurança.** Portão, porta, fechadura e alarme sempre pedem confirmação antes. Serviços de sistema (add-ons,
  shell, reinício, gravação) nunca são chamados. Comandos `adb` só valem se já estiverem num botão do painel ou
  forem teclas, abrir um app ou abrir um link do YouTube, Netflix ou Spotify.
- **Pedido composto numa frase.** "Liga o painel, põe o show no YouTube em volume médio e deixa só os LEDs" vira uma
  sequência de passos executados em ordem: ligar a tomada, abrir o vídeo na TV, acertar o volume pelo meio da faixa,
  apagar as outras luzes do cômodo e manter as de LED (pelo nome: LED, fita).
- **Aparelho atrás de tomada.** Se a TV ou o painel está indisponível (tomada desligada), o Walter liga a tomada, espera
  até 25 s e recarrega a integração do aparelho (até 6 vezes, a cada 15 s) até ele voltar. Isso roda em segundo plano
  e o Walter avisa que já está ligando.
- **Gravar como cena.** Depois de um pedido composto, o Walter pergunta "Quer que eu grave isso como uma cena? Qual
  nome?". Com o sim, cria o script `script.walter_<nome>` ("Walter · <nome>"), com a mesma espera do aparelho,
  rótulo **Walter** e exposto ao Assist. Só administradores do HA gravam pelo app ou painel; pelos satélites de voz,
  só com a opção **Gravar cenas pelos satélites de voz** ligada.
- Quando um botão não tem nome claro, o Walter pergunta o que ele faz e guarda a resposta na memória da casa.
- Opções novas: **Mapa da casa** (ligada por padrão) e **Gravar cenas pelos satélites de voz** (desligada).
- A integração passa a informar se o usuário logado é administrador do HA.
- **Cópia local do mapa** em `/data/mapa_da_casa.json` (cômodos, entidades, botões dos painéis e cenas do Walter),
  refeita a cada leitura. Fica no equipamento do cliente e entra no backup do Home Assistant; as cenas gravadas ficam
  nos scripts do HA, que também entram no backup.

## 1.3.1

- **Previsão e lista de compras voltam sozinhas depois que o Home Assistant reinicia.** Na 1.3.0, logo depois de
  reiniciar o HA, a previsão falhava com "HTTP 502 Bad Gateway" até reiniciar o add-on. Agora, em 502, 503 ou 504
  ou com a conexão caída, o Walter tenta de novo (depois de 1, 2 e 4 s), numa conexão nova. Se o HA ainda não
  responder, ele diz que não conseguiu ver a previsão agora e pede para tentar de novo, sem falar de erro técnico.
- A previsão lê só a entidade de clima, em vez da lista inteira de entidades, depois da primeira vez.
- Sem integração de clima na casa, o Walter explica que falta instalar o **Met.no** (grátis), em vez de dizer que
  "não tem acesso".

## 1.3.0

- **Previsão do tempo.** "Vai chover amanhã?", "como está o tempo?" e "previsão da semana" usam a entidade de clima
  do Home Assistant (ex.: Met.no, grátis). O Walter fala a condição, a temperatura e a chance de chuva. Se a casa não
  tiver previsão, ele avisa para adicionar a integração Met.no. A opção **Entidade de clima** escolhe outra entidade.
- **Pesquisa na internet e notícias.** Para notícias, resultados de jogos, horários de funcionamento e outros fatos
  recentes, o Walter pesquisa na web (busca do próprio Claude, no Brasil) e responde em poucas frases, citando a fonte
  pelo nome. No máximo 2 buscas por pergunta.
- Cada busca custa US$ 0,01 e é registrada no uso da casa, separada dos tokens, para o Portal repassar ao cliente.
- Opções novas: **Pesquisa na internet** (ligada por padrão) e **Limite de buscas por dia** (padrão 50). Ao chegar
  no limite, as conversas novas seguem sem busca até a meia-noite.
- Se a busca na web estiver desligada na conta da Anthropic, o Walter segue sem ela e registra o aviso no log.

## 1.2.0

- **Conhecer a casa.** Na primeira conversa, se ainda não conhece ninguém, o Walter se apresenta e conduz um primeiro
  contato curto, uma pergunta por vez: nome e como quer ser chamado, quem mora ali, rotina e preferências. No fim
  resume o que aprendeu e pergunta "Posso guardar o que aprendi para lembrar de você?". Só grava com o sim. A resposta,
  sim ou não, fica registrada. Com o não, não oferece de novo por 7 dias.
- "Walter, vamos nos conhecer de novo" refaz o primeiro contato de quem está falando; "cadastra uma pessoa nova" faz o
  de outra pessoa.
- **Memória por pessoa.** Cada lembrança é da casa ou de uma pessoa. A memória de uma pessoa só entra na conversa
  com ela. "O que você sabe de mim?" e "esquece isso" valem para quem está falando.
- **Quem está falando:** pelo app ou painel do HA, o usuário logado; pelo satélite de voz, a pessoa diz quem é
  ("sou o Bruno") e vale até o fim da conversa. A integração também manda o satélite e o cômodo de onde veio a frase.
- O uso do Claude passa a ser registrado por pessoa.
- O banco `/data/walter.db` é atualizado sozinho; a memória que já existia vira memória da casa.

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
