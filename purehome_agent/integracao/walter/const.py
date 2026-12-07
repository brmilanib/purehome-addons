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
