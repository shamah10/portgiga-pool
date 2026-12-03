"""Endereços bech32/bech32m (BIP173/BIP350) da rede nova -> scriptPubKey. Sem dependências."""
import re

_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32, _BECH32M = 1, 0x2BC830A3
MSG_ANTIGO = "endereço da rede antiga: registre o endereço novo no painel"
_ANTIGO = re.compile(r"^ptg1[0-9a-f]{38}$")


class EnderecoInvalido(ValueError):
    pass


def _polymod(valores):
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in valores:
        topo = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if ((topo >> i) & 1) else 0
    return chk


def _expandir(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _converter(dados, de, para):
    acc = bits = 0
    saida = []
    maxv = (1 << para) - 1
    for v in dados:
        acc = (acc << de) | v
        bits += de
        while bits >= para:
            bits -= para
            saida.append((acc >> bits) & maxv)
    if bits >= de or ((acc << (para - bits)) & maxv):
        return None
    return saida


def script_de_endereco(endereco: str, hrp: str) -> bytes:
    if not isinstance(endereco, str) or not 8 <= len(endereco) <= 90:
        raise EnderecoInvalido("endereço inválido")
    if _ANTIGO.match(endereco):
        raise EnderecoInvalido(MSG_ANTIGO)
    if endereco.lower() != endereco and endereco.upper() != endereco:
        raise EnderecoInvalido("endereço inválido")
    e = endereco.lower()
    pos = e.rfind("1")
    if pos < 1 or pos + 7 > len(e) or any(c not in _CHARSET for c in e[pos + 1:]):
        raise EnderecoInvalido("endereço inválido")
    if e[:pos] != hrp:
        raise EnderecoInvalido(f"endereço de outra rede (esperado {hrp}1…)")
    dados = [_CHARSET.index(c) for c in e[pos + 1:]]
    const = _polymod(_expandir(hrp) + dados)
    versao = dados[0]
    if const != (_BECH32 if versao == 0 else _BECH32M):
        raise EnderecoInvalido("endereço inválido (confira se não faltou ou trocou alguma letra)")
    prog = _converter(dados[1:-6], 5, 8)
    if prog is None or not 2 <= len(prog) <= 40 or versao > 16:
        raise EnderecoInvalido("endereço inválido")
    if versao == 0 and len(prog) not in (20, 32):
        raise EnderecoInvalido("endereço inválido")
    op = 0 if versao == 0 else 0x50 + versao
    return bytes([op, len(prog)]) + bytes(prog)


def separar_usuario(usuario: str) -> tuple[str, str]:
    endereco, _, placa = usuario.partition(".")
    placa = placa.strip()[:32] or "placa"
    return endereco.strip(), placa


def codificar(hrp: str, versao: int, programa: bytes) -> str:
    dados = [versao] + _converter_completar(programa)
    const = _BECH32 if versao == 0 else _BECH32M
    pm = _polymod(_expandir(hrp) + dados + [0] * 6) ^ const
    return hrp + "1" + "".join(_CHARSET[d] for d in dados + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def _converter_completar(programa: bytes) -> list[int]:
    acc = bits = 0
    saida = []
    for v in programa:
        acc = (acc << 8) | v
        bits += 8
        while bits >= 5:
            bits -= 5
            saida.append((acc >> bits) & 31)
    if bits:
        saida.append((acc << (5 - bits)) & 31)
    return saida
