"""Pool Portgiga: python3 -m ptgpool --rpc http://127.0.0.1:9787 --cookie ~/.portgiga/.cookie"""
import argparse
import asyncio
import logging
import os
import signal

from .divisao import Janela
from .http import ServidorHTTP
from .no import ErroRPC, No, NoForaDoAr
from .stratum import ServidorStratum
from .websocket import PonteWebSocket

HRP = {"main": "ptg", "test": "tptg", "regtest": "bcrt"}
log = logging.getLogger("ptgpool")


def argumentos(argv=None):
    p = argparse.ArgumentParser(prog="ptgpool", description="Pool Stratum aberto da rede Portgiga")
    p.add_argument("--rpc", default="http://127.0.0.1:9787", help="endereço RPC do portgigad")
    p.add_argument("--cookie", help="arquivo .cookie do nó (padrão ~/.portgiga/[rede]/.cookie)")
    p.add_argument("--rpcuser")
    p.add_argument("--rpcpassword")
    p.add_argument("--rede", choices=HRP, default="main")
    p.add_argument("--dados", default="dados", help="pasta onde o pool guarda a janela de cotas")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--porta-stratum", type=int, default=3333)
    p.add_argument("--porta-ws", type=int, default=3334)
    p.add_argument("--porta-http", type=int, default=3335)
    p.add_argument("--dif-inicial", type=float, default=0.0001)
    p.add_argument("--fator-janela", type=float, default=2.0, help="janela PPLNS = fator × dificuldade da rede")
    a = p.parse_args(argv)
    if not a.cookie and not a.rpcuser:
        sub = {"main": "", "test": "testnet", "regtest": "regtest"}[a.rede]
        a.cookie = os.path.join(os.path.expanduser("~/.portgiga"), sub, ".cookie")
    return a


def caminho_janela(a) -> str:
    # um banco por rede: endereços de teste nunca entram no coinbase da rede principal
    return os.path.join(a.dados, f"janela-{a.rede}.sqlite")


async def _esperar(parar: asyncio.Event, s: float):
    try:
        await asyncio.wait_for(parar.wait(), s)
    except asyncio.TimeoutError:
        pass


async def vigiar(srv: ServidorStratum, no: No, parar: asyncio.Event, intervalo=1.0, renovar=30.0, espera_erro=2.0):
    """Ponta mudou -> trabalho limpo; a cada `renovar` s, modelo novo (transações novas) sem limpar."""
    ultimo = asyncio.get_running_loop().time()
    while not parar.is_set():
        try:
            agora_ponta = await no.melhor_hash()
            agora = asyncio.get_running_loop().time()
            # compara com a ponta do trabalho atual: um bloco do próprio pool já gerou o trabalho limpo
            if agora_ponta != srv.ponta() or not srv.no_ok:
                if await srv.atualizar_trabalho(True):
                    ultimo = agora
                    log.info("trabalho novo: altura %s", srv.modelo["height"])
            elif agora - ultimo >= renovar:
                await srv.atualizar_trabalho(False)
                ultimo = agora
        except (NoForaDoAr, ErroRPC) as e:
            if srv.no_ok:
                log.warning("nó fora do ar (%s); as placas continuam conectadas, tentando de novo", e)
            srv.no_ok = False
            await _esperar(parar, espera_erro)
            continue
        except Exception:
            # defeito inesperado (banco, modelo estranho…): registra e segue; o pool não pode cair
            log.exception("erro inesperado ao renovar o trabalho; tentando de novo")
            srv.modelo = None          # força um trabalho limpo na próxima volta
            await _esperar(parar, espera_erro)
            continue
        await _esperar(parar, intervalo)


async def principal(a):
    os.makedirs(a.dados, exist_ok=True)
    no = No(a.rpc, a.rpcuser, a.rpcpassword, None if a.rpcuser else a.cookie)
    janela = Janela(caminho_janela(a), a.fator_janela)
    srv = ServidorStratum(no, janela, HRP[a.rede], a.dif_inicial)
    ponte = PonteWebSocket(srv)
    http = ServidorHTTP(janela, srv, ponte)
    await srv.iniciar(a.host, a.porta_stratum)
    await ponte.iniciar(a.host, a.porta_ws)
    await http.iniciar(a.host, a.porta_http)
    log.info("pool no ar: stratum %s:%d, websocket %d, http %d (rede %s)", a.host, a.porta_stratum, a.porta_ws,
             a.porta_http, a.rede)
    parar = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, parar.set)
    await vigiar(srv, no, parar)
    await srv.parar()
    await ponte.parar()
    await http.parar()
    janela.fechar()


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(principal(argumentos(argv)))


if __name__ == "__main__":
    main()
