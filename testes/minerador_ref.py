"""Minerador Stratum de referência em Python puro (lento, só para testes)."""
import asyncio
import struct

from testes.cliente_stratum import Cliente


async def _drenar(c: Cliente):
    while True:
        try:
            await c._ler_uma(0.05)
        except asyncio.TimeoutError:
            return


async def minerar_cotas(c: Cliente, usuario: str, cotas: int, en2_inicio: int = 0) -> int:
    """Manda `cotas` cotas aceitas por uma conexão já iniciada. Devolve o próximo en2 livre."""
    en2 = en2_inicio
    aceitas = 0
    while aceitas < cotas:
        await _drenar(c)
        r, _ = await c.minerar_cota(usuario, en2=en2)
        en2 += 1
        if r.get("result") is True:
            aceitas += 1
        elif r.get("error") and r["error"][0] in (21, 22, 23):
            continue            # trabalho trocou no meio: pega o novo e segue
        else:
            raise RuntimeError(f"cota recusada: {r}")
    return en2


async def minerar_ate(host: str, porta: int, usuario: str, cotas: int):
    c = await Cliente.conectar(host, porta)
    try:
        a = await c.iniciar(usuario)
        if not a.get("result"):
            raise RuntimeError(f"authorize recusado: {a}")
        await minerar_cotas(c, usuario, cotas)
    finally:
        c.fechar()
