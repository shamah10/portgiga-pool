"""Um trabalho Stratum montado a partir do getblocktemplate do nó."""
import struct
from dataclasses import dataclass, field

from .cabecalho import alvo_de_nbits, montar_cabecalho, prevhash_stratum, raiz_merkle, ramo_merkle
from .coinbase import Coinbase, varint


@dataclass
class Trabalho:
    id: str
    altura: int
    versao: int
    anterior_interno: bytes
    nbits: int
    ntime: int
    mintime: int
    alvo_rede: int
    coinbase: Coinbase
    ramo: list[bytes]
    txs: list[bytes]
    epoca: int = 0
    geracao: int = 0
    dono: object = field(default=None, repr=False)   # sessão dona (trabalho próprio com janela vazia)

    @classmethod
    def de_modelo(cls, modelo: dict, saidas: list[tuple[bytes, int]], id_trabalho: str) -> "Trabalho":
        txids = [bytes(32)] + [bytes.fromhex(t["txid"])[::-1] for t in modelo.get("transactions", [])]
        compromisso = modelo.get("default_witness_commitment")
        nbits = int(modelo["bits"], 16)
        return cls(
            id=id_trabalho,
            altura=modelo["height"],
            versao=modelo["version"],
            anterior_interno=bytes.fromhex(modelo["previousblockhash"])[::-1],
            nbits=nbits,
            ntime=modelo["curtime"],
            mintime=modelo.get("mintime", 0),
            alvo_rede=int(modelo["target"], 16) if "target" in modelo else alvo_de_nbits(nbits),
            coinbase=Coinbase(modelo["height"], saidas, bytes.fromhex(compromisso) if compromisso else None),
            ramo=ramo_merkle(txids),
            txs=[bytes.fromhex(t["data"]) for t in modelo.get("transactions", [])],
        )

    def notify(self, clean: bool) -> list:
        c1, c2 = self.coinbase.partes()
        return [self.id, prevhash_stratum(self.anterior_interno), c1, c2, [r.hex() for r in self.ramo],
                struct.pack(">I", self.versao & 0xFFFFFFFF).hex(), struct.pack(">I", self.nbits).hex(),
                struct.pack(">I", self.ntime).hex(), clean]

    def cabecalho(self, en1: bytes, en2: bytes, ntime: int, nonce: int, versao: int | None = None) -> bytes:
        raiz = raiz_merkle(self.coinbase.txid(en1, en2), self.ramo)
        return montar_cabecalho(self.versao if versao is None else versao, self.anterior_interno, raiz, ntime,
                                self.nbits, nonce)

    def montar_bloco(self, en1: bytes, en2: bytes, ntime: int, nonce: int) -> bytes:
        return (self.cabecalho(en1, en2, ntime, nonce) + varint(1 + len(self.txs))
                + self.coinbase.serializar_com_witness(en1, en2) + b"".join(self.txs))
