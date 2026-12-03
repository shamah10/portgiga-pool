"""Janela PPLNS das cotas, divisão do bloco direto no coinbase e estatísticas por carteira."""
import sqlite3
import threading

JANELA_PODER_S = 600     # o poder é estimado com as cotas dos últimos 10 min
ATIVO_S = 120           # sem conexão aberta, só conta como minerando quem respondeu nos últimos 2 min
HISTORICO_S = 3600       # estatísticas guardam 1 h
PODA_S = 60


def dividir(total: int, pesos: dict[str, float], minimo: int = 1000, max_saidas: int = 200) -> list[tuple[str, int]]:
    """Divide `total` proporcionalmente aos pesos. Soma exata; ninguém abaixo de `minimo`; no máximo `max_saidas`."""
    vivos = {e: p for e, p in pesos.items() if p > 0}
    if not vivos or total <= 0:
        return []
    vivos = dict(sorted(vivos.items(), key=lambda kv: (-kv[1], kv[0]))[:max_saidas])
    while True:
        soma = sum(vivos.values())
        partes = {e: total * p / soma for e, p in vivos.items()}
        pequenos = [e for e, v in partes.items() if int(v) < minimo]
        if not pequenos:
            break
        if len(pequenos) == len(vivos):
            maior = min(vivos.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            return [(maior, total)]
        for e in pequenos:
            del vivos[e]
    inteiros = {e: int(v) for e, v in partes.items()}
    sobra = total - sum(inteiros.values())
    for e in sorted(partes, key=lambda e: (-(partes[e] - inteiros[e]), e))[:sobra]:
        inteiros[e] += 1
    return sorted(inteiros.items(), key=lambda kv: (-kv[1], kv[0]))


def tipo_de_aparelho(nome: str) -> str:
    """Pelo nome que o minerador mandou no authorize: "Placa N"/esp32/nerd = esp32, "cel…" = celular, resto = pc."""
    n = (nome or "").strip().lower()
    if n.startswith(("placa", "esp32", "nerd")):
        return "esp32"
    if n.startswith("cel") or "android" in n or "iphone" in n:
        return "celular"
    return "pc"


class Janela:
    def __init__(self, caminho_sqlite: str, fator: float = 2.0):
        self.fator = fator
        self._podado = float("-inf")
        self._trava = threading.Lock()
        self._db = sqlite3.connect(caminho_sqlite, check_same_thread=False)
        self._db.executescript("""
            pragma journal_mode=wal;
            pragma synchronous=normal;
            create table if not exists cotas(id integer primary key, endereco text, placa text, dificuldade real, quando real);
            create table if not exists historico(id integer primary key, endereco text, placa text, dificuldade real, quando real);
            create index if not exists hist_end on historico(endereco, quando);
            create index if not exists hist_quando on historico(quando);
            create table if not exists blocos(altura integer, hash text primary key, endereco text, quando real default (strftime('%s','now')));
        """)

    def fechar(self):
        self._db.close()

    def adicionar(self, endereco: str, placa: str, dificuldade: float, quando: float):
        with self._trava, self._db:
            self._db.execute("insert into cotas(endereco,placa,dificuldade,quando) values(?,?,?,?)",
                             (endereco, placa, dificuldade, quando))
            self._db.execute("insert into historico(endereco,placa,dificuldade,quando) values(?,?,?,?)",
                             (endereco, placa, dificuldade, quando))
            if quando - self._podado >= PODA_S:       # poda o histórico no máximo uma vez por minuto
                self._db.execute("delete from historico where quando < ?", (quando - HISTORICO_S,))
                self._podado = quando

    def _corte(self, dificuldade_rede: float):
        """id da cota mais antiga que ainda está na janela (ou None se não há cotas)."""
        limite = self.fator * dificuldade_rede
        soma = 0.0
        corte = None
        for id_, dif in self._db.execute("select id, dificuldade from cotas order by id desc"):
            if corte is not None and soma + dif > limite:
                break
            soma += dif
            corte = id_
        return corte

    def pesos(self, dificuldade_rede: float) -> dict[str, float]:
        with self._trava:
            corte = self._corte(dificuldade_rede)
            if corte is None:
                return {}
            return {e: s for e, s in self._db.execute(
                "select endereco, sum(dificuldade) from cotas where id >= ? group by endereco", (corte,))}

    def podar(self, dificuldade_rede: float):
        with self._trava, self._db:
            corte = self._corte(dificuldade_rede)
            if corte is not None:
                self._db.execute("delete from cotas where id < ?", (corte,))

    # ---- estatísticas
    def registrar_bloco(self, altura: int, hash_: str, endereco_quem_achou: str):
        with self._trava, self._db:
            self._db.execute("insert or ignore into blocos(altura,hash,endereco) values(?,?,?)",
                             (altura, hash_, endereco_quem_achou))

    @staticmethod
    def _poder(soma_dif) -> float:
        return (soma_dif or 0) * 2**32 / JANELA_PODER_S

    def carteira(self, endereco: str, agora: float) -> dict:
        with self._trava:
            soma = self._db.execute("select sum(dificuldade) from historico where endereco=? and quando>=?",
                                    (endereco, agora - JANELA_PODER_S)).fetchone()[0]
            cotas = self._db.execute("select count(*) from historico where endereco=? and quando>=?",
                                     (endereco, agora - HISTORICO_S)).fetchone()[0]
            blocos = self._db.execute("select count(*) from blocos where endereco=?", (endereco,)).fetchone()[0]
        return {"poder_hs": self._poder(soma), "cotas_1h": cotas, "blocos": blocos}

    def placas(self, endereco: str, agora: float) -> list[dict]:
        with self._trava:
            linhas = self._db.execute(
                "select placa, sum(case when quando>=? then dificuldade else 0 end), max(quando), count(*) from historico "
                "where endereco=? group by placa order by placa", (agora - JANELA_PODER_S, endereco)).fetchall()
        # cotas = respostas aceitas guardadas na janela de divisão (o painel usa no presente de boas-vindas)
        return [{"placa": p, "poder_hs": self._poder(s), "ultima_cota": u, "cotas": n} for p, s, u, n in linhas]

    def ativos(self, agora: float, conectados: set | None = None) -> list[dict]:
        """Quem está minerando agora, por endereço: uma entrada por placa, só com o tipo (o nome é privado).
        Conta a placa com conexão aberta (`conectados` = {(endereco, placa)}) ou que respondeu nos últimos ATIVO_S;
        o poder continua estimado com os últimos 10 min. Sem isso, um aparelho desligado seguia "minerando" por 10 min."""
        with self._trava:
            linhas = self._db.execute(
                "select endereco, placa, sum(dificuldade), count(*), min(quando), max(quando) from historico where quando>=? "
                "group by endereco, placa order by endereco", (agora - JANELA_PODER_S,)).fetchall()
        grupos: dict[str, list] = {}
        for endereco, placa, soma, n, desde, ultima in linhas:
            if not ((conectados is not None and (endereco, placa) in conectados) or ultima >= agora - ATIVO_S):
                continue
            grupos.setdefault(endereco, []).append({"tipo": tipo_de_aparelho(placa), "poder_hs": self._poder(soma),
                                                    "cotas": n, "desde": desde})
        return [{"endereco": e, "placas": sorted(p, key=lambda x: -x["poder_hs"])} for e, p in grupos.items()]

    def totais(self, agora: float) -> dict:
        with self._trava:
            soma, mineradores = self._db.execute(
                "select sum(dificuldade), count(distinct endereco) from historico where quando>=?",
                (agora - JANELA_PODER_S,)).fetchone()
            blocos = self._db.execute("select count(*) from blocos").fetchone()[0]
        return {"poder_hs": self._poder(soma), "mineradores": mineradores, "blocos": blocos}
