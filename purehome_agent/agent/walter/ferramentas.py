"""Ferramentas próprias do Walter (executadas aqui no add-on): memória e lista de compras."""
from __future__ import annotations

import json
import logging
from typing import Any

from .banco import CATEGORIAS, Banco
from .ha import HAErro, ListaCompras

log = logging.getLogger("purehome.walter")


def _obj(props: dict[str, Any], obrig: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": obrig, "additionalProperties": False}


_LISTA = {"type": "array", "items": {"type": "string"}}

DEFINICOES: list[dict[str, Any]] = [
    {
        "name": "memoria_lembrar",
        "description": "Guarda na memória desta casa algo duradouro que a pessoa contou: preferência, rotina, "
                       "nome de pessoa ou cômodo, ou um fato da casa. Escreva o texto completo e autoexplicativo, "
                       "por exemplo 'O Bruno gosta do escritório a 23 graus'.",
        "input_schema": _obj({
            "texto": {"type": "string", "description": "O que lembrar, numa frase completa."},
            "categoria": {"type": "string", "enum": list(CATEGORIAS)},
        }, ["texto", "categoria"]),
        "strict": True,
    },
    {
        "name": "memoria_buscar",
        "description": "Procura na memória desta casa. Use antes de apagar algo, ou quando precisar de um detalhe "
                       "que não está no contexto. Consulta vazia lista as lembranças mais recentes.",
        "input_schema": _obj({"consulta": {"type": "string"}}, ["consulta"]),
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
]

NOMES = {d["name"] for d in DEFINICOES}


class Ferramentas:
    def __init__(self, banco: Banco, compras: ListaCompras) -> None:
        self.banco = banco
        self.compras = compras

    async def executar(self, nome: str, args: dict[str, Any]) -> tuple[str, bool]:
        """Devolve (conteúdo para o tool_result, é_erro)."""
        try:
            return await self._executar(nome, args), False
        except (HAErro, ValueError) as e:
            log.warning("Ferramenta %s falhou: %s", nome, e)
            return str(e), True
        except Exception as e:  # noqa: BLE001 - erro inesperado volta para o modelo, não derruba a conversa
            log.exception("Erro inesperado na ferramenta %s", nome)
            return f"Erro interno: {type(e).__name__}", True

    async def _executar(self, nome: str, a: dict[str, Any]) -> str:
        if nome == "memoria_lembrar":
            m = self.banco.lembrar(str(a.get("texto", "")), str(a.get("categoria", "fato")))
            return f"Guardado como [{m.id}]."
        if nome == "memoria_buscar":
            achados = self.banco.buscar(str(a.get("consulta", "")))
            if not achados:
                return "Nada encontrado na memória."
            return "\n".join(f"[{m.id}] ({m.categoria}) {m.texto}" for m in achados)
        if nome == "memoria_esquecer":
            ids = [int(i) for i in a.get("ids") or []]
            n = self.banco.esquecer(ids)
            return f"{n} lembrança(s) apagada(s)." if n else "Nenhuma lembrança com esses números."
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
        raise ValueError(f"Ferramenta desconhecida: {nome}")
