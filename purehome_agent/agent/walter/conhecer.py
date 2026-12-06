"""Roteiro do primeiro contato ("Conhecer a casa") e textos de contexto sobre quem está falando."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .banco import Pessoa
from .voz import EstadoVoz

MODOS = ("primeira_vez", "de_novo", "nova_pessoa")
PERGUNTA_GUARDAR = "Posso guardar o que aprendi para lembrar de você?"
DIAS_SEM_INSISTIR = 7  # depois de um "agora não", só volta a oferecer depois disso

ROTEIRO = """\
Primeiro contato ({modo}) começou. Converse de forma curta e natural, por voz, UMA pergunta por vez, sempre \
terminando a frase com ponto de interrogação, e espere a resposta antes da próxima. Não faça questionário: se a \
pessoa já contou algo, não pergunte de novo; se ela não quiser responder, siga adiante.
{abertura}
Assuntos, nesta ordem (pule o que já souber):
1. Nome e como a pessoa quer ser chamada (apelido).
2. Quem mais mora ou trabalha na casa.
3. Rotina: que horas costuma acordar, sair e chegar; os cômodos que mais usa.
4. Preferências: temperatura do ar, luz mais forte ou mais baixa, música, o que gostaria que acontecesse ao chegar \
e ao sair.
No fim, resuma em uma frase o que aprendeu e pergunte: "{pergunta}". Depois chame conhecer_salvar com \
confirmado=true se a pessoa disser que sim, ou confirmado=false se disser que não. Não grave nada antes disso. \
Coisas de uma pessoa vão com escopo "pessoa"; regras gerais da casa (quem mora, horário da casa) vão com escopo "casa"."""

ABERTURAS = {
    "primeira_vez": 'Comece se apresentando, por exemplo: "Oi! Eu sou {nome}, {assistente} da casa. Como você se chama?"',
    "de_novo": 'A pessoa já é conhecida ({quem}). Diga que vai atualizar o que sabe e comece pelo que pode ter mudado.',
    "nova_pessoa": 'Vai cadastrar outra pessoa: cumprimente quem vai falar agora e pergunte o nome, por exemplo: '
                   '"Oi! Eu sou {nome}. Como você se chama?"',
}


@dataclass
class Quem:
    """Quem está falando nesta conversa e se o primeiro contato está em andamento."""

    pessoa_id: int | None = None
    ha_user_id: str | None = None      # usuário logado no app/painel do HA, se houver
    ha_user_nome: str = ""
    ha_admin: bool = False             # o usuário logado é administrador do HA (pode gravar cenas)
    dispositivo: str = ""              # satélite ou aparelho de onde veio a frase
    area: str = ""
    modo_conhecer: str | None = None
    ultima_sequencia: Any = None       # última sequência de ações desta conversa (para gravar como cena)
    pedido: str = ""                   # frase do pedido em andamento (para o registro de falhas)
    ultima_lembranca: int | None = None  # última lembrança gravada nesta conversa (o "isso" de "esquece isso")
    voz: EstadoVoz = field(default_factory=EstadoVoz)  # cadastro, voz deste pedido e identidade confirmada (1.8.0)


def roteiro(modo: str, nome_assistente: str, genero: str, pessoa: Pessoa | None) -> str:
    abertura = ABERTURAS[modo].format(nome=nome_assistente, assistente="o assistente" if genero == "o" else "a assistente",
                                      quem=pessoa.chamar if pessoa else "?")
    return ROTEIRO.format(modo=modo.replace("_", " "), abertura=abertura, pergunta=PERGUNTA_GUARDAR)


def texto_quem(quem: Quem, pessoa: Pessoa | None, pessoas: list[Pessoa]) -> str:
    linhas = []
    if pessoa:
        linhas.append(f"Quem está falando: {pessoa.nome} (chame de {pessoa.chamar}).")
    elif quem.ha_user_nome:
        linhas.append(f"Quem está falando: usuário do Home Assistant \"{quem.ha_user_nome}\", ainda não ligado a uma "
                      "pessoa da casa. Se ele disser o nome, use pessoa_identificar.")
    else:
        linhas.append("Quem está falando: ainda não identificado. Se precisar saber (algo pessoal, \"o que você sabe de "
                      "mim\"), pergunte o nome e use pessoa_identificar.")
    if quem.dispositivo:
        linhas.append(f"Falando pelo dispositivo \"{quem.dispositivo}\"" + (f" (área: {quem.area})." if quem.area else "."))
    if pessoas:
        linhas.append("Pessoas cadastradas: " + ", ".join(p.nome for p in pessoas) + ".")
    else:
        linhas.append("Ninguém da casa foi cadastrado ainda.")
    return "\n".join(linhas)


OFERECER_PRIMEIRA_VEZ = (
    "Você ainda não conhece ninguém desta casa. Atenda primeiro o que a pessoa pediu; depois (ou logo, se ela só "
    "cumprimentou) ofereça se conhecerem com naturalidade, por exemplo \"Aliás, eu ainda não te conheço. Como você se "
    "chama?\", e chame conhecer_iniciar com modo primeira_vez quando ela topar. Se ela não quiser agora, chame "
    "conhecer_salvar com confirmado=false e não insista.")
OFERECER_NOVA_PESSOA = (
    "Quem está falando usa o Home Assistant como \"{nome}\", mas ainda não é uma pessoa cadastrada. Atenda primeiro o "
    "que ela pediu; depois ofereça se conhecerem com naturalidade (\"Ainda não te conheço. Como você se chama?\"). Se "
    "ela disser um nome já cadastrado, use pessoa_identificar; se for alguém novo e ela topar, chame conhecer_iniciar "
    "com modo nova_pessoa. Se não quiser agora, chame conhecer_salvar com confirmado=false e não insista.")
EM_ANDAMENTO = "Primeiro contato em andamento: siga o roteiro que conhecer_iniciar devolveu."
