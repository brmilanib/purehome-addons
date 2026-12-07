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
ESPERA_FALA_S = 2.5            # 1.11.0: resposta demorando mais que isso -> o Walter fala uma frase de espera
# cada frase passa de 60 letras: é o que faz o HA começar a falar na hora, antes da resposta final
FRASES_ESPERA = (
    "Opa, só um instante, estou analisando isso agora para te responder certinho.",
    "Deixa eu ver isso aqui rapidinho, aguarda só um momento que eu já te respondo.",
    "Um momento, estou verificando aqui no sistema da casa e já te falo, tá bom?",
)
FRASES_CAMERA = (
    "Opa, deixa eu dar uma olhada na câmera agora, aguarda só um instante, tá?",
    "Estou acessando a câmera agora, só um momento que eu já te digo o que aparece.",
    "Um instante, estou analisando a imagem da câmera para te responder certinho.",
)
