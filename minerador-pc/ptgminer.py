#!/usr/bin/env python3
"""Minerador de PC da Portgiga (Stratum). Uso:

    python3 ptgminer.py -o ENDERECO_DO_POOL:3333 -u SEU_ENDERECO_ptg1q.NOME -t THREADS

Na primeira execução compila nucleo.c (precisa de um compilador C, como o `cc`/`gcc`). Sem compilador ele
funciona com o hashlib do Python, bem mais devagar.
"""
import argparse
import asyncio
import ctypes
import hashlib
import json
import multiprocessing as mp
import os
import queue
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
PREFIXO = b"PTG\x01"
DIF1 = 0xFFFF << 208


# ------------------------------------------------------------------ cabeçalho (mesmas regras do pool)
def sha256d(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def alvo_de_dificuldade(d: float) -> int:
    if d == int(d):
        return DIF1 // int(d)
    escala = 10 ** 12
    return min(DIF1 * escala // max(1, round(d * escala)), (1 << 256) - 1)


def _trocar(b: bytes) -> bytes:
    return b"".join(b[i:i + 4][::-1] for i in range(0, len(b), 4))


def cabecalho_do_notify(n: list, en1: bytes, en2: bytes, ntime: int, nonce: int) -> bytes:
    _, prev, c1, c2, ramo, ver, nbits = n[:7]
    raiz = sha256d(bytes.fromhex(c1) + en1 + en2 + bytes.fromhex(c2))
    for r in ramo:
        raiz = sha256d(raiz + bytes.fromhex(r))
    return (struct.pack("<I", int(ver, 16)) + _trocar(bytes.fromhex(prev)) + raiz
            + struct.pack("<III", ntime, int(nbits, 16), nonce))


# ------------------------------------------------------------------ núcleo (C ou hashlib)
def _varrer_python(cab76: bytes, alvo: int, inicio: int, quantos: int):
    base = hashlib.sha256(PREFIXO + cab76[:60])
    resto = cab76[60:]
    for nonce in range(inicio, min(inicio + quantos, 1 << 32)):
        c = base.copy()
        c.update(resto + nonce.to_bytes(4, "little"))
        if int.from_bytes(hashlib.sha256(c.digest()).digest(), "little") <= alvo:
            return nonce
    return None


def obter_varredor(cc: str | None = shutil.which("cc") or shutil.which("gcc"), cache: str | None = None):
    """Devolve (varrer, "C" | "python"). varrer(cab76, alvo, inicio, quantos) -> nonce ou None."""
    fonte = AQUI / "nucleo.c"
    cache = Path(cache or os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ptgminer"
    so = cache / f"nucleo-{hashlib.sha256(fonte.read_bytes()).hexdigest()[:12]}.so"
    if cc and not so.exists():
        cache.mkdir(parents=True, exist_ok=True)
        tmp = so.with_suffix(f".{os.getpid()}.tmp")
        r = subprocess.run([cc, "-O3", "-march=native", "-shared", "-fPIC", "-o", str(tmp), str(fonte)],
                           capture_output=True)
        if r.returncode != 0:   # alguns compiladores não aceitam -march=native
            r = subprocess.run([cc, "-O3", "-shared", "-fPIC", "-o", str(tmp), str(fonte)], capture_output=True)
        if r.returncode == 0:
            os.replace(tmp, so)
    if not cc or not so.exists():
        return _varrer_python, "python"
    lib = ctypes.CDLL(str(so))
    lib.ptg_varrer.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.POINTER(ctypes.c_uint32)]
    lib.ptg_varrer.restype = ctypes.c_int

    def varrer(cab76: bytes, alvo: int, inicio: int, quantos: int):
        quantos = min(quantos, (1 << 32) - inicio)
        achado = ctypes.c_uint32()
        if lib.ptg_varrer(cab76, alvo.to_bytes(32, "little"), inicio, quantos, ctypes.byref(achado)):
            return achado.value
        return None

    return varrer, "C"


# ------------------------------------------------------------------ trabalhadores
class Varredura:
    """Estado de um trabalhador: em que extranonce2 e nonce ele está. Mudar só a dificuldade não volta ao começo."""

    def __init__(self, i: int, total: int, varrer, bloco: int):
        self.i, self.total, self.varrer, self.bloco = i, total, varrer, bloco
        self.notify = None
        self.alvo = None
        self.en2 = i
        self.nonce = 0
        self.feitos = 0

    def _preparar(self):
        self.cab76 = cabecalho_do_notify(self.notify, self.en1, struct.pack(">I", self.en2 & 0xFFFFFFFF),
                                         int(self.notify[7], 16), 0)[:76]

    def aplicar(self, msg):
        if msg[0] == "dif":
            self.alvo = alvo_de_dificuldade(msg[1])
            return
        _, self.notify, self.en1, dif = msg
        self.alvo = alvo_de_dificuldade(dif)
        self.en2, self.nonce = self.i, 0
        self._preparar()

    def passo(self) -> list:
        """Varre um bloco de nonces; devolve as cotas achadas (job, en2, ntime, nonce) em hex."""
        achados = []
        fim = min(self.nonce + self.bloco, 1 << 32)
        while self.nonce < fim:
            r = self.varrer(self.cab76, self.alvo, self.nonce, fim - self.nonce)
            if r is None:
                self.feitos += fim - self.nonce
                self.nonce = fim
                break
            achados.append((self.notify[0], f"{self.en2 & 0xFFFFFFFF:08x}", self.notify[7], f"{r:08x}"))
            self.feitos += r - self.nonce + 1
            self.nonce = r + 1
            break       # uma cota por vez: volta a olhar a fila (com dificuldade baixa quase todo nonce é cota)
        if self.nonce >= 1 << 32:       # acabou o espaço deste extranonce2: passa para o próximo
            self.en2 += self.total
            self.nonce = 0
            self._preparar()
        return achados


def trabalhador(i: int, total: int, fila: mp.Queue, resultados: mp.Queue, contagem, usar_c: bool):
    signal.signal(signal.SIGINT, signal.SIG_IGN)      # quem para os trabalhadores é o programa principal
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    varrer, tipo = obter_varredor() if usar_c else (_varrer_python, "python")
    pai = os.getppid()
    var = Varredura(i, total, varrer, 1 << 20 if tipo == "C" else 1 << 13)
    while True:
        if os.getppid() != pai:          # o programa principal morreu: para também
            os._exit(0)
        try:
            msg = fila.get(timeout=1) if var.notify is None else fila.get_nowait()
            if msg is None:
                os._exit(0)
            var.aplicar(msg)
            continue                     # aplica todas as mensagens pendentes antes de varrer
        except queue.Empty:
            pass
        if var.notify is None or var.alvo is None:
            continue
        antes = var.feitos
        for cota in var.passo():
            resultados.put(cota)
        contagem[i] += var.feitos - antes


# ------------------------------------------------------------------ Stratum
class Minerador:
    def __init__(self, host, porta, usuario, threads, usar_c):
        self.host, self.porta, self.usuario = host, porta, usuario
        self.threads = threads
        self.filas = [mp.Queue() for _ in range(threads)]
        self.resultados = mp.Queue()
        self.contagem = mp.Array("Q", threads, lock=False)
        self.procs = [mp.Process(target=trabalhador, args=(i, threads, self.filas[i], self.resultados, self.contagem,
                                                           usar_c), daemon=True) for i in range(threads)]
        self.notify = None
        self.dif = None
        self.en1 = None
        self.aceitas = self.recusadas = 0
        self._id = 10
        self.espera_reconectar = 5.0
        self._cotas = None      # asyncio.Queue alimentada por uma única thread que lê `resultados`

    def _distribuir(self, so_dificuldade=False):
        if self.notify and self.dif and self.en1 is not None:
            msg = ("dif", self.dif) if so_dificuldade else ("trab", self.notify, self.en1, self.dif)
            for f in self.filas:
                f.put(msg)

    def _ler_resultados(self, loop):
        """Thread única do programa: passa as cotas dos trabalhadores para o asyncio. Nenhuma cota fica presa
        numa leitura de uma conexão que já caiu."""
        while True:
            try:
                cota = self.resultados.get(timeout=0.5)
            except queue.Empty:
                continue
            except (EOFError, OSError):
                return
            try:
                loop.call_soon_threadsafe(self._cotas.put_nowait, cota)
            except RuntimeError:        # o loop já fechou
                return

    async def _enviar_cotas(self, w):
        while True:
            job, en2, ntime, nonce = await self._cotas.get()
            if not self.notify or job != self.notify[0]:
                continue
            self._id += 1
            w.write((json.dumps({"id": self._id, "method": "mining.submit",
                                 "params": [self.usuario, job, en2, ntime, nonce]}) + "\n").encode())
            await w.drain()

    async def _velocidade(self):
        ultimo, t0 = sum(self.contagem), time.time()
        while True:
            await asyncio.sleep(10)
            agora, t = sum(self.contagem), time.time()
            hs = (agora - ultimo) / (t - t0)
            ultimo, t0 = agora, t
            print(f"{hs / 1e6:.2f} MH/s | cotas aceitas {self.aceitas} | recusadas {self.recusadas}", flush=True)

    async def sessao(self):
        r, w = await asyncio.open_connection(self.host, self.porta, limit=1 << 16)
        w.write(b'{"id":1,"method":"mining.subscribe","params":["ptgminer/1.0"]}\n')
        w.write((json.dumps({"id": 2, "method": "mining.authorize", "params": [self.usuario, "x"]}) + "\n").encode())
        await w.drain()
        tarefas = [asyncio.create_task(self._enviar_cotas(w))]
        try:
            while True:
                linha = await r.readline()
                if not linha:
                    raise ConnectionError("o pool fechou a conexão")
                m = json.loads(linha)
                metodo = m.get("method")
                if metodo == "mining.notify":
                    self.notify = m["params"]
                    self._distribuir()
                elif metodo == "mining.set_difficulty":
                    self.dif = float(m["params"][0])
                    self._distribuir(so_dificuldade=True)   # mesma posição, só o alvo muda
                elif m.get("id") == 1 and m.get("result"):
                    self.en1 = bytes.fromhex(m["result"][1])
                elif m.get("id") == 2:
                    if not m.get("result"):
                        erro = (m.get("error") or [0, "recusado"])[1]
                        print(f"o pool recusou o endereço: {erro}", flush=True)
                        sys.exit(2)
                    print("conectado ao pool, minerando…", flush=True)
                elif m.get("id", 0) > 10:
                    if m.get("result") is True:
                        self.aceitas += 1
                    else:
                        self.recusadas += 1
                        print(f"cota recusada: {(m.get('error') or [0, '?'])[1]}", flush=True)
        finally:
            for t in tarefas:
                t.cancel()
            w.close()

    async def rodar(self):
        for p in self.procs:
            p.start()
        self._cotas = asyncio.Queue()
        threading.Thread(target=self._ler_resultados, args=(asyncio.get_running_loop(),), daemon=True).start()
        asyncio.create_task(self._velocidade())
        while True:
            try:
                await self.sessao()
            except (OSError, ConnectionError, ValueError) as e:
                print(f"sem conexão com o pool ({e}); tentando de novo em {self.espera_reconectar:g} s", flush=True)
                self.notify = None
                await asyncio.sleep(self.espera_reconectar)


def main():
    p = argparse.ArgumentParser(description="Minerador de PC da Portgiga (Stratum)")
    p.add_argument("-o", "--pool", required=True, help="endereço:porta do pool, ex.: 1.2.3.4:3333")
    p.add_argument("-u", "--usuario", required=True, help="seu endereço ptg1q… (opcional: .nome_da_maquina)")
    p.add_argument("-t", "--threads", type=int, default=os.cpu_count() or 1)
    a = p.parse_args()
    host, _, porta = a.pool.replace("stratum+tcp://", "").rpartition(":")
    _, tipo = obter_varredor()
    if tipo == "python":
        print("aviso: sem compilador C; minerando com o Python (bem mais devagar). Instale o gcc para acelerar.")
    print(f"núcleo {tipo}, {a.threads} threads, pool {host}:{porta}", flush=True)
    def sair(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, sair)
    m = Minerador(host, int(porta), a.usuario, a.threads, tipo == "C")
    codigo = 0
    try:
        asyncio.run(m.rodar())
    except KeyboardInterrupt:
        pass
    except SystemExit as e:     # ex.: o pool recusou o endereço (código 2)
        codigo = e.code if isinstance(e.code, int) else 1
    finally:
        for p in m.procs:
            if p.is_alive():
                p.terminate()
        sys.stdout.flush()
        os._exit(codigo)     # sem esperar a thread que lê as cotas


if __name__ == "__main__":
    main()
