"""Integração com o portgigad de verdade (regtest). Pulado se o binário não existir."""
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from testes.cliente_stratum import Cliente
from testes.minerador_ref import minerar_cotas

RAIZ = Path(__file__).resolve().parent.parent
PORTGIGAD = Path(os.environ.get("PORTGIGAD", Path.home() / "projetos/portgiga-core/build/bin/portgigad"))
CLI = PORTGIGAD.with_name("portgiga-cli")
A = "bcrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kygt080"
B = "bcrt1qqqqsyqcyq5rqwzqfpg9scrgwpugpzysnzs23v9ccrydpk8qarc0scjhmyt"


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(PORTGIGAD.exists() and CLI.exists(), f"portgigad não encontrado em {PORTGIGAD}")
class BaseIntegracao(unittest.IsolatedAsyncioTestCase):
    def _no(self):
        self.no_proc = subprocess.Popen(
            [str(PORTGIGAD), "-regtest", f"-datadir={self.dir}", f"-port={self.p2p}", f"-rpcport={self.rpc}",
             "-listen=0", "-fallbackfee=0.0001", "-printtoconsole=0"], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        for _ in range(300):
            try:
                self.cli("getblockcount")
                return
            except subprocess.CalledProcessError:
                time.sleep(0.1)
        raise RuntimeError("portgigad não subiu")

    def cli(self, *args):
        out = subprocess.run([str(CLI), "-regtest", f"-datadir={self.dir}", f"-rpcport={self.rpc}", *map(str, args)],
                             check=True, capture_output=True, text=True).stdout.strip()
        try:
            return json.loads(out)
        except ValueError:
            return out

    def parar_no(self):
        self.cli("stop")
        self.no_proc.wait(30)

    async def asyncSetUp(self):
        self.dir = tempfile.mkdtemp(prefix="ptgpool-")
        self.p2p, self.rpc = porta_livre(), porta_livre()
        self._no()
        self.cli("generatetoaddress", 101, A)
        self.ps, self.pw, self.ph = porta_livre(), porta_livre(), porta_livre()
        self.log = open(os.path.join(self.dir, "pool.log"), "w")
        self.pool = subprocess.Popen(
            [sys.executable, "-m", "ptgpool", "--rpc", f"http://127.0.0.1:{self.rpc}",
             "--cookie", os.path.join(self.dir, "regtest", ".cookie"), "--rede", "regtest",
             "--dados", os.path.join(self.dir, "pool"), "--host", "127.0.0.1", "--porta-stratum", str(self.ps),
             "--porta-ws", str(self.pw), "--porta-http", str(self.ph), "--fator-janela", "1000"],
            cwd=RAIZ, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.ps), 0.2).close()
                break
            except OSError:
                await asyncio.sleep(0.1)
        self.clientes = []

    async def asyncTearDown(self):
        for c in self.clientes:
            c.fechar()
        self.pool.terminate()
        try:
            self.pool.wait(10)
        except subprocess.TimeoutExpired:
            self.pool.kill()
        self.log.close()
        try:
            self.parar_no()
        except Exception:
            self.no_proc.kill()
        if os.environ.get("PTGPOOL_LOG"):
            shutil.copy(os.path.join(self.dir, "pool.log"), os.environ["PTGPOOL_LOG"])
        shutil.rmtree(self.dir, ignore_errors=True)

    async def cliente(self, usuario):
        c = await Cliente.conectar("127.0.0.1", self.ps)
        self.clientes.append(c)
        a = await c.iniciar(usuario)
        self.assertTrue(a["result"], a)
        return c

    def coinbase(self, altura):
        bloco = self.cli("getblock", self.cli("getblockhash", altura), 2)
        return {v["scriptPubKey"].get("address"): round(v["value"] * 10**8) for v in bloco["tx"][0]["vout"]}, bloco



@unittest.skipUnless(PORTGIGAD.exists() and CLI.exists(), f"portgigad não encontrado em {PORTGIGAD}")
class TestIntegracao(BaseIntegracao):
    async def test_dois_mineradores_dividem_o_bloco(self):
        ca, cb = await self.cliente(A + ".a"), await self.cliente(B + ".b")
        inicio = self.cli("getblockcount")
        ea = eb = 0
        for _ in range(3):
            ea = await minerar_cotas(ca, A, 3, ea)
            eb = await minerar_cotas(cb, B, 1, eb)
        topo = self.cli("getblockcount")
        self.assertGreaterEqual(topo - inicio, 3)
        saidas, _ = self.coinbase(topo)
        stats = self.cli("getblockstats", topo)
        self.assertIn(A, saidas)
        self.assertIn(B, saidas)
        self.assertEqual(sum(saidas.values()), stats["subsidy"] + stats["totalfee"])
        self.assertGreater(saidas[A], saidas[B])

    async def test_bloco_com_transacao_segwit_aceito(self):
        self.cli("createwallet", "t")
        end = self.cli("-rpcwallet=t", "getnewaddress", "", "bech32")
        self.cli("generatetoaddress", 101, end)
        txid = self.cli("-rpcwallet=t", "sendtoaddress", B, 1)
        c = await self.cliente(A + ".a")
        await self.parar_trabalho_e_renovar(c)
        antes = self.cli("getblockcount")
        await minerar_cotas(c, A, 1)
        await asyncio.sleep(0.5)
        self.assertEqual(self.cli("getblockcount"), antes + 1)
        _, bloco = self.coinbase(antes + 1)
        self.assertIn(txid, [t["txid"] for t in bloco["tx"]])

    async def parar_trabalho_e_renovar(self, c):
        # gera um bloco por fora: a ponta muda e o pool manda um trabalho novo (que já leva a tx do mempool)
        self.cli("generateblock", A, "[]")
        await self.esperar_ponta(c)

    async def esperar_ponta(self, c):
        # espera um trabalho montado em cima da ponta atual (o pool confere a ponta a cada 1 s)
        from ptgpool.cabecalho import prevhash_stratum
        alvo = prevhash_stratum(bytes.fromhex(self.cli("getbestblockhash"))[::-1])
        await c.esperar(lambda: c.notify[1] == alvo, 10)

    async def test_no_reinicia_e_pool_continua(self):
        c = await self.cliente(A + ".a")
        await minerar_cotas(c, A, 1)
        self.parar_no()
        await asyncio.sleep(3)
        r = await c.chamar("mining.extranonce.subscribe", [])
        self.assertIs(r["result"], True)       # conexão continua viva com o nó fora
        n = len(c.notifies)
        self._no()
        await c.esperar(lambda: len(c.notifies) > n, 10)
        self.assertIs(c.notifies[-1][8], True)
        antes = self.cli("getblockcount")
        await minerar_cotas(c, A, 1)
        await asyncio.sleep(0.5)
        self.assertEqual(self.cli("getblockcount"), antes + 1)


if __name__ == "__main__":
    unittest.main()
