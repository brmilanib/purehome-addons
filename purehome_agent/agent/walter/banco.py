"""Banco local do Walter (SQLite em /data/walter.db): pessoas, memória (da casa ou de cada pessoa), primeiro contato,
consentimentos e medição de uso. Tudo fica no equipamento do cliente."""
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
CREATE TABLE IF NOT EXISTS pessoas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    busca TEXT NOT NULL,
    como_chamar TEXT NOT NULL DEFAULT '',
    ha_user_id TEXT,
    criado TEXT NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS conhecer (
    pessoa_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    atualizado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pessoa_id INTEGER,
    quando TEXT NOT NULL,
    dia TEXT NOT NULL,
    minuto INTEGER NOT NULL,
    dia_semana INTEGER NOT NULL,
    comodo TEXT NOT NULL DEFAULT '',
    frase TEXT NOT NULL,
    chave TEXT NOT NULL,
    passos TEXT
);
CREATE INDEX IF NOT EXISTS usos_pessoa ON usos (pessoa_id, dia);
CREATE TABLE IF NOT EXISTS sugestoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pessoa_id INTEGER,
    chave TEXT NOT NULL,
    frase TEXT NOT NULL,
    passos TEXT NOT NULL,
    hora TEXT NOT NULL,
    dias TEXT NOT NULL,
    status TEXT NOT NULL,
    criado TEXT NOT NULL,
    atualizado TEXT NOT NULL,
    automacao TEXT
);
CREATE TABLE IF NOT EXISTS falhas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL,
    pessoa_id INTEGER,
    tipo TEXT NOT NULL,
    ferramenta TEXT NOT NULL DEFAULT '',
    frase TEXT NOT NULL DEFAULT '',
    detalhe TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS falhas_quando ON falhas (quando);
CREATE TABLE IF NOT EXISTS consentimentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pessoa_id INTEGER,
    tipo TEXT NOT NULL,
    pergunta TEXT NOT NULL,
    aceito INTEGER NOT NULL,
    quando TEXT NOT NULL,
    revogado TEXT
);
CREATE TABLE IF NOT EXISTS vozes (
    pessoa_id INTEGER PRIMARY KEY,
    vetor BLOB NOT NULL,
    amostras INTEGER NOT NULL,
    modelo TEXT NOT NULL,
    criado TEXT NOT NULL
);
"""
# colunas novas em tabelas da 1.1.x (o ALTER só roda se a coluna ainda não existir)
MIGRACOES = (("memoria", "pessoa_id", "INTEGER"), ("uso", "pessoa_id", "INTEGER"),
             ("uso", "buscas", "INTEGER NOT NULL DEFAULT 0"),  # 1.3.0: buscas na web (cobradas à parte)
             ("consentimentos", "resposta", "TEXT NOT NULL DEFAULT ''"))  # 1.8.0: o que a pessoa respondeu

# gatilho: 1.5.0. mudanca (1.16.23): o que mandaram mudar na casa (cena, cômodo de um aparelho); memória fixa,
# sempre no contexto, nunca resumida nem apagada sozinha
CATEGORIAS = ("fato", "preferencia", "rotina", "pessoa", "comodo", "gatilho", "mudanca")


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
    pessoa_id: int | None = None  # None = memória da casa


@dataclass
class Pessoa:
    id: int
    nome: str
    como_chamar: str
    ha_user_id: str | None

    @property
    def chamar(self) -> str:
        return self.como_chamar or self.nome


@dataclass
class Consentimento:
    id: int
    pessoa_id: int | None
    tipo: str
    pergunta: str
    aceito: bool
    quando: str
    revogado: str | None


class Banco:
    def __init__(self, caminho: Path | str) -> None:
        self.caminho = str(caminho)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.caminho, check_same_thread=False)
        self._con.executescript(ESQUEMA)
        for tabela, coluna, tipo in MIGRACOES:
            colunas = {linha[1] for linha in self._con.execute(f"PRAGMA table_info({tabela})")}
            if coluna not in colunas:
                self._con.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")
        self._con.execute("CREATE INDEX IF NOT EXISTS memoria_pessoa ON memoria (pessoa_id, ativo)")
        # 1.16.23: as inclusões em cena feitas antes (gravadas como fato) passam para a memória fixa
        self._con.execute("UPDATE memoria SET categoria = 'mudanca' WHERE categoria = 'fato' "
                          "AND texto LIKE '%(incluído por voz).'")
        self._con.commit()

    def fechar(self) -> None:
        self._con.close()

    # ───────────── memória ─────────────
    def lembrar(self, texto: str, categoria: str = "fato", pessoa_id: int | None = None) -> Lembranca:
        """Guarda na memória da casa (pessoa_id None) ou de uma pessoa. Texto igual no mesmo escopo só é atualizado."""
        texto = " ".join(texto.split())
        if not texto:
            raise ValueError("texto vazio")
        categoria = categoria if categoria in CATEGORIAS else "fato"
        busca = normalizar(texto)
        with self._lock:
            ja = self._con.execute("SELECT id FROM memoria WHERE ativo = 1 AND busca = ? AND pessoa_id IS ?",
                                   (busca, pessoa_id)).fetchone()
            quando = agora()
            if ja:
                self._con.execute("UPDATE memoria SET atualizado = ?, categoria = ? WHERE id = ?", (quando, categoria, ja[0]))
                mid = ja[0]
            else:
                cur = self._con.execute(
                    "INSERT INTO memoria (categoria, texto, busca, criado, atualizado, pessoa_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (categoria, texto, busca, quando, quando, pessoa_id),
                )
                mid = cur.lastrowid
            self._con.commit()
        return Lembranca(int(mid), categoria, texto, quando, pessoa_id)

    @staticmethod
    def _escopo(sql: str, args: list[object], escopo: str, pessoa_id: int | None) -> str:
        """casa = só da casa; pessoa = só da pessoa; visivel = da casa + da pessoa (nunca a de outra pessoa)."""
        if escopo == "casa" or (escopo == "visivel" and pessoa_id is None):
            return sql + " AND pessoa_id IS NULL"
        if escopo == "pessoa":
            args.append(pessoa_id if pessoa_id is not None else -1)
            return sql + " AND pessoa_id = ?"
        args.append(pessoa_id)
        return sql + " AND (pessoa_id IS NULL OR pessoa_id = ?)"

    def buscar(self, consulta: str = "", limite: int = 20, pessoa_id: int | None = None,
               escopo: str = "visivel") -> list[Lembranca]:
        """Lembranças ativas que têm todas as palavras da consulta (sem acento). Consulta vazia = mais recentes."""
        palavras = [p for p in normalizar(consulta).split() if len(p) > 2]
        args: list[object] = []
        sql = self._escopo("SELECT id, categoria, texto, atualizado, pessoa_id FROM memoria WHERE ativo = 1",
                           args, escopo, pessoa_id)
        for p in palavras:
            sql += " AND busca LIKE ?"
            args.append(f"%{p}%")
        sql += " ORDER BY atualizado DESC, id DESC LIMIT ?"
        args.append(limite)
        with self._lock:
            linhas = self._con.execute(sql, args).fetchall()
        return [Lembranca(*linha) for linha in linhas]

    def lembranca(self, lembranca_id: int, pessoa_id: int | None = None) -> Lembranca | None:
        """Uma lembrança ativa que esta pessoa pode ver (da casa ou dela)."""
        args: list[object] = [lembranca_id]
        sql = self._escopo("SELECT id, categoria, texto, atualizado, pessoa_id FROM memoria WHERE ativo = 1 AND id = ?",
                           args, "visivel", pessoa_id)
        with self._lock:
            linha = self._con.execute(sql, args).fetchone()
        return Lembranca(*linha) if linha else None

    def combinados(self, pessoa_id: int | None = None, limite: int = 50) -> list[Lembranca]:
        """Preferências e gatilhos que valem para quem fala (os dela e os da casa), sem o limite das recentes."""
        args: list[object] = []
        sql = self._escopo("SELECT id, categoria, texto, atualizado, pessoa_id FROM memoria WHERE ativo = 1 "
                           "AND categoria IN ('preferencia', 'gatilho')", args, "visivel", pessoa_id)
        args.append(limite)
        with self._lock:
            linhas = self._con.execute(sql + " ORDER BY id LIMIT ?", args).fetchall()
        return [Lembranca(*linha) for linha in linhas]

    def mudancas(self, limite: int = 200) -> list[Lembranca]:
        """Memória fixa da casa: o que mandaram mudar. Fora do limite das lembranças recentes.
        shortcut: corta nas 200 mais novas; passar disso pede compilar por cena/cômodo."""
        with self._lock:
            # só da casa: a de uma pessoa (o modelo pode gravar assim) não vale "para sempre" para todos
            sql = self._escopo("SELECT id, categoria, texto, atualizado, pessoa_id FROM memoria WHERE ativo = 1 "
                               "AND categoria = 'mudanca'", [], "casa", None)
            linhas = self._con.execute(sql + " ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
        return [Lembranca(*linha) for linha in reversed(linhas)]

    def esquecer(self, ids: list[int], pessoa_id: int | None = None) -> int:
        """Apaga lembranças da casa ou da própria pessoa; a memória de outra pessoa não é apagada."""
        if not ids:
            return 0
        args: list[object] = [agora(), *ids]
        sql = self._escopo(f"UPDATE memoria SET ativo = 0, atualizado = ? WHERE ativo = 1 AND id IN ({','.join('?' * len(ids))})",
                           args, "visivel", pessoa_id)
        with self._lock:
            cur = self._con.execute(sql, args)
            self._con.commit()
        return cur.rowcount

    # ───────────── pessoas ─────────────
    _COLS_PESSOA = "id, nome, como_chamar, ha_user_id"

    def pessoas(self) -> list[Pessoa]:
        with self._lock:
            linhas = self._con.execute(f"SELECT {self._COLS_PESSOA} FROM pessoas WHERE ativo = 1 ORDER BY id").fetchall()
        return [Pessoa(*linha) for linha in linhas]

    def pessoa(self, pessoa_id: int | None) -> Pessoa | None:
        if pessoa_id is None:
            return None
        with self._lock:
            linha = self._con.execute(f"SELECT {self._COLS_PESSOA} FROM pessoas WHERE ativo = 1 AND id = ?",
                                      (pessoa_id,)).fetchone()
        return Pessoa(*linha) if linha else None

    def pessoa_por_nome(self, nome: str) -> Pessoa | None:
        """Acha pelo nome ou pelo jeito de chamar, sem acento e sem diferença de maiúsculas."""
        alvo = normalizar(" ".join(nome.split()))
        if not alvo:
            return None
        for p in self.pessoas():
            if alvo in (normalizar(p.nome), normalizar(p.como_chamar)):
                return p
        return None

    def pessoa_por_ha_user(self, ha_user_id: str) -> Pessoa | None:
        if not ha_user_id:
            return None
        with self._lock:
            linha = self._con.execute(f"SELECT {self._COLS_PESSOA} FROM pessoas WHERE ativo = 1 AND ha_user_id = ?",
                                      (ha_user_id,)).fetchone()
        return Pessoa(*linha) if linha else None

    def salvar_pessoa(self, nome: str, como_chamar: str = "", ha_user_id: str | None = None) -> Pessoa:
        """Cria a pessoa ou atualiza a que tem o mesmo nome (como chamar e usuário do HA só mudam se vierem)."""
        nome = " ".join(nome.split())
        if not nome:
            raise ValueError("nome vazio")
        como_chamar = " ".join(como_chamar.split())
        existente = self.pessoa_por_nome(nome)
        with self._lock:
            if existente:
                self._con.execute(
                    "UPDATE pessoas SET como_chamar = COALESCE(NULLIF(?, ''), como_chamar), "
                    "ha_user_id = COALESCE(?, ha_user_id) WHERE id = ?", (como_chamar, ha_user_id, existente.id))
                pid = existente.id
            else:
                cur = self._con.execute(
                    "INSERT INTO pessoas (nome, busca, como_chamar, ha_user_id, criado) VALUES (?, ?, ?, ?, ?)",
                    (nome, normalizar(nome), como_chamar, ha_user_id, agora()))
                pid = int(cur.lastrowid)
            self._con.commit()
        p = self.pessoa(pid)
        assert p is not None
        return p

    def vincular_ha_user(self, pessoa_id: int, ha_user_id: str) -> None:
        with self._lock:
            self._con.execute("UPDATE pessoas SET ha_user_id = NULL WHERE ha_user_id = ?", (ha_user_id,))
            self._con.execute("UPDATE pessoas SET ha_user_id = ? WHERE id = ?", (ha_user_id, pessoa_id))
            self._con.commit()

    # ───────────── primeiro contato e consentimentos ─────────────
    def marcar_conhecer(self, pessoa_id: int, status: str) -> None:
        with self._lock:
            self._con.execute("INSERT INTO conhecer (pessoa_id, status, atualizado) VALUES (?, ?, ?) "
                              "ON CONFLICT(pessoa_id) DO UPDATE SET status = excluded.status, atualizado = excluded.atualizado",
                              (pessoa_id, status, agora()))
            self._con.commit()

    def status_conhecer(self, pessoa_id: int) -> str | None:
        with self._lock:
            linha = self._con.execute("SELECT status FROM conhecer WHERE pessoa_id = ?", (pessoa_id,)).fetchone()
        return linha[0] if linha else None

    def registrar_consentimento(self, pessoa_id: int | None, tipo: str, pergunta: str, aceito: bool,
                                resposta: str = "") -> Consentimento:
        quando = agora()
        with self._lock:
            cur = self._con.execute(
                "INSERT INTO consentimentos (pessoa_id, tipo, pergunta, aceito, quando, resposta) VALUES (?, ?, ?, ?, ?, ?)",
                (pessoa_id, tipo, pergunta, int(aceito), quando, resposta[:200]))
            self._con.commit()
        return Consentimento(int(cur.lastrowid), pessoa_id, tipo, pergunta, aceito, quando, None)

    def revogar_consentimentos(self, pessoa_id: int, tipo: str) -> int:
        """Marca como revogados os consentimentos aceitos (o registro fica, para mostrar quando foi dado e retirado)."""
        with self._lock:
            cur = self._con.execute("UPDATE consentimentos SET revogado = ? WHERE pessoa_id = ? AND tipo = ? "
                                    "AND aceito = 1 AND revogado IS NULL", (agora(), pessoa_id, tipo))
            self._con.commit()
        return cur.rowcount

    # ───────────── assinaturas de voz (1.8.0): só o vetor, nunca o áudio ─────────────
    def salvar_voz(self, pessoa_id: int, vetor: bytes, amostras: int, modelo: str) -> None:
        with self._lock:
            self._con.execute("INSERT INTO vozes (pessoa_id, vetor, amostras, modelo, criado) VALUES (?, ?, ?, ?, ?) "
                              "ON CONFLICT(pessoa_id) DO UPDATE SET vetor = excluded.vetor, amostras = excluded.amostras, "
                              "modelo = excluded.modelo, criado = excluded.criado",
                              (pessoa_id, vetor, amostras, modelo, agora()))
            self._con.commit()

    def vozes(self, modelo: str = "") -> list[tuple[int, bytes]]:
        """(pessoa_id, vetor) das pessoas ativas; só as do mesmo modelo, se ele for dado."""
        sql = "SELECT v.pessoa_id, v.vetor FROM vozes v JOIN pessoas p ON p.id = v.pessoa_id WHERE p.ativo = 1"
        args: tuple[object, ...] = ()
        if modelo:
            sql, args = sql + " AND v.modelo = ?", (modelo,)
        with self._lock:
            return [(int(i), bytes(v)) for i, v in self._con.execute(sql, args).fetchall()]

    def tem_voz(self, pessoa_id: int) -> bool:
        with self._lock:
            return self._con.execute("SELECT 1 FROM vozes WHERE pessoa_id = ?", (pessoa_id,)).fetchone() is not None

    def apagar_voz(self, pessoa_id: int) -> bool:
        with self._lock:
            cur = self._con.execute("DELETE FROM vozes WHERE pessoa_id = ?", (pessoa_id,))
            self._con.commit()
        return cur.rowcount > 0

    def consentimentos(self, pessoa_id: int | None = None, tipo: str = "") -> list[Consentimento]:
        sql = "SELECT id, pessoa_id, tipo, pergunta, aceito, quando, revogado FROM consentimentos WHERE 1 = 1"
        args: list[object] = []
        if pessoa_id is not None:
            sql += " AND pessoa_id = ?"
            args.append(pessoa_id)
        if tipo:
            sql += " AND tipo = ?"
            args.append(tipo)
        with self._lock:
            linhas = self._con.execute(sql + " ORDER BY id", args).fetchall()
        return [Consentimento(i, p, t, pg, bool(a), q, r) for i, p, t, pg, a, q, r in linhas]

    def recusou_conhecer_desde(self, desde: str) -> bool:
        """Alguém recusou o primeiro contato da casa (sem pessoa) depois de `desde`? Evita insistir."""
        with self._lock:
            linha = self._con.execute(
                "SELECT 1 FROM consentimentos WHERE tipo = 'conhecer' AND aceito = 0 AND quando >= ? LIMIT 1",
                (desde,)).fetchone()
        return linha is not None

    # ───────────── hábitos (1.6.0) ─────────────
    def registrar_habito(self, pessoa_id: int | None, quando: datetime, frase: str, chave: str,
                         passos: str | None, comodo: str = "") -> None:
        """Um pedido que mudou algo na casa. `quando` é a hora local (dia, minuto e dia da semana saem dela)."""
        with self._lock:
            self._con.execute(
                "INSERT INTO usos (pessoa_id, quando, dia, minuto, dia_semana, comodo, frase, chave, passos) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pessoa_id, quando.isoformat(timespec="seconds"), quando.date().isoformat(),
                 quando.hour * 60 + quando.minute, quando.weekday(), comodo, " ".join(frase.split())[:200], chave,
                 passos))
            self._con.commit()

    def habitos(self, desde_dia: str, pessoa_id: int | None = None, todas: bool = False) -> list[tuple]:
        """(pessoa_id, dia, minuto, dia_semana, frase, chave, passos) desde `desde_dia` (AAAA-MM-DD)."""
        sql = "SELECT pessoa_id, dia, minuto, dia_semana, frase, chave, passos FROM usos WHERE dia >= ?"
        args: list[object] = [desde_dia]
        if not todas:
            sql += " AND pessoa_id IS ?"
            args.append(pessoa_id)
        with self._lock:
            return self._con.execute(sql + " ORDER BY id", args).fetchall()

    def favoritos(self, pessoa_id: int | None, desde_dia: str, limite: int = 5) -> list[tuple[str, int]]:
        """As frases mais usadas pela pessoa (a mais recente de cada ação), com quantas vezes."""
        with self._lock:
            linhas = self._con.execute(
                "SELECT (SELECT frase FROM usos u2 WHERE u2.chave = u.chave AND u2.pessoa_id IS u.pessoa_id "
                "ORDER BY id DESC LIMIT 1), COUNT(*) AS n FROM usos u WHERE pessoa_id IS ? AND dia >= ? "
                "GROUP BY chave HAVING n >= 2 ORDER BY n DESC, MAX(id) DESC LIMIT ?",
                (pessoa_id, desde_dia, limite)).fetchall()
        return [(f, int(n)) for f, n in linhas]

    _COLS_SUG = "id, pessoa_id, chave, frase, passos, hora, dias, status, atualizado, automacao"

    def sugestao(self, sid: int) -> tuple | None:
        with self._lock:
            return self._con.execute(f"SELECT {self._COLS_SUG} FROM sugestoes WHERE id = ?", (sid,)).fetchone()

    def sugestoes(self, status: str = "") -> list[tuple]:
        sql = f"SELECT {self._COLS_SUG} FROM sugestoes"
        args: list[object] = []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        with self._lock:
            return self._con.execute(sql + " ORDER BY id", args).fetchall()

    def ja_sugerido(self, pessoa_id: int | None, chave: str) -> bool:
        with self._lock:
            return self._con.execute("SELECT 1 FROM sugestoes WHERE pessoa_id IS ? AND chave = ?",
                                     (pessoa_id, chave)).fetchone() is not None

    def nova_sugestao(self, pessoa_id: int | None, chave: str, frase: str, passos: str, hora: str, dias: str) -> int:
        quando = agora()
        with self._lock:
            cur = self._con.execute(
                "INSERT INTO sugestoes (pessoa_id, chave, frase, passos, hora, dias, status, criado, atualizado) "
                "VALUES (?, ?, ?, ?, ?, ?, 'nova', ?, ?)", (pessoa_id, chave, frase, passos, hora, dias, quando, quando))
            self._con.commit()
        return int(cur.lastrowid)

    def marcar_sugestao(self, sid: int, status: str, automacao: str | None = None, quando: str | None = None) -> None:
        with self._lock:
            self._con.execute("UPDATE sugestoes SET status = ?, atualizado = ?, automacao = COALESCE(?, automacao) "
                              "WHERE id = ?", (status, quando or agora(), automacao, sid))
            self._con.commit()

    # ───────────── falhas (1.7.0) ─────────────
    def registrar_falha(self, tipo: str, frase: str = "", detalhe: str = "", ferramenta: str = "",
                        pessoa_id: int | None = None) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO falhas (quando, pessoa_id, tipo, ferramenta, frase, detalhe) VALUES (?, ?, ?, ?, ?, ?)",
                (agora(), pessoa_id, tipo, ferramenta, " ".join(frase.split())[:200], " ".join(detalhe.split())[:500]))
            self._con.commit()

    def falhas_desde(self, desde: str) -> list[dict[str, object]]:
        with self._lock:
            linhas = self._con.execute("SELECT quando, pessoa_id, tipo, ferramenta, frase, detalhe FROM falhas "
                                       "WHERE quando >= ? ORDER BY id", (desde,)).fetchall()
        chaves = ("quando", "pessoa_id", "tipo", "ferramenta", "frase", "detalhe")
        return [dict(zip(chaves, linha)) for linha in linhas]

    def limpar_falhas(self, antes: str) -> int:
        with self._lock:
            cur = self._con.execute("DELETE FROM falhas WHERE quando < ?", (antes,))
            self._con.commit()
        return cur.rowcount

    # ───────────── uso ─────────────
    def registrar_uso(self, servico: str, modelo: str, entrada: int = 0, saida: int = 0,
                      cache_leitura: int = 0, cache_escrita: int = 0, segundos: float = 0,
                      pessoa_id: int | None = None, buscas: int = 0) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO uso (quando, servico, modelo, entrada, saida, cache_leitura, cache_escrita, segundos, "
                "pessoa_id, buscas) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (agora(), servico, modelo, entrada, saida, cache_leitura, cache_escrita, segundos, pessoa_id, buscas),
            )
            self._con.commit()

    def buscas_desde(self, desde: str) -> int:
        """Buscas na web feitas desde `desde` (ISO em UTC), para o limite diário."""
        with self._lock:
            linha = self._con.execute("SELECT COALESCE(SUM(buscas), 0) FROM uso WHERE quando >= ?", (desde,)).fetchone()
        return int(linha[0])

    def resumo_uso(self, desde: str = "") -> list[dict[str, object]]:
        with self._lock:
            linhas = self._con.execute(
                "SELECT servico, modelo, COUNT(*), SUM(entrada), SUM(saida), SUM(cache_leitura), SUM(cache_escrita), "
                "SUM(segundos), SUM(buscas) "
                "FROM uso WHERE quando >= ? GROUP BY servico, modelo ORDER BY servico, modelo",
                (desde,),
            ).fetchall()
        chaves = ("servico", "modelo", "chamadas", "entrada", "saida", "cache_leitura", "cache_escrita", "segundos",
                  "buscas")
        return [dict(zip(chaves, linha)) for linha in linhas]
