"""Constantes da integração Walter PureHome."""

DOMAIN = "walter"
CONF_URL = "url"
CONF_TOKEN = "token"
ARQUIVO_CONEXAO = "conexao.json"
TIMEOUT_S = 45
MAX_RODADAS_HA = 8
CONF_STT_BASE = "stt_base"     # 1.8.0: STT de verdade que a entidade "Walter (voz)" embrulha
CONF_NUVEM = "stt_nuvem"       # 1.9.0: transcrição na nuvem (portal -> Groq), com o STT de verdade como reserva
MAX_NUVEM_BYTES = 30 * 16000 * 2  # pedido de até 30 s vai para a nuvem; mais que isso fica no STT local
TIMEOUT_NUVEM_S = 10           # se a nuvem não responder nisso, o STT local entra
MAX_AUDIO_BYTES = 10 * 16000 * 2  # cópia do áudio para a assinatura de voz: até 10 s
VOZ_VALIDADE_S = 30.0          # o texto da conversa precisa bater com o do STT de até 30 s atrás
ESPERA_FALA_S = 2.0            # 1.11.0: resposta demorando mais que isso -> o Walter fala uma frase de espera
# 1.11.1: frases curtas e variadas (o HA começa a falar na hora por causa de uma chamada externa "aguardar" logo depois)
FRASES_ESPERA = (
    "Só um instante.", "Um segundinho.", "Já vejo isso.", "Deixa comigo, um momento.", "Peraí, já te falo.",
    "Hum, deixa eu ver.", "Um momentinho.", "Já te digo.",
)
FRASES_CAMERA = (
    "Deixa eu olhar a câmera.", "Já olho a câmera.", "Olhando a câmera agora.", "Um instante, vendo a câmera.",
    "Abrindo a câmera aqui.", "Peraí, vou espiar a câmera.", "Vou conferir na câmera.", "Deixa eu ver na câmera.",
)
# 1.16.12: comando ("liga", "apaga", "põe"...) -> o Walter fala primeiro e faz em seguida, sem ficar mudo.
# 0,4 s de folga: frase repetida, que responde em 0,1-0,3 s, sai sozinha, sem "beleza" na frente.
ESPERA_COMANDO_S = 0.4
FRASES_COMANDO = (
    "Beleza, deixa comigo.", "Opa, pode deixar.", "Beleza, já faço.", "Pode deixar.", "Opa, já vou.", "Tá, um instante.",
)
# ...menos no que pode voltar com pergunta de confirmação: aí "pode deixar" antes do "tem certeza?" soa errado
SEM_ACK = r"\babr|destranc|port[aã]o|\bportas?\b|alarme|fechadura"
# pergunta que com certeza vai olhar a câmera: a frase sai na hora, sem esperar o cérebro decidir
PALAVRAS_CAMERA = r"c[aâ]mera|carros?\b|algu[eé]m|pessoas?\b|\bgente\b|quem (est[aá]|t[aá])|ve[ií]culos?"
# ...mas não quando a frase é um comando ("liga a tomada do carro"): aí ninguém vai olhar câmera nenhuma (1.13.1)
COMECA_COMANDO = (r"\s*(?:(?:ei|oi|o)\s+)?(?:walter[\s,]+)?(?:lig|deslig|acend|apag|abr|fech|aument|diminu|abaix|sob|toc|"
                  r"p[oõ]e|coloc|ativ|rod|tranc|destranc)")
# 1.11.2: script de ação (não de consulta) é disparado e o Walter responde na hora, como a Alexa
SCRIPT_CONSULTA = r"script__(verificar|consultar|ver|estado|status)_"
