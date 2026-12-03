"""Cliente Stratum mínimo para testes: monta o cabeçalho a partir do notify (independente do pool) e acha cotas."""
import asyncio
import json
import struct

from ptgpool.cabecalho import (alvo_de_dificuldade, anterior_de_stratum, hash_como_int, montar_cabecalho, pow_hash,
                               raiz_merkle, sha256d)


def cabecalho_do_notify(n: list, en1: bytes, en2: bytes, ntime: int, nonce: int) -> bytes:
    _, prev, c1, c2, ramo, ver, nbits, _ntime, _ = n
    txid = sha256d(bytes.fromhex(c1) + en1 + en2 + bytes.fromhex(c2))
    raiz = raiz_merkle(txid, [bytes.fromhex(r) for r in ramo])
    return montar_cabecalho(int(ver, 16), anterior_de_stratum(prev), raiz, ntime, int(nbits, 16), nonce)


def resolver(n: list, en1: bytes, en2: bytes, dif: float, inicio: int = 0) -> tuple[int, int, bytes]:
    alvo = alvo_de_dificuldade(dif)
    ntime = int(n[7], 16)
    nonce = inicio
    while True:
        h = cabecalho_do_notify(n, en1, en2, ntime, nonce)
        if hash_como_int(pow_hash(h)) <= alvo:
            return ntime, nonce, h
        nonce += 1


class Cliente:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self._id = 0
        self.notify = None
        self.notifies = []
        self.dif = None
        self.difs = []
        self.en1 = None
        self.en2_tam = None
        self.respostas = {}

    @classmethod
    async def conectar(cls, host, porta):
        r, w = await asyncio.open_connection(host, porta)
        return cls(r, w)

    async def _ler_uma(self, tempo=5):
        linha = await asyncio.wait_for(self.r.readline(), tempo)
        if not linha:
            raise ConnectionError("conexão fechada")
        m = json.loads(linha)
        if m.get("method") == "mining.notify":
            self.notify = m["params"]
            self.notifies.append(m["params"])
        elif m.get("method") == "mining.set_difficulty":
            self.dif = m["params"][0]
            self.difs.append(self.dif)
        elif "id" in m and m.get("method") is None:
            self.respostas[m["id"]] = m
        return m

    async def chamar(self, metodo, params, tempo=5):
        self._id += 1
        i = self._id
        self.w.write((json.dumps({"id": i, "method": metodo, "params": params}) + "\n").encode())
        await self.w.drain()
        while i not in self.respostas:
            await self._ler_uma(tempo)
        return self.respostas.pop(i)

    async def esperar(self, cond, tempo=5):
        fim = asyncio.get_running_loop().time() + tempo
        while not cond():
            await self._ler_uma(max(0.01, fim - asyncio.get_running_loop().time()))

    async def iniciar(self, usuario):
        r = await self.chamar("mining.subscribe", ["teste/1.0"])
        self.en1 = bytes.fromhex(r["result"][1])
        self.en2_tam = r["result"][2]
        a = await self.chamar("mining.authorize", [usuario, "x"])
        if a["result"]:
            await self.esperar(lambda: self.notify is not None and self.dif is not None)
        return a

    async def minerar_cota(self, usuario, en2=0, inicio=0, dif=None):
        en2b = struct.pack(">I", en2)
        ntime, nonce, h = resolver(self.notify, self.en1, en2b, dif or self.dif, inicio)
        r = await self.chamar("mining.submit", [usuario, self.notify[0], en2b.hex(), f"{ntime:08x}", f"{nonce:08x}"])
        return r, (en2b.hex(), f"{ntime:08x}", f"{nonce:08x}")

    def fechar(self):
        self.w.close()
