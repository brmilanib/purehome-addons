"""Vigia de câmera (1.10.0): avisa quando alguém fica parado no portãozinho.

Bruno (07/12): "a câmera portãozinho... se ele vê que está muito tempo parado uma pessoa ali, avisar". Sem interfone:
o add-on pega uma foto da câmera a cada poucos segundos e compara com o "fundo" (média lenta das fotos anteriores), aqui
mesmo e sem custo. Só quando há movimento quase sem parar por `vigia_segundos` ele manda UMA foto à IA do Home
Assistant (ai_task) para confirmar se é uma pessoa esperando; quem só passa na calçada e carro na rua não contam. Se
for, o Walter anuncia nos satélites e manda notificação para os celulares escolhidos. Depois espera alguns minutos
antes de avisar de novo. As fotos não são guardadas.
"""
from __future__ import annotations

import asyncio
import io
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np
from PIL import Image

from .ha import HACore, HAErro

log = logging.getLogger("purehome.walter")

LADO = (64, 48)            # a foto é reduzida a isso antes de comparar
LIMIAR_PIXEL = 25          # diferença de brilho (0-255) para um ponto contar como mudança
FRACAO_MOVIMENTO = 0.03    # 3% dos pontos mudaram = movimento
FRACAO_LUZ = 0.6           # mais de 60% mudou de uma vez = luz/infravermelho trocou: recomeça o fundo
ALFA_FUNDO = 0.02          # sem movimento, o fundo acompanha a cena devagar (luz do dia, sombras)
ALFA_FUNDO_MOV = 0.002     # com movimento, quase não aprende: quem fica parado não vira fundo
FOLGA_S = 15.0             # buraco sem movimento tolerado dentro de uma mesma presença
INTERVALO_S = 2.0
PAUSA_APOS_AVISO_S = 300.0
PAUSA_APOS_NAO_S = 120.0   # a IA disse que não: não pergunta de novo tão cedo (rua movimentada)
MAX_IA_DIA = 200           # teto de consultas à IA por dia


def area(texto: str) -> tuple[float, float, float, float] | None:
    """'x1,y1,x2,y2' em % da imagem -> recorte; vazio ou inválido = imagem inteira."""
    try:
        x1, y1, x2, y2 = (float(v) for v in str(texto or "").split(","))
    except ValueError:
        return None
    if not (0 <= x1 < x2 <= 100 and 0 <= y1 < y2 <= 100):
        return None
    return x1, y1, x2, y2


def quadro(jpeg: bytes, recorte: tuple[float, float, float, float] | None = None) -> np.ndarray:
    """JPEG -> matriz pequena em tons de cinza (só a área de interesse)."""
    with Image.open(io.BytesIO(jpeg)) as im:
        cinza = im.convert("L")
    if recorte:
        w, h = cinza.size
        x1, y1, x2, y2 = recorte
        cinza = cinza.crop((int(x1 * w / 100), int(y1 * h / 100), int(x2 * w / 100), int(y2 * h / 100)))
    return np.asarray(cinza.resize(LADO), dtype=np.float32)


class Detector:
    """Diz há quantos segundos há movimento quase contínuo na cena (0 = nenhum)."""

    def __init__(self) -> None:
        self.fundo: np.ndarray | None = None
        self.inicio: float | None = None
        self.ultimo_mov = 0.0
        self.ultimo: np.ndarray | None = None

    def ver(self, q: np.ndarray, agora: float) -> float:
        if self.fundo is None or self.fundo.shape != q.shape:
            self.fundo = q.copy()
            return 0.0
        fracao = float((np.abs(q - self.fundo) > LIMIAR_PIXEL).mean())
        if fracao > FRACAO_LUZ:  # mudou tudo de uma vez: luz, infravermelho, câmera mexeu
            self.fundo, self.inicio = q.copy(), None
            return 0.0
        self.ultimo = q
        self.fundo += (ALFA_FUNDO_MOV if fracao > FRACAO_MOVIMENTO else ALFA_FUNDO) * (q - self.fundo)
        if fracao > FRACAO_MOVIMENTO:
            if self.inicio is None or agora - self.ultimo_mov > FOLGA_S:
                self.inicio = agora
            self.ultimo_mov = agora
        elif self.inicio is not None and agora - self.ultimo_mov > FOLGA_S:
            self.inicio = None
        return agora - self.inicio if self.inicio is not None else 0.0

    def zerar(self) -> None:
        """Depois de consultar a IA: a cena de agora vira o fundo (ex.: carro que estacionou e ficou)."""
        self.inicio = None
        if self.ultimo is not None:
            self.fundo = self.ultimo.copy()


def _pergunta(nome: str) -> str:
    return (f"Esta é a câmera do {nome} da loja. Há alguma pessoa parada esperando no {nome} (junto ao portão ou logo do "
            "lado de fora dele)? Quem só está passando na calçada e carros na rua não contam. Responda começando com SIM "
            "ou NAO e, se for SIM, descreva a pessoa em uma frase curta em português do Brasil. Ignore data e hora "
            "escritas na imagem.")


async def escolher_ai_task(ha: HACore, ai_task: str) -> str:
    """A opção vazia vale "a preferida do HA"; se o HA não tiver preferida, usa a primeira entidade ai_task (1.10.1)."""
    if ai_task:
        return ai_task
    entidades = sorted(str(e.get("entity_id", "")) for e in await ha.estados()
                       if str(e.get("entity_id", "")).startswith("ai_task."))
    return entidades[0] if entidades else ""


async def confirmar(ha: HACore, camera: str, nome: str, ai_task: str = "") -> tuple[bool, str, str]:
    dados: dict[str, Any] = {
        "task_name": f"vigia {nome}", "instructions": _pergunta(nome),
        "attachments": [{"media_content_id": f"media-source://camera/{camera}", "media_content_type": "image/jpeg"}],
    }
    if ai_task:
        dados["entity_id"] = ai_task
    r = await ha.servico("ai_task", "generate_data", dados, resposta=True)
    texto = str(((r or {}).get("service_response") or {}).get("data") or "").strip()
    inicio = texto[:4].upper().replace("Ã", "A")
    descricao = texto[3:].lstrip(" .,:;-–\n") if inicio.startswith("SIM") else ""
    return inicio.startswith("SIM"), descricao, texto


async def avisar(ha: HACore, mensagem: str, notificar: list[str], titulo: str) -> None:
    satelites = [e["entity_id"] for e in await ha.estados() if str(e.get("entity_id", "")).startswith("assist_satellite.")]
    if satelites:
        try:
            await ha.servico("assist_satellite", "announce", {"entity_id": satelites, "message": mensagem})
        except HAErro as e:
            log.warning("Vigia: não consegui anunciar nos satélites: %s", e)
    for servico in notificar:
        try:
            await ha.servico("notify", servico.removeprefix("notify."), {"title": titulo, "message": mensagem})
        except HAErro as e:
            log.warning("Vigia: não consegui notificar %s: %s", servico, e)


async def vigiar(ha: Any, camera: str, nome: str = "portãozinho", segundos: int = 45, recorte_txt: str = "",
                 notificar: list[str] | None = None, ai_task: str = "",
                 agora: Callable[[], float] = time.monotonic,
                 dormir: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
    recorte = area(recorte_txt)
    det, pausa_ate, dia, consultas, sem_foto = Detector(), 0.0, "", 0, False
    try:
        ai_task = await escolher_ai_task(ha, ai_task)
    except HAErro as e:
        log.warning("Vigia: não consegui listar as IAs do Home Assistant (%s); uso a preferida", e)
    log.info("Vigia ligado: %s (%s), avisa depois de %d s com alguém parado; IA: %s.", camera, nome, segundos,
             ai_task or "a preferida do Home Assistant")
    while True:
        try:
            jpeg = await ha.imagem(camera)
            dur = det.ver(quadro(jpeg, recorte), agora())
        except (HAErro, OSError, ValueError) as e:  # câmera fora, foto corrompida
            if not sem_foto:
                log.warning("Vigia: sem foto de %s (%s); tento de novo a cada 30 s", camera, e)
            sem_foto = True
            await dormir(30)
            continue
        if sem_foto:
            log.info("Vigia: a câmera %s voltou", camera)
            sem_foto = False
        t = agora()
        hoje = time.strftime("%Y-%m-%d")
        if hoje != dia:
            dia, consultas = hoje, 0
        if dur >= segundos and t >= pausa_ate and consultas < MAX_IA_DIA:
            consultas += 1
            try:
                sim, descricao, texto = await confirmar(ha, camera, nome, ai_task)
                # cada consulta no log, para calibrar a sensibilidade com a câmera de verdade
                log.info("Vigia: movimento há %d s; a IA disse: %s (%d consultas hoje)", int(dur),
                         " ".join(texto.split())[:160] or "(vazio)", consultas)
            except HAErro as e:
                log.warning("Vigia: a IA não respondeu (%s)", e)
                sim, descricao = False, ""
            if sim:
                msg = f"Tem alguém esperando no {nome} há {int(dur)} segundos." + (f" {descricao}" if descricao else "")
                log.info("Vigia: %s", msg)
                await avisar(ha, msg, notificar or [], nome.capitalize())
                pausa_ate = t + PAUSA_APOS_AVISO_S
            else:
                pausa_ate = t + PAUSA_APOS_NAO_S
            det.zerar()
        await dormir(INTERVALO_S)
