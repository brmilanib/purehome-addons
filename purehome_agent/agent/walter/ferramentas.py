"""Ferramentas próprias do Walter (executadas aqui no add-on): memória, pessoas, primeiro contato, lista de compras,
previsão do tempo e mapa da casa (botões dos painéis e chamada de serviço com lista branca)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from ..config import data_dir
from .acoes import Acoes, Execucao, Passo
from .banco import CATEGORIAS, Banco
from .clima import QUANDO, Clima, SemPrevisao
from .conhecer import MODOS, PERGUNTA_GUARDAR, Quem, roteiro
from .ha import HAErro, ListaCompras
from .habitos import automacao, desfazer_passo, passo
from .mapa import (LUGAR_INTEIRO, PORTA, SENSIVEIS_DOMINIOS, SENSIVEIS_NOMES, MapaCasa, alvos_da_acao, e_porta, normalizar,
                   scripts_da_acao)
from .persona import PERSONAS
from .registro import _gravar_comodo, protegida
from .voz import Voz

log = logging.getLogger("purehome.walter")


def _curto(valor: Any, n: int) -> str:
    s = valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False, default=str)
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n] + "…"


def _obj(props: dict[str, Any], obrig: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": obrig, "additionalProperties": False}


_LISTA = {"type": "array", "items": {"type": "string"}}
_ESCOPO = {"type": "string", "enum": ["pessoa", "casa"],
           "description": "pessoa = só de quem está falando (precisa estar identificado); casa = vale para todos."}
_ITEM = _obj({
    "texto": {"type": "string", "description": "Frase completa e autoexplicativa, ex.: 'O Bruno acorda às 6h30'."},
    "categoria": {"type": "string", "enum": list(CATEGORIAS)},
    "escopo": _ESCOPO,
}, ["texto", "categoria", "escopo"])

DEFINICOES: list[dict[str, Any]] = [
    {
        "name": "memoria_lembrar",
        "description": "Guarda algo duradouro que a pessoa contou: preferência, rotina, nome de pessoa ou cômodo, ou um "
                       "fato da casa. Escreva o texto completo e autoexplicativo, por exemplo 'O Bruno gosta do "
                       "escritório a 23 graus'. Correções de jeito ('fala mais curto', 'não me chama de senhor') são "
                       "preferências da pessoa.",
        "input_schema": _obj({
            "texto": {"type": "string", "description": "O que lembrar, numa frase completa."},
            "categoria": {"type": "string", "enum": list(CATEGORIAS)},
            "escopo": _ESCOPO,
        }, ["texto", "categoria", "escopo"]),
        "strict": True,
    },
    {
        "name": "memoria_buscar",
        "description": "Procura na memória. Use antes de apagar algo, para 'o que você sabe de mim?' (escopo pessoa) "
                       "ou quando precisar de um detalhe que não está no contexto. Consulta vazia lista as mais recentes.",
        "input_schema": _obj({
            "consulta": {"type": "string"},
            "escopo": {"type": "string", "enum": ["pessoa", "casa", "todos"],
                       "description": "todos = da casa e de quem está falando (nunca a de outra pessoa)."},
        }, ["consulta", "escopo"]),
        "strict": True,
    },
    {
        "name": "memoria_esquecer",
        "description": "Apaga lembranças pelo número [id] mostrado na memória ou na busca. Use quando a pessoa pedir "
                       "para esquecer algo ou quando uma informação mudou.",
        "input_schema": _obj({"ids": {"type": "array", "items": {"type": "integer"}}}, ["ids"]),
        "strict": True,
    },
    {
        "name": "pessoa_identificar",
        "description": "Registra quem está falando nesta conversa, quando a pessoa disser o nome ('sou o Bruno'). "
                       "Só funciona para pessoas já cadastradas.",
        "input_schema": _obj({"nome": {"type": "string"}}, ["nome"]),
        "strict": True,
    },
    {
        "name": "conhecer_iniciar",
        "description": "Começa o primeiro contato ('Conhecer a casa') e devolve o roteiro a seguir. primeira_vez: "
                       "ninguém cadastrado; de_novo: 'vamos nos conhecer de novo'; nova_pessoa: 'cadastra uma pessoa "
                       "nova'.",
        "input_schema": _obj({"modo": {"type": "string", "enum": list(MODOS)}}, ["modo"]),
        "strict": True,
    },
    {
        "name": "conhecer_salvar",
        "description": "Termina o primeiro contato. Só depois de resumir e perguntar se pode guardar: confirmado=true "
                       "grava a pessoa e o que foi aprendido; confirmado=false não grava nada (também serve para "
                       "'agora não').",
        "input_schema": _obj({
            "confirmado": {"type": "boolean"},
            "nome": {"type": "string", "description": "Nome da pessoa ('' se não disse)."},
            "como_chamar": {"type": "string", "description": "Como ela quer ser chamada ('' se for o próprio nome)."},
            "itens": {"type": "array", "items": _ITEM},
        }, ["confirmado", "nome", "como_chamar", "itens"]),
        "strict": True,
    },
    {
        "name": "compras_adicionar",
        "description": "Adiciona itens à lista de compras da casa. Um item por posição, com quantidade se a pessoa disser "
                       "(ex.: '2 litros de leite').",
        "input_schema": _obj({"itens": _LISTA}, ["itens"]),
        "strict": True,
    },
    {
        "name": "compras_remover",
        "description": "Remove itens da lista de compras (quando a pessoa comprou ou desistiu). Use os nomes como estão na lista.",
        "input_schema": _obj({"itens": _LISTA}, ["itens"]),
        "strict": True,
    },
    {
        "name": "compras_ler",
        "description": "Lê os itens pendentes da lista de compras.",
        "input_schema": _obj({}, []),
        "strict": True,
    },
    {
        "name": "tempo_previsao",
        "description": "Clima e previsão do tempo da casa, pela integração de clima do Home Assistant. Use para "
                       "'vai chover?', 'como está o tempo?', 'qual a temperatura lá fora?', 'previsão para amanhã'. "
                       "agora = condição atual e próximas horas; hoje = resto do dia; amanha = amanhã; proximos_dias = "
                       "até 5 dias. Prefira esta ferramenta à busca na web para o tempo da casa.",
        "input_schema": _obj({"quando": {"type": "string", "enum": list(QUANDO)}}, ["quando"]),
        "strict": True,
    },
    {
        "name": "mapa_buscar",
        "description": "Procura no mapa da casa: aparelhos e entidades (inclusive as que não estão expostas ao Assist, "
                       "com cômodo, apelidos e estado) e botões dos painéis do cliente (com o id do atalho e a ação que "
                       "fazem). Use quando o pedido não bate com as ferramentas do Assist: 'liga o painel das telas', "
                       "'põe no YouTube', 'aumenta o som do receiver'. Busque por palavras do pedido.",
        "input_schema": _obj({"texto": {"type": "string"}}, ["texto"]),
        "strict": True,
    },
    {
        "name": "luzes_comodo",
        "description": "Luzes de um cômodo (ou da casa toda, com comodo vazio) separadas em LEDs (fitas, LED) e "
                       "outras luzes, com o estado de cada uma. Use para 'deixa só os LEDs', 'apaga tudo menos a fita'.",
        "input_schema": _obj({"comodo": {"type": "string"}}, ["comodo"]),
        "strict": True,
    },
    {
        "name": "atalho_executar",
        "description": "Aperta um botão de painel do cliente (o mesmo efeito do toque na tela), pelo id que veio de "
                       "mapa_buscar. Fechadura e alarme: confirme com a pessoa antes e só então chame com "
                       "confirmado=true. Portão e porta com pedido claro: chame direto.",
        "input_schema": _obj({"id": {"type": "string"}, "confirmado": {"type": "boolean"}}, ["id", "confirmado"]),
        "strict": True,
    },
    {
        "name": "servico_chamar",
        "description": "Chama um serviço do Home Assistant numa entidade que existe no mapa, quando não há ferramenta "
                       "do Assist nem botão de painel para o pedido. Domínios: media_player (volume_up, volume_set, "
                       "select_source, media_play_pause...), remote, androidtv (adb_command: teclas, abrir app ou link "
                       "do YouTube/Netflix/Spotify), light, switch, climate, cover, fan, script, scene, button, input_*, "
                       "select, number. dados_json: os dados extras em JSON (ex.: '{\"volume_level\": 0.4}') ou '{}'. "
                       "Fechadura e alarme: confirme antes e use confirmado=true. Portão e porta com pedido claro: "
                       "chame direto.",
        "input_schema": _obj({
            "dominio": {"type": "string"}, "servico": {"type": "string"},
            "entity_id": {"type": "string", "description": "Entidade alvo (ex.: media_player.tv_sala)."},
            "dados_json": {"type": "string"}, "confirmado": {"type": "boolean"},
        }, ["dominio", "servico", "entity_id", "dados_json", "confirmado"]),
        "strict": True,
    },
    {
        "name": "acoes_executar",
        "description": "Executa em ordem vários passos de um pedido composto ('liga o painel, põe no YouTube em volume "
                       "médio e deixa só os LEDs'). Cada passo: atalho_id (botão do painel, de mapa_buscar) OU "
                       "dominio + servico + entity_id + dados_json (mesmas regras do servico_chamar). Para uma pausa, "
                       "dominio='esperar' e dados_json='{\"segundos\": 5}'. Aparelho desligado na tomada: ponha "
                       "primeiro o passo que liga a tomada; o Walter espera o aparelho voltar e reconecta a integração "
                       "sozinho (pode levar até 2 minutos, em segundo plano). Fechadura e alarme: confirme "
                       "antes e use confirmado=true. Portão e porta com pedido claro: chame direto. Use os campos que não se aplicam como string vazia.",
        "input_schema": _obj({
            "passos": {"type": "array", "items": _obj({
                "atalho_id": {"type": "string"}, "dominio": {"type": "string"}, "servico": {"type": "string"},
                "entity_id": {"type": "string"}, "dados_json": {"type": "string"},
            }, ["atalho_id", "dominio", "servico", "entity_id", "dados_json"])},
            "confirmado": {"type": "boolean"},
        }, ["passos", "confirmado"]),
        "strict": True,
    },
    {
        "name": "voz_cadastrar",
        "description": "Começa o cadastro da voz de quem está falando, para o Walter reconhecer a pessoa (pede o "
                       "consentimento e depois algumas frases; o código conduz). Só se a pessoa pedir ou topar quando "
                       "você oferecer. Repita para a pessoa, palavra por palavra, o texto que voltar.",
        "input_schema": _obj({}, []),
        "strict": True,
    },
    {
        "name": "cena_gravar",
        "description": "Grava a última sequência de acoes_executar desta conversa como uma cena (script do Home "
                       "Assistant 'Walter · <nome>', com rótulo Walter e exposto ao Assist), para repetir depois "
                       "('Walter, <nome>'). Só quando a pessoa mandar criar ou gravar a cena com todas as letras; nunca "
                       "ofereça. confirmado=true só com esse comando dela.",
        "input_schema": _obj({"nome": {"type": "string"}, "confirmado": {"type": "boolean"}}, ["nome", "confirmado"]),
        "strict": True,
    },
    {
        "name": "luz_do_comodo_marcar",
        "description": "Ensina que um aparelho é luz de um cômodo, para 'acende as luzes do <cômodo>' passar a "
                       "pegá-lo: grava o cômodo dele no Home Assistant e, se for interruptor, passa a mostrá-lo como "
                       "luz. Só quando a pessoa mandar com todas as letras ('o lustre faz parte das luzes do "
                       "administrativo', 'esse também é luz daqui'). Ache o entity_id com mapa_buscar; se houver "
                       "mais de um candidato, pergunte qual. Só luz ou interruptor; nunca portão, porta, fechadura, "
                       "alarme nem tomada de aparelho.",
        "input_schema": _obj({"entity_id": {"type": "string"}, "comodo": {"type": "string"}}, ["entity_id", "comodo"]),
        # sem "strict": com mais uma ferramenta estrita a Anthropic recusa TODO pedido ("compiled grammar is too
        # large", 12/12 13h18). O teto de estritas está no teste test_teto_de_ferramentas_estritas.
    },
    {
        "name": "cena_incluir",
        "description": "Inclui um aparelho numa cena ou rotina que já existe (script do Home Assistant), para ela passar "
                       "a ligar ou desligar esse aparelho também. Use quando a pessoa mandar: 'quando eu fechar a loja, "
                       "desliga o backlight junto', 'põe o abajur na cena cinema'. Ache o script e o aparelho com "
                       "mapa_buscar; se houver mais de um candidato, pergunte qual. acao: ligar ou desligar. Nunca "
                       "portão, porta, fechadura nem alarme. Não use memoria_lembrar para isso: a cena muda de verdade.",
        "input_schema": _obj({"script": {"type": "string", "description": "entity_id do script (script.xxx)."},
                              "entity_id": {"type": "string"},
                              "acao": {"type": "string", "enum": ["ligar", "desligar"]}},
                             ["script", "entity_id", "acao"]),
        # sem "strict": teto de ferramentas estritas (ver luz_do_comodo_marcar)
    },
    {
        "name": "automacao_responder",
        "description": "Resposta da pessoa a uma sugestão de automação [id] do contexto ('Quer que eu faça isso "
                       "sozinho?'). sim cria a automação no Home Assistant (só com o sim de um administrador); nao "
                       "nunca mais sugere; depois sugere de novo em uma semana.",
        "input_schema": _obj({"id": {"type": "integer"}, "resposta": {"type": "string", "enum": ["sim", "nao", "depois"]}},
                             ["id", "resposta"]),
        "strict": True,
    },
    {
        "name": "depois_executar",
        "description": "Faz algo daqui a pouco, sozinho: 'fecha o portão em 20 segundos', 'desliga a TV daqui a 10 "
                       "minutos'. segundos: de 1 a 3600. passos: como no acoes_executar (script: dominio='script', "
                       "servico='turn_on', entity_id='script.nome'). O que é para agora você faz agora, com a ferramenta "
                       "de sempre; aqui vai só a parte que fica para depois. Não serve para abrir portão, porta, "
                       "fechadura nem desarmar alarme: abrir é só na hora, com a pessoa pedindo. Depois de agendar, "
                       "diga em uma frase curta o que vai acontecer e em quanto tempo.",
        "input_schema": _obj({
            "segundos": {"type": "integer"},
            "passos": {"type": "array", "items": _obj({
                "atalho_id": {"type": "string"}, "dominio": {"type": "string"}, "servico": {"type": "string"},
                "entity_id": {"type": "string"}, "dados_json": {"type": "string"},
            }, ["atalho_id", "dominio", "servico", "entity_id", "dados_json"])},
        }, ["segundos", "passos"]),
        "strict": True,
    },
]

NOMES = {d["name"] for d in DEFINICOES}
MAX_DEPOIS_S = 3600
_SENSIVEL = re.compile(SENSIVEIS_NOMES.pattern + "|" + PORTA.pattern)
_LUGAR_INTEIRO = re.compile(r"(?<![a-z])(loja|tudo)(?![a-z])")
_ABRE = re.compile(r"open|unlock|disarm|abr|destranc|destrav|desarm|liber")
_FECHA = re.compile(r"close|(?<!un)lock|(?<!dis)arm|turn_off|fech|tranc|deslig")
_ABRE_OU_LIGA = re.compile(_ABRE.pattern + r"|turn_on|toggle|press|position")
_BOTAO_DE_FECHAR = re.compile(r"(?<![a-z])fechar?(?![a-z])")  # botão ou cena "Fechar portão": apertar não abre


# começo dos resultados que significam "nada foi feito" (não contam como ação no pedido)
PEDE_CONFIRMACAO = "Precisa de confirmação"  # o cérebro lê esse começo: o sim seguinte vale para o mesmo alvo
NAO_EXECUTOU = (PEDE_CONFIRMACAO, "Tudo bem, não", "O mapa da casa está desligado", "Não há sequência",
                "Só administradores", "Pelos satélites", "Nada no mapa", "Nada foi feito", "Não conheço",
                "Para atualizar", "A sequência não terminou", "Ficou aguardando", "Sugestão não encontrada")

# 21/12, 17:48: "quando eu mandar desligar a diretoria, precisa desligar tudo" foi guardado como "desligar tudo, sem
# perguntar" e o Walter prometeu o que a trava do código não deixa (08/12: a fala perdeu "o ar" e a sala toda apagou).
# Lembrança que manda pular a pergunta em "tudo", no lugar inteiro, na loja, portão, porta, fechadura ou alarme não entra.
_PULA_PERGUNTA = re.compile(r"\bsem (?:precisar )?(?:de )?(?:me |te )?(?:pedir )?(?:pergunt|confirm)\w*"
                            r"|\bnao (?:precisa|precisar) (?:de )?(?:me |te )?(?:pedir )?(?:pergunt|confirm)\w*"
                            r"|\bnunca (?:me |te )?pergunt\w*|\bdireto\b")
# "loja" e "porta" só com verbo de abrir, fechar ou desligar: "ligar o ar da loja sem perguntar a temperatura" fica
_LUGAR_OU_SENSIVEL = re.compile(SENSIVEIS_NOMES.pattern + r"|\btudo\b|\binteir[oa]\b"
                                r"|\b(?:deslig|apag|fech|abr)\w*\b.*\b(?:loja|portas?)\b"
                                r"|\b(?:loja|portas?)\b.*\b(?:deslig|apag|fech|abr)\w*")
NAO_PULA_PERGUNTA = ("Nada foi feito: não guardei. Pular a pergunta em \"tudo\", na loja, portão, porta, fechadura ou "
                     "alarme vai contra a trava de segurança: a fala às vezes chega sem uma palavra. Diga à pessoa, em uma "
                     "frase curta, que é só falar \"tudo\" no pedido (por exemplo \"desliga tudo da diretoria\") que ele "
                     "faz direto, e não prometa fazer sem perguntar.")

SEM_PESSOA = ("Não sei quem está falando. Pergunte o nome (pessoa_identificar) ou guarde com escopo casa, se for "
              "algo de todos.")


class Ferramentas:
    def __init__(self, banco: Banco, compras: ListaCompras, persona: str = "walter", clima: Clima | None = None,
                 mapa: MapaCasa | None = None, cenas_pela_voz: bool = False) -> None:
        self.banco = banco
        self.compras = compras
        self.persona = persona
        self.clima = clima or Clima(compras.ha)
        self.mapa = mapa  # None = mapa da casa desligado nesta casa
        self.acoes = Acoes(mapa) if mapa is not None else None
        self.cenas_pela_voz = cenas_pela_voz  # satélite (sem usuário do HA) pode gravar cena
        self.voz: Voz | None = None  # reconhecimento de voz (1.8.0); None = desligado
        self._depois: set[asyncio.Task[None]] = set()  # o que está marcado para daqui a pouco (1.16.7)
        # de cada marcado: de onde veio o pedido, o que é, e se já começou; para o "para" (22/12)
        self._marcados: dict[asyncio.Task[None], tuple[str, list[str], asyncio.Event]] = {}

    async def executar(self, nome: str, args: dict[str, Any], quem: Quem | None = None) -> tuple[str, bool]:
        """Devolve (conteúdo para o tool_result, é_erro). `quem` é atualizado quando a pessoa se identifica."""
        try:
            r = await self._executar(nome, args, quem if quem is not None else Quem())
            log.info("Ferramenta %s %s -> %s", nome, _curto(args, 400), _curto(r, 200))
            return r, False
        except (HAErro, ValueError) as e:
            log.warning("Ferramenta %s %s falhou: %s", nome, _curto(args, 400), e)
            return str(e), True
        except Exception as e:  # noqa: BLE001 - erro inesperado volta para o modelo, não derruba a conversa
            log.exception("Erro inesperado na ferramenta %s", nome)
            return f"Erro interno: {type(e).__name__}", True

    def _identidade(self, quem: Quem, motivo: str) -> str | None:
        """Portão, porta, fechadura e alarme: só com a identidade confirmada, se a casa exigir (1.8.0)."""
        if self.voz is None or motivo == LUGAR_INTEIRO:  # 22/12: abrir e fechar a loja confere a frase, não a pessoa
            return None
        return self.voz.bloqueio(quem.voz, bool(quem.ha_user_id), motivo)

    def _pessoa_do_escopo(self, escopo: str, quem: Quem) -> int | None:
        if escopo != "pessoa":
            return None
        if quem.pessoa_id is None:
            raise ValueError(SEM_PESSOA)
        return quem.pessoa_id

    async def _executar(self, nome: str, a: dict[str, Any], quem: Quem) -> str:
        if nome == "voz_cadastrar":
            if self.voz is None:
                return "O reconhecimento de voz está desligado nesta casa. Dá para ligar nas opções do add-on PureHome."
            return self.voz.iniciar(quem.voz, quem.pessoa_id, ha_user=bool(quem.ha_user_id))
        if nome == "memoria_lembrar":
            t = normalizar(str(a.get("texto", "")))
            if _PULA_PERGUNTA.search(t) and _LUGAR_OU_SENSIVEL.search(t):
                log.info("Walter: lembrança que pula a pergunta em algo sensível não foi guardada.")
                return NAO_PULA_PERGUNTA
            pid = self._pessoa_do_escopo(str(a.get("escopo", "casa")), quem)
            m = self.banco.lembrar(str(a.get("texto", "")), str(a.get("categoria", "fato")), pid)
            quem.ultima_lembranca = m.id
            return f"Guardado como [{m.id}]" + (" na memória da pessoa." if pid else " na memória da casa.")
        if nome == "memoria_buscar":
            escopo = str(a.get("escopo", "todos"))
            if escopo == "pessoa" and quem.pessoa_id is None:
                raise ValueError(SEM_PESSOA)
            achados = self.banco.buscar(str(a.get("consulta", "")), pessoa_id=quem.pessoa_id,
                                        escopo={"todos": "visivel"}.get(escopo, escopo))
            if not achados:
                return "Nada encontrado na memória."
            return "\n".join(f"[{m.id}] ({m.categoria}, {'pessoa' if m.pessoa_id else 'casa'}) {m.texto}"
                             for m in achados)
        if nome == "memoria_esquecer":
            ids = [int(i) for i in a.get("ids") or []]
            n = self.banco.esquecer(ids, quem.pessoa_id)
            return f"{n} lembrança(s) apagada(s)." if n else "Nenhuma lembrança com esses números que esta pessoa possa apagar."
        if nome == "pessoa_identificar":
            p = self.banco.pessoa_por_nome(str(a.get("nome", "")))
            if p is None:
                return ("Não conheço ninguém com esse nome. Se for alguém novo, ofereça se conhecerem "
                        "(conhecer_iniciar com modo nova_pessoa, ou primeira_vez se não houver ninguém cadastrado).")
            quem.pessoa_id = p.id
            if quem.ha_user_id and not p.ha_user_id:
                self.banco.vincular_ha_user(p.id, quem.ha_user_id)
            return f"Quem está falando agora: {p.nome} (chame de {p.chamar})."
        if nome == "conhecer_iniciar":
            modo = str(a.get("modo", "primeira_vez"))
            modo = modo if modo in MODOS else "primeira_vez"
            if modo == "de_novo" and quem.pessoa_id is None:
                return "Para atualizar, primeiro pergunte o nome da pessoa e use pessoa_identificar."
            quem.modo_conhecer = modo
            p = PERSONAS.get(self.persona, PERSONAS["walter"])
            return roteiro(modo, p.nome, p.genero, self.banco.pessoa(quem.pessoa_id))
        if nome == "conhecer_salvar":
            return self._conhecer_salvar(a, quem)
        if nome == "compras_adicionar":
            novos = await self.compras.adicionar([str(i) for i in a.get("itens") or []])
            return json.dumps({"adicionados": novos, "ja_estavam": [i for i in a.get("itens") or [] if i not in novos]},
                              ensure_ascii=False)
        if nome == "compras_remover":
            removidos, faltando = await self.compras.remover([str(i) for i in a.get("itens") or []])
            return json.dumps({"removidos": removidos, "nao_encontrados": faltando}, ensure_ascii=False)
        if nome == "compras_ler":
            itens = await self.compras.ler()
            return json.dumps({"itens": itens}, ensure_ascii=False) if itens else "A lista de compras está vazia."
        if nome == "tempo_previsao":
            try:
                return json.dumps(await self.clima.prever(str(a.get("quando", "hoje"))), ensure_ascii=False)
            except SemPrevisao as e:
                return str(e)  # resposta normal: o modelo explica que falta o Met.no
            except HAErro as e:
                if "Entidade de clima" in str(e):
                    raise
                log.warning("Previsão do tempo falhou: %s", e)
                raise HAErro("O Home Assistant não respondeu agora. Diga que não conseguiu ver a previsão neste momento "
                             "e peça para tentar de novo em alguns segundos.") from e
        if nome == "luzes_comodo":
            if self.mapa is None:
                return "O mapa da casa está desligado nesta casa (opção do add-on). Use só as ferramentas do Assist."
            await self.mapa.atualizar()
            luzes = self.mapa.luzes(str(a.get("comodo", "")))
            await self._estados_agora(luzes)
            return json.dumps(luzes, ensure_ascii=False)
        if nome in ("atalho_executar", "servico_chamar") and self._abre_video_ou_app(nome, a):
            # abrir vídeo ou app só pelo executor: põe o pacote, passa dos diálogos e confere se está tocando
            log.info("Walter: %s abre vídeo/app; indo pelo executor (pacote, diálogos e conferência).", nome)
            return await self._acoes_executar({"passos": self._brutos(nome, a), "confirmado": a.get("confirmado", False)}, quem)
        if nome in ("mapa_buscar", "atalho_executar", "servico_chamar"):
            return await self._mapa(nome, a, quem)
        if nome == "acoes_executar":
            return await self._acoes_executar(a, quem)
        if nome == "depois_executar":
            return await self._depois_executar(a, quem)
        if nome == "cena_gravar":
            return await self._cena_gravar(a, quem)
        if nome == "luz_do_comodo_marcar":
            return await self._luz_do_comodo(a, quem)
        if nome == "cena_incluir":
            return await self._cena_incluir(a, quem)
        if nome == "automacao_responder":
            return await self._automacao_responder(a, quem)
        raise ValueError(f"Ferramenta desconhecida: {nome}")

    async def _mapa(self, nome: str, a: dict[str, Any], quem: Quem | None = None) -> str:
        if self.mapa is None:
            return "O mapa da casa está desligado nesta casa (opção do add-on). Use só as ferramentas do Assist."
        await self.mapa.atualizar()
        if nome == "mapa_buscar":
            achados = self.mapa.buscar(str(a.get("texto", "")))
            if not achados["atalhos"] and not achados["entidades"]:
                return "Nada no mapa com essas palavras. Tente outras palavras ou pergunte à pessoa qual aparelho é."
            return json.dumps(achados, ensure_ascii=False)
        if nome == "atalho_executar":
            atalho = self.mapa.mapa.atalhos.get(str(a.get("id", "")))
            if atalho is None:
                raise ValueError("Atalho não encontrado. Use mapa_buscar para achar o id certo.")
            dominio, servico, dados = atalho.dominio, atalho.servico, dict(atalho.dados)
            rotulo, botao = f"o botão '{atalho.nome}'", atalho.nome
            livre = False
        else:
            dominio, servico = str(a.get("dominio", "")).strip(), str(a.get("servico", "")).strip()
            try:
                dados = json.loads(str(a.get("dados_json") or "{}"))
            except ValueError as e:
                raise ValueError("dados_json não é um JSON válido.") from e
            if not isinstance(dados, dict):
                raise ValueError("dados_json precisa ser um objeto JSON.")
            if str(a.get("entity_id", "")).strip():
                dados["entity_id"] = str(a["entity_id"]).strip()
            rotulo, botao, livre = f"{dominio}.{servico}", "", True
        veredito, motivo = self.mapa.checar(dominio, servico, dados, livre, self.mapa.adb_dos_paineis(), botao)
        if veredito == "negado":
            raise ValueError(motivo)
        if veredito == "confirmar" and not a.get("confirmado"):
            return (f"{PEDE_CONFIRMACAO} ({motivo}). Pergunte à pessoa se pode mesmo e, com o sim, chame de novo "
                    "com confirmado=true.")
        if veredito == "confirmar":
            barrado = self._identidade(quem or Quem(), motivo)
            if barrado:
                return barrado
        await self.mapa.ha.servico(dominio, servico, dados)
        log.info("Walter acionou %s (%s.%s)", rotulo, dominio, servico)
        return f"Feito: {rotulo} foi acionado."

    @staticmethod
    def _brutos(nome: str, a: dict[str, Any]) -> list[dict[str, Any]]:
        """Os passos do pedido no formato do acoes_executar, seja qual for a ferramenta."""
        if nome in ("atalho_executar", "servico_chamar"):
            return [{"atalho_id": str(a.get("id", "")) if nome == "atalho_executar" else "",
                     **{k: str(a.get(k, "")) for k in ("dominio", "servico", "entity_id", "dados_json")}}]
        return [p for p in a.get("passos") or [] if isinstance(p, dict)]

    def passos_do_pedido(self, nome: str, args: dict[str, Any]) -> list[tuple[str, dict[str, Any], str]]:
        """O que o pedido roda, abre ou liga, no formato que as travas do Assist já entendem (22/12): script vira
        `script__<nome>`; abrir, ligar ou apertar vira HassTurnOn; o resto, só se o mapa pede confirmação, HassTurnOff.
        Luz e TV ficam de fora. O terceiro item diz o que confirmar: "abrir" ou "fechar" (porta, portão ou lugar
        inteiro), "outro" (fechadura, alarme, parar a porta) ou "" (nada). aliases: os outros nomes (apelidos, botão)."""
        if self.acoes is None or nome not in ("atalho_executar", "servico_chamar", "acoes_executar", "depois_executar"):
            return []
        try:
            passos, _ = self.acoes.montar(self._brutos(nome, args))
        except (ValueError, TypeError):
            return []  # pedido recusado: a própria ferramenta devolve o erro, sem executar nada
        saida: list[tuple[str, dict[str, Any], str]] = []

        def confirmar(p: Passo, dados: dict[str, Any], sentido: str) -> str:
            tranca = p.dominio in SENSIVEIS_DOMINIOS or str(dados.get("entity_id", "")).split(".")[0] in SENSIVEIS_DOMINIOS
            livre = self.mapa.checar(p.dominio, p.servico, dados, False, botao=p.botao)[0] == "ok"
            return "" if livre else "outro" if tranca else sentido
        for p in passos:
            ents, largos = alvos_da_acao(p.dados)
            scripts = scripts_da_acao(p.dominio, p.servico, ents)
            for e in scripts:
                info = self.mapa.mapa.entidades.get(e)  # "Abrir loja" é o script.ligar_loja: o nome conta (22/12)
                texto = normalizar(" ".join([e, p.botao, *([info.nome, *info.apelidos] if info else ())]))
                sentido = "abrir" if _ABRE.search(texto) else "fechar" if _FECHA.search(texto) else "outro"
                saida.append((e.replace("script.", "script__", 1), {"aliases": [p.botao]} if p.botao else {},
                              confirmar(p, {"entity_id": e}, sentido)))
            abre = _ABRE_OU_LIGA.search(p.servico)
            sentido = "abrir" if abre else "fechar" if _FECHA.search(p.servico) else "outro"
            for e in ents:
                info, dominio = self.mapa.mapa.entidades.get(e), e.split(".")[0]
                texto = normalizar(f"{e} {info.nome if info else ''} {p.botao}")
                outros = [*(info.apelidos if info else ()), *([p.botao] if p.botao else ())]
                if e in scripts or dominio in ("light", "media_player", "script"):
                    continue
                botao_de_fechar = abre and _BOTAO_DE_FECHAR.search(texto) and not _ABRE.search(f"{p.servico} {texto}")
                qual = confirmar(p, {"entity_id": e}, "fechar" if botao_de_fechar else sentido)
                if (abre and not botao_de_fechar) or qual:
                    saida.append(("HassTurnOn" if abre and not botao_de_fechar else
                                  "HassStopMoving" if qual == "outro" else "HassTurnOff", {  # parar não é fechar
                        "name": info.nome if info else e, "entity_id": [e], "domain": [dominio],
                        "device_class": [info.classe] if info else [], **({"aliases": outros} if outros else {})}, qual))
            if largos:  # só botão de painel chega aqui: área inteira, como o "liga tudo na garagem" do Assist
                qual = confirmar(p, {"area_id": largos}, sentido)
                if abre or qual:
                    saida.append(("HassTurnOn" if abre else "HassTurnOff", {
                        "area": largos, "domain": [] if p.dominio == "homeassistant" else [p.dominio]}, qual))
        return saida

    def _abre_video_ou_app(self, nome: str, a: dict[str, Any]) -> bool:
        """'am start'/'monkey' na TV, ou botão de painel que abre o YouTube."""
        if self.mapa is None or self.acoes is None:
            return False
        if nome == "atalho_executar":
            at = self.mapa.mapa.atalhos.get(str(a.get("id", "")))
            return at is not None and self.acoes._alvo_youtube(Passo(at.dominio, at.servico, dict(at.dados),
                                                                     f"o botão '{at.nome}'")) is not None
        if (str(a.get("dominio", "")).strip(), str(a.get("servico", "")).strip()) != ("androidtv", "adb_command"):
            return False
        try:
            cmd = str(json.loads(str(a.get("dados_json") or "{}")).get("command", "")).strip()
        except (ValueError, AttributeError):
            return False
        return cmd.startswith(("am start", "monkey"))

    async def _estados_agora(self, luzes: dict[str, Any]) -> None:
        """O mapa guarda o estado de até 10 min atrás: lê de novo cada luz antes de o Walter falar dela."""
        itens = [i for k, v in luzes.items() if isinstance(v, list) for i in v if isinstance(i, dict)]
        for item in itens[:60]:
            try:
                st = await self.mapa.ha.estado(item["entity_id"])
            except HAErro:
                item["estado"] = "não consegui ler agora"
                continue
            item["estado"] = (st or {}).get("state", "não existe mais")

    async def _acoes_executar(self, a: dict[str, Any], quem: Quem) -> str:
        if self.mapa is None or self.acoes is None:
            return "O mapa da casa está desligado nesta casa (opção do add-on). Use só as ferramentas do Assist."
        await self.mapa.atualizar()
        passos, confirmar = self.acoes.montar([p for p in a.get("passos") or [] if isinstance(p, dict)])
        if confirmar and not a.get("confirmado"):
            return (f"{PEDE_CONFIRMACAO} ({confirmar[0]}). Nada foi feito. Pergunte à pessoa se pode mesmo e, com o "
                    "sim, chame de novo com confirmado=true.")
        if confirmar:
            barrado = self._identidade(quem, confirmar[0])
            if barrado:
                return barrado
        ex = Execucao(passos)
        frase, pid = quem.pedido, quem.pessoa_id

        def ao_falhar(e: Execucao) -> None:
            if e.erro:
                self.banco.registrar_falha("acao_parou", frase, Acoes.relatorio(e), "acoes_executar", pid)
            if e.falhas:
                self.banco.registrar_falha("conferencia_negativa", frase, "; ".join(e.falhas), "acoes_executar", pid)
        ex.ao_falhar = ao_falhar
        orientacao = await self.acoes.sem_quem_ligue(ex)
        if orientacao:
            return orientacao
        quem.ultima_sequencia = ex
        if await self.acoes.precisa_segundo_plano(ex):
            self.acoes.em_segundo_plano(ex)
            return (f"Começou ({len(passos)} passos), mas ainda NÃO terminou: o add-on segue sozinho (liga o aparelho se "
                    "precisar, abre o vídeo, passa da tela de perfil e confere se começou a tocar) e avisa no Home "
                    "Assistant se falhar. Diga só que está ligando ou abrindo e que vai seguir sozinho. Não diga "
                    "'pronto' nem 'feito', não prometa que o vídeo vai tocar e não peça para conferir na tela.")
        await self.acoes.executar(ex)
        if ex.erro or ex.falhas:
            return (f"{self.acoes.relatorio(ex)} Diga à pessoa o que não deu certo, sem termos técnicos; não diga que "
                    "está tudo pronto.")
        return f"Feito: {len(passos)} passos." + (f" Conferido: {'; '.join(ex.confirmados)}." if ex.confirmados else "")

    async def _depois_executar(self, a: dict[str, Any], quem: Quem) -> str:
        """1.16.7. Bruno (08/12): "abrir o portão e em 20 segundos fechar". Abrir portão/porta com atraso não entra:
        nada abre sem a pessoa pedindo na hora.
        shortcut: fica só na memória, some se o add-on reiniciar; passar para o banco se virar hora marcada."""
        if self.mapa is None or self.acoes is None:
            return "O mapa da casa está desligado nesta casa (opção do add-on); não dá para marcar para depois."
        try:
            seg = int(a.get("segundos") or 0)
        except (TypeError, ValueError):
            seg = 0
        if not 1 <= seg <= MAX_DEPOIS_S:
            return f"Nada foi marcado: o tempo precisa ser de 1 a {MAX_DEPOIS_S} segundos. Explique isso em uma frase."
        await self.mapa.atualizar()
        passos, confirmar = self.acoes.montar([p for p in a.get("passos") or [] if isinstance(p, dict)])
        for p in passos:
            entidades = [self.mapa.mapa.entidades.get(e) for e in p.entidades]
            texto = normalizar(" ".join([p.servico, p.rotulo, *p.entidades, *(e.nome for e in entidades if e)]))
            sensivel = p.dominio in SENSIVEIS_DOMINIOS or any(
                e_porta(i, e.classe if e else "", *([e.nome, *e.apelidos] if e else ()), p.botao)
                for i, e in zip(p.entidades, entidades)) or (not entidades and bool(_SENSIVEL.search(texto)))
            if sensivel and (_ABRE.search(texto) or not _FECHA.search(texto)):
                return ("Nada foi marcado: abrir portão, porta, fechadura ou desarmar alarme com atraso não é permitido; "
                        "abrir é só na hora, com a pessoa pedindo. Explique isso em uma frase curta.")
        if confirmar:
            barrado = self._identidade(quem, confirmar[0])
            if barrado:
                return barrado
        ex = Execucao(passos)
        frase, pid = quem.pedido, quem.pessoa_id

        comecou = asyncio.Event()

        async def rodar() -> None:
            await asyncio.sleep(seg)
            comecou.set()  # daqui em diante o "para" não corta no meio
            log.info("Depois: passaram %d s; executando %s", seg, ", ".join(p.rotulo for p in passos))
            await self.acoes.executar(ex)
            if ex.erro or ex.falhas:
                log.warning("Depois: não deu certo: %s", Acoes.relatorio(ex))
                self.banco.registrar_falha("acao_parou", frase, Acoes.relatorio(ex), "depois_executar", pid)
        t = asyncio.create_task(rodar())
        self._depois.add(t)
        t.add_done_callback(self._depois.discard)
        # o "para" fala isto em voz alta: o nome do aparelho, nunca "cover.close_cover"
        nomes = self.mapa.mapa.entidades
        self._marcados[t] = (quem.origem, [r for p in passos if p.dominio != "esperar" for r in (
            [p.rotulo] if p.botao else [nomes[e].nome if e in nomes else "uma ação sem nome"
                                        for e in p.entidades or [p.rotulo]])], comecou)
        t.add_done_callback(lambda feito: self._marcados.pop(feito, None))
        log.info("Depois: marcado para daqui a %d s: %s", seg, ", ".join(p.rotulo for p in passos))
        return (f"Marcado: daqui a {seg} segundos o Walter executa sozinho ({len(passos)} passo(s)). Ainda NÃO foi feito: "
                "diga em uma frase curta o que vai acontecer e em quanto tempo.")

    def cancelar_marcados(self, origem: str) -> tuple[list[str], list[str]]:
        """Desmarca o que este aparelho (ou conversa) deixou para depois e ainda não começou. Devolve (o que cancelou, o
        que já tinha começado e segue) (22/12)."""
        cancelou: list[str] = []
        andando: list[str] = []
        for t, (de, oque, comecou) in list(self._marcados.items()):
            if origem and de == origem:
                if comecou.is_set():
                    andando += oque
                elif t.cancel():
                    del self._marcados[t]
                    cancelou += oque
        return list(dict.fromkeys(cancelou)), list(dict.fromkeys(andando))

    async def _cena_gravar(self, a: dict[str, Any], quem: Quem) -> str:
        if self.acoes is None:
            return "O mapa da casa está desligado nesta casa; não dá para gravar cenas."
        ex = quem.ultima_sequencia
        if not isinstance(ex, Execucao) or not ex.passos:
            return "Não há sequência nesta conversa para gravar. Execute o pedido primeiro (acoes_executar)."
        if not a.get("confirmado"):
            return "Tudo bem, não gravei. Não insista."
        if quem.ha_user_id and not quem.ha_admin:
            return "Só administradores do Home Assistant podem gravar cenas. Explique isso em uma frase."
        if not quem.ha_user_id and not self.cenas_pela_voz:
            return ("Pelos satélites de voz a gravação de cenas está desligada (opção 'Gravar cenas pelos satélites' "
                    "do add-on). Um administrador pode pedir pelo app ou painel do Home Assistant.")
        if ex.terminou and ex.erro:
            return f"A sequência não terminou ({ex.erro}); não gravei. Peça para tentar de novo depois."
        entidade = await self.acoes.gravar(str(a.get("nome", "")), ex)
        nome = " ".join(str(a.get("nome", "")).split())
        self.banco.lembrar(f"Cena '{nome}' gravada por voz ({entidade}).", "mudanca", None)
        return f"Cena gravada: {entidade}. Diga que da próxima vez é só pedir '{nome}'."

    async def _luz_do_comodo(self, a: dict[str, Any], quem: Quem) -> str:
        """"O lustre também é luz do administrativo" (12/12): cômodo certo e tipo luz, direto no cadastro do Home
        Assistant, para todo caminho (rápido, scripts, luzes_comodo) enxergar igual. Mesma permissão das cenas."""
        if self.mapa is None or self.mapa.ws_factory is None:
            return "O mapa da casa está desligado nesta casa; não dá para mudar o cadastro."
        if not self.pode_gravar(quem):
            return "Só um administrador do Home Assistant pode mudar o cadastro da casa. Explique isso em uma frase."
        eid = str(a.get("entity_id", ""))
        e = self.mapa.mapa.entidades.get(eid)
        if e is None:
            return "Não achei esse aparelho. Procure o entity_id com mapa_buscar."
        if eid.split(".")[0] not in ("light", "switch") or protegida(e) or _SENSIVEL.search(normalizar(f"{e.nome} {eid}")):
            return "Esse aparelho não pode virar luz de cômodo: só luz ou interruptor de luz. Não insista."
        texto = normalizar(f"{e.nome} {eid} {e.aparelho}")
        # tomada só vira luz se o nome disser que é luz ("Backlight Tomada", "Tomada do abajur"): 12/12
        if eid.startswith("switch.") and re.search(r"tomada|socket|plug|outlet", texto) and not (
                e.led or re.search(r"backlight|abajur|luminaria|lustre|spot|arandela|pendente|\bluz(es)?\b|lampada", texto)):
            return ("Isso é uma tomada: se virar luz, 'apaga as luzes' desliga o que estiver ligado nela. Não mudei. "
                    "Explique e pare.")
        alvo = normalizar(str(a.get("comodo", "")))
        async with self.mapa.ws_factory() as ws:
            areas = {normalizar(str(x.get("name") or "")): x for x in await ws.call("config/area_registry/list")}
            area = areas.get(alvo)
            if area is None:
                return f"Não existe o cômodo '{a.get('comodo')}'. Cômodos: {', '.join(self.mapa.mapa.areas)}."
            if normalizar(e.area) != alvo:
                await _gravar_comodo(ws, eid, area["area_id"])
        if eid.startswith("switch."):
            entrada = await self.mapa.ha.mostrar_como_luz(eid)
            # a luz criada herda o cômodo do APARELHO, não o do interruptor: sem isto ela nasce sem cômodo e "as luzes
            # da loja" não a pegam (12/12, backlight). A luz nova é a entidade da entrada que acabou de ser criada.
            if entrada:
                async with self.mapa.ws_factory() as ws:
                    for r in await ws.call("config/entity_registry/list") or []:
                        if r.get("config_entry_id") == entrada and r.get("area_id") != area["area_id"]:
                            await _gravar_comodo(ws, r["entity_id"], area["area_id"])
        await self.mapa.atualizar(forcar=True)
        self.banco.lembrar(f"{e.nome} é luz do cômodo {area['name']} (marcado por voz).", "mudanca", None)
        log.info("Walter marcou %s como luz do cômodo %s.", eid, area["name"])
        return f"Feito: {e.nome} agora é luz do cômodo {area['name']}. Confirme em uma frase curta."

    async def _cena_incluir(self, a: dict[str, Any], quem: Quem) -> str:
        """"Quando eu fechar a loja, desliga o backlight junto" (14/12): o Walter só anotava na memória e o script
        "Fechar loja" (botão do painel, caminho rápido) continuava sem o backlight. Agora o passo entra no script."""
        if self.mapa is None:
            return "O mapa da casa está desligado nesta casa; não dá para mudar cenas."
        if not self.pode_gravar(quem):
            return "Só um administrador do Home Assistant pode mudar cenas. Explique isso em uma frase."
        sid, eid = str(a.get("script", "")).strip(), str(a.get("entity_id", "")).strip()
        ligar = str(a.get("acao", "")) == "ligar"
        if not sid.startswith("script."):
            return "Isso não é uma cena (script.xxx). Procure o script com mapa_buscar."
        e = self.mapa.mapa.entidades.get(eid)
        if e is None:
            return "Não achei esse aparelho. Procure o entity_id com mapa_buscar."
        dominio = eid.split(".")[0]
        if (dominio not in ("light", "switch", "fan", "media_player", "climate") or protegida(e)
                or dominio in SENSIVEIS_DOMINIOS or _SENSIVEL.search(normalizar(f"{e.nome} {eid}"))):
            return "Esse aparelho não pode entrar numa cena por voz (só luz, tomada, TV, som, ventilador ou ar). Não insista."
        estado = await self.mapa.ha.estado(sid)
        oid = str(((estado or {}).get("attributes") or {}).get("id") or sid.split(".", 1)[1])
        config = await self.mapa.ha.ler_script(oid)
        if not isinstance(config, dict) or not isinstance(config.get("sequence"), list):
            return "Essa cena não pode ser mudada por aqui (não foi criada pela interface do Home Assistant). Explique."
        nome = str(config.get("alias") or oid)
        if eid in json.dumps(config["sequence"]):
            return f"{e.nome} já faz parte da cena {nome}. Diga isso em uma frase; não mudei nada."
        pasta = data_dir() / "cenas_antes"  # backup: a versão anterior do script, para voltar se precisar
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / f"{oid}-{int(time.time())}.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        config["sequence"].append({"action": f"homeassistant.turn_{'on' if ligar else 'off'}",
                                   "target": {"entity_id": eid}, "continue_on_error": True})
        await self.mapa.ha.salvar_script(oid, config)
        self.banco.lembrar(f"A cena {nome} também {'liga' if ligar else 'desliga'} {e.nome} (incluído por voz).",
                           "mudanca", None)
        await self.mapa.atualizar(forcar=True)
        log.info("Walter incluiu %s (%s) no script %s.", eid, "ligar" if ligar else "desligar", oid)
        return (f"Feito: a cena {nome} agora também {'liga' if ligar else 'desliga'} {e.nome}. Confirme em uma frase "
                "curta; não faça a cena agora.")

    def pode_gravar(self, quem: Quem) -> bool:
        """Administrador do HA pelo app, ou satélite de voz com a opção 'Gravar cenas pelos satélites' ligada."""
        return self.mapa is not None and (quem.ha_admin if quem.ha_user_id else self.cenas_pela_voz)

    def passos_seguros(self, passos: list[dict[str, Any]]) -> bool:
        """Passos que podem rodar sozinhos numa automação: nada de portão, porta, fechadura, alarme ou sistema."""
        if self.mapa is None or not passos:
            return False
        for p in passos:
            if "delay" in p:
                continue
            d = desfazer_passo(p)
            if d is None or self.mapa.checar(*d, False, self.mapa.adb_dos_paineis())[0] != "ok":
                return False
            # o mapa não pega luz da porta nem script de "tudo" ou das luzes da loja: rotina nunca mexe neles (12/12)
            alvo = normalizar(str(d[2].get("entity_id") or ""))
            if _SENSIVEL.search(alvo) or (d[0] == "script" and _LUGAR_INTEIRO.search(alvo)):
                return False
        return True

    def passos_da_ferramenta(self, nome: str, a: dict[str, Any], quem: Quem) -> list[dict[str, Any]] | None:
        """O que uma ferramenta própria que deu certo fez, em formato de ação do HA (para os hábitos)."""
        if nome == "acoes_executar" and isinstance(quem.ultima_sequencia, Execucao):
            return [passo(p.dominio, p.servico, p.dados) for p in quem.ultima_sequencia.passos]
        if nome == "atalho_executar" and self.mapa is not None:
            at = self.mapa.mapa.atalhos.get(str(a.get("id", "")))
            return [passo(at.dominio, at.servico, dict(at.dados))] if at else None
        if nome == "servico_chamar":
            try:
                dados = json.loads(str(a.get("dados_json") or "{}"))
            except ValueError:
                return None
            if not isinstance(dados, dict):
                return None
            if str(a.get("entity_id", "")).strip():
                dados["entity_id"] = str(a["entity_id"]).strip()
            return [passo(str(a.get("dominio", "")).strip(), str(a.get("servico", "")).strip(), dados)]
        return None

    async def _automacao_responder(self, a: dict[str, Any], quem: Quem) -> str:
        sid = int(a.get("id") or 0)
        s = self.banco.sugestao(sid)
        if s is None or s[7] not in ("oferecida", "aguardando_admin"):
            return "Sugestão não encontrada ou já respondida. Não fale dela."
        resposta = str(a.get("resposta", ""))
        if resposta == "nao":
            self.banco.marcar_sugestao(sid, "recusada")
            return "Tudo bem, não vou sugerir isso de novo. Confirme em poucas palavras."
        if resposta != "sim":
            self.banco.marcar_sugestao(sid, "depois")
            return "Tudo bem, não agora: ofereço de novo daqui a uma semana. Confirme em poucas palavras."
        if not self.pode_gravar(quem):
            self.banco.marcar_sugestao(sid, "aguardando_admin")
            return ("Ficou aguardando um administrador: só um administrador do Home Assistant, pelo app ou painel, pode "
                    "criar automações. Diga isso em uma frase; nada foi criado ainda.")
        assert self.mapa is not None
        passos = json.loads(s[4])
        if not self.passos_seguros(passos):
            self.banco.marcar_sugestao(sid, "recusada")
            return ("Nada foi feito: essa rotina mexe em portão, porta, fechadura ou alarme, e isso nunca vira automação "
                    "sozinha. Explique em uma frase.")
        pessoa = self.banco.pessoa(quem.pessoa_id)
        cfg = automacao(s, pessoa.nome if pessoa else quem.ha_user_nome)
        await self.mapa.ha.salvar_automacao(cfg["id"], cfg)
        self.banco.marcar_sugestao(sid, "aceita", f"automation.{cfg['id']}")
        log.info("Walter criou a automação %s (sugestão %d).", cfg["id"], sid)
        return f"Feito: automação criada ({cfg['alias']}). Confirme em uma frase, dizendo o horário."

    def _conhecer_salvar(self, a: dict[str, Any], quem: Quem) -> str:
        modo, quem.modo_conhecer = quem.modo_conhecer, None
        nome = " ".join(str(a.get("nome", "")).split())
        if not a.get("confirmado"):
            alvo = self.banco.pessoa_por_nome(nome) if nome else self.banco.pessoa(quem.pessoa_id)
            self.banco.registrar_consentimento(alvo.id if alvo else None, "conhecer", PERGUNTA_GUARDAR, False)
            return "Tudo bem, não guardei nada. Não insista; diga que pode ser outra hora."
        if modo == "de_novo" and not nome:
            atual = self.banco.pessoa(quem.pessoa_id)
            nome = atual.nome if atual else ""
        if not nome:
            raise ValueError("Falta o nome da pessoa. Pergunte como ela se chama antes de salvar.")
        pessoa = self.banco.salvar_pessoa(nome, str(a.get("como_chamar", "")), quem.ha_user_id)
        if quem.ha_user_id and pessoa.ha_user_id != quem.ha_user_id:
            self.banco.vincular_ha_user(pessoa.id, quem.ha_user_id)
        quem.pessoa_id = pessoa.id
        self.banco.registrar_consentimento(pessoa.id, "conhecer", PERGUNTA_GUARDAR, True)
        guardados = 0
        for item in a.get("itens") or []:
            texto = str(item.get("texto", "")).strip()
            if texto:
                pid = pessoa.id if item.get("escopo") == "pessoa" else None
                self.banco.lembrar(texto, str(item.get("categoria", "fato")), pid)
                guardados += 1
        self.banco.marcar_conhecer(pessoa.id, "concluido")
        fim = f"Guardado: {pessoa.nome} (chame de {pessoa.chamar}) e {guardados} lembrança(s). Agradeça em uma frase."
        if self.voz is not None and self.voz.disponivel and quem.voz.vetor is not None and \
                not self.banco.tem_voz(pessoa.id):
            fim += (" Depois, ofereça uma vez, sem insistir, aprender a voz da pessoa para reconhecê-la (\"Quer que eu "
                    "aprenda a sua voz, para te reconhecer quando falar comigo?\"); se ela topar, chame voz_cadastrar.")
        return fim
