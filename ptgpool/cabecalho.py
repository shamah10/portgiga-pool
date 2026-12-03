"""Cabeçalho de bloco da Portgiga: prova de trabalho com prefixo, merkle e conversões de alvo.

hash_pow = SHA256d(b"PTG\\x01" + cabeçalho de 80 bytes), lido em little-endian e comparado com o alvo.
O hash de identidade do bloco continua SHA256d(cabeçalho). Bytes "internos" = ordem em que o Bitcoin guarda.
"""
import hashlib
import struct

PREFIXO_POW = b"PTG\x01"
DIF1 = 0xFFFF << 208


def sha256d(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def pow_hash(header80: bytes) -> bytes:
    if len(header80) != 80:
        raise ValueError("o cabeçalho tem 80 bytes")
    return sha256d(PREFIXO_POW + header80)


def hash_como_int(h: bytes) -> int:
    return int.from_bytes(h, "little")


def alvo_de_nbits(nbits: int) -> int:
    expoente = nbits >> 24
    mantissa = nbits & 0x007FFFFF
    return mantissa << (8 * (expoente - 3)) if expoente > 3 else mantissa >> (8 * (3 - expoente))


def alvo_de_dificuldade(d: float) -> int:
    if d <= 0:
        raise ValueError("dificuldade precisa ser positiva")
    if d == int(d):
        return DIF1 // int(d)
    # precisão: escala para não perder bits com dificuldades pequenas
    escala = 10 ** 12
    return min(DIF1 * escala // max(1, round(d * escala)), (1 << 256) - 1)


def dificuldade_de_alvo(alvo: int) -> float:
    return DIF1 / alvo


def montar_cabecalho(versao: int, anterior_interno: bytes, merkle_interno: bytes, ntime: int, nbits: int,
                     nonce: int) -> bytes:
    if len(anterior_interno) != 32 or len(merkle_interno) != 32:
        raise ValueError("anterior e merkle têm 32 bytes")
    return (struct.pack("<I", versao & 0xFFFFFFFF) + anterior_interno + merkle_interno
            + struct.pack("<III", ntime, nbits, nonce))


def _trocar_palavras(b: bytes) -> bytes:
    return b"".join(b[i:i + 4][::-1] for i in range(0, len(b), 4))


def prevhash_stratum(anterior_interno: bytes) -> str:
    return _trocar_palavras(anterior_interno).hex()


def anterior_de_stratum(s: str) -> bytes:
    b = bytes.fromhex(s)
    if len(b) != 32:
        raise ValueError("prevhash tem 32 bytes")
    return _trocar_palavras(b)


def raiz_merkle(txid_coinbase: bytes, ramo: list[bytes]) -> bytes:
    h = txid_coinbase
    for irmao in ramo:
        h = sha256d(h + irmao)
    return h


def ramo_merkle(txids_internos: list[bytes]) -> list[bytes]:
    """Ramo do coinbase (índice 0). txids_internos[0] é o coinbase (o valor dele não importa)."""
    ramo = []
    nivel = list(txids_internos)
    while len(nivel) > 1:
        if len(nivel) % 2:
            nivel.append(nivel[-1])
        ramo.append(nivel[1])
        nivel = [sha256d(nivel[i] + nivel[i + 1]) for i in range(0, len(nivel), 2)]
    return ramo
