"""Coinbase do pool, dividida em coinb1/coinb2 em volta dos 8 bytes de extranonce (Stratum v1)."""
import struct

from .cabecalho import sha256d


def varint(n: int) -> bytes:
    if n < 0xFD:
        return bytes([n])
    if n <= 0xFFFF:
        return b"\xfd" + struct.pack("<H", n)
    if n <= 0xFFFFFFFF:
        return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)


def push(dados: bytes) -> bytes:
    if len(dados) > 75:
        raise ValueError("push grande demais")
    return bytes([len(dados)]) + dados


def altura_script(altura: int) -> bytes:
    """Igual a CScript() << nHeight do nó."""
    if altura == 0:
        return b"\x00"
    if 1 <= altura <= 16:
        return bytes([0x50 + altura])
    b = bytearray()
    n = altura
    while n:
        b.append(n & 0xFF)
        n >>= 8
    if b[-1] & 0x80:
        b.append(0)
    return push(bytes(b))


class Coinbase:
    VERSAO = 2
    TAM_EXTRANONCE = 8

    def __init__(self, altura: int, saidas: list[tuple[bytes, int]], compromisso_witness: bytes | None,
                 marca: bytes = b"/Portgiga pool/"):
        self.altura = altura
        self.saidas = list(saidas)
        self.compromisso = compromisso_witness
        self._sig1 = altura_script(altura) + bytes([self.TAM_EXTRANONCE])
        self._sig2 = push(marca)
        if len(self._sig1) + self.TAM_EXTRANONCE + len(self._sig2) > 100:
            raise ValueError("scriptSig do coinbase passa de 100 bytes")

    def _antes(self) -> bytes:
        tam = len(self._sig1) + self.TAM_EXTRANONCE + len(self._sig2)
        return (struct.pack("<i", self.VERSAO) + b"\x01" + bytes(32) + b"\xff\xff\xff\xff"
                + varint(tam) + self._sig1)

    def _saidas(self) -> bytes:
        todas = list(self.saidas)
        if self.compromisso:
            todas.append((self.compromisso, 0))
        b = varint(len(todas))
        for script, valor in todas:
            b += struct.pack("<q", valor) + varint(len(script)) + script
        return b

    def _depois(self) -> bytes:
        return self._sig2 + b"\xff\xff\xff\xff" + self._saidas()

    def partes(self) -> tuple[str, str]:
        return self._antes().hex(), (self._depois() + bytes(4)).hex()

    def _sem_witness(self, en1: bytes, en2: bytes) -> bytes:
        if len(en1) + len(en2) != self.TAM_EXTRANONCE:
            raise ValueError("extranonce tem 8 bytes")
        return self._antes() + en1 + en2 + self._depois() + bytes(4)

    def txid(self, en1: bytes, en2: bytes) -> bytes:
        return sha256d(self._sem_witness(en1, en2))

    def serializar_com_witness(self, en1: bytes, en2: bytes) -> bytes:
        if not self.compromisso:
            return self._sem_witness(en1, en2)
        corpo = self._sem_witness(en1, en2)
        return (corpo[:4] + b"\x00\x01" + corpo[4:-4] + b"\x01\x20" + bytes(32) + corpo[-4:])
