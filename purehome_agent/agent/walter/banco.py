"""Banco local do Walter (SQLite em /data/walter.db): memória do cliente e medição de uso."""
from __future__ import annotations

import sqlite3
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS memoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    categoria TEXT NOT NULL DEFAULT 'fato',
    texto TEXT NOT NULL,
    busca TEXT NOT NULL,
    criado TEXT NOT NULL,
    atualizado TEXT NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS memoria_ativo ON memoria (ativo, atualizado);
CREATE TABLE IF NOT EXISTS uso (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL,
    servico TEXT NOT NULL,
    modelo TEXT NOT NULL,
    entrada INTEGER NOT NULL DEFAULT 0,
    saida INTEGER NOT NULL DEFAULT 0,
    cache_leitura INTEGER NOT NULL DEFAULT 0,
    cache_escrita INTEGER NOT NULL DEFAULT 0,
    segundos REAL NOT NULL DEFAULT 0,
    enviado INTEGER NOT NULL DEFAULT 0
);
"""

CATEGORIAS = ("fato", "preferencia", "rotina", "pessoa", "comodo")


def agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalizar(texto: str) -> str:
    """Minúsculas e sem acento, para a busca achar 'cafe' em 'Café'."""
    t = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


@dataclass
class Lembranca:
    id: int
    categoria: str
    texto: str
    atualizado: str


class Banco:
    def __init__(self, caminho: Path | str) -> None:
        self.caminho = str(caminho)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.caminho, check_same_thread=False)
        self._con.executescript(ESQUEMA)
        self._con.commit()

    def fechar(self) -> None:
        self._con.close()

    # ───────────── memória ─────────────
    def lembrar(self, texto: str, categoria: str = "fato") -> Lembranca:
        texto = " ".join(texto.split())
        if not texto:
            raise ValueError("texto vazio")
        categoria = categoria if categoria in CATEGORIAS else "fato"
        busca = normalizar(texto)
        with self._lock:
            ja = self._con.execute("SELECT id FROM memoria WHERE ativo = 1 AND busca = ?", (busca,)).fetchone()
            quando = agora()
            if ja:
                self._con.execute("UPDATE memoria SET atualizado = ?, categoria = ? WHERE id = ?", (quando, categoria, ja[0]))
                mid = ja[0]
            else:
                cur = self._con.execute(
                    "INSERT INTO memoria (categoria, texto, busca, criado, atualizado) VALUES (?, ?, ?, ?, ?)",
                    (categoria, texto, busca, quando, quando),
                )
                mid = cur.lastrowid
            self._con.commit()
        return Lembranca(int(mid), categoria, texto, quando)

    def buscar(self, consulta: str = "", limite: int = 20) -> list[Lembranca]:
        """Lembranças ativas que têm todas as palavras da consulta (sem acento). Consulta vazia = mais recentes."""
        palavras = [p for p in normalizar(consulta).split() if len(p) > 2]
        sql = "SELECT id, categoria, texto, atualizado FROM memoria WHERE ativo = 1"
        args: list[object] = []
        for p in palavras:
            sql += " AND busca LIKE ?"
            args.append(f"%{p}%")
        sql += " ORDER BY atualizado DESC, id DESC LIMIT ?"
        args.append(limite)
        with self._lock:
            linhas = self._con.execute(sql, args).fetchall()
        return [Lembranca(*linha) for linha in linhas]

    def esquecer(self, ids: list[int]) -> int:
        if not ids:
            return 0
        with self._lock:
            cur = self._con.execute(
                f"UPDATE memoria SET ativo = 0, atualizado = ? WHERE ativo = 1 AND id IN ({','.join('?' * len(ids))})",
                [agora(), *ids],
            )
            self._con.commit()
        return cur.rowcount

    # ───────────── uso ─────────────
    def registrar_uso(self, servico: str, modelo: str, entrada: int = 0, saida: int = 0,
                      cache_leitura: int = 0, cache_escrita: int = 0, segundos: float = 0) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO uso (quando, servico, modelo, entrada, saida, cache_leitura, cache_escrita, segundos) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (agora(), servico, modelo, entrada, saida, cache_leitura, cache_escrita, segundos),
            )
            self._con.commit()

    def resumo_uso(self, desde: str = "") -> list[dict[str, object]]:
        with self._lock:
            linhas = self._con.execute(
                "SELECT servico, modelo, COUNT(*), SUM(entrada), SUM(saida), SUM(cache_leitura), SUM(cache_escrita), SUM(segundos) "
                "FROM uso WHERE quando >= ? GROUP BY servico, modelo ORDER BY servico, modelo",
                (desde,),
            ).fetchall()
        chaves = ("servico", "modelo", "chamadas", "entrada", "saida", "cache_leitura", "cache_escrita", "segundos")
        return [dict(zip(chaves, linha)) for linha in linhas]
