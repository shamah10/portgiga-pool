import asyncio
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ptgpool.cabecalho import alvo_de_dificuldade, hash_como_int, pow_hash
from ptgpool.endereco import codificar
from testes.test_integracao import CLI, PORTGIGAD, BaseIntegracao

RAIZ = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ptgminer", RAIZ / "minerador-pc/ptgminer.py")
ptgminer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ptgminer)

CAB76 = bytes((i * 7 + 3) & 0xFF for i in range(76))
ALVO = alvo_de_dificuldade(1e-6)


def primeiro_nonce_python():
    n = 0
    while hash_como_int(pow_hash(CAB76 + n.to_bytes(4, "little"))) > ALVO:
        n += 1
    return n


class TestNucleo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.esperado = primeiro_nonce_python()

    def test_c_e_python_acham_o_mesmo_nonce(self):
        with tempfile.TemporaryDirectory() as d:
            varrer, tipo = ptgminer.obter_varredor(cache=d)
            self.assertEqual(tipo, "C")
            self.assertEqual(varrer(CAB76, ALVO, 0, self.esperado + 100), self.esperado)
            self.assertIsNone(varrer(CAB76, ALVO, self.esperado + 1, 1))
            self.assertEqual(varrer(CAB76, ALVO, self.esperado, 1), self.esperado)

    def test_sem_compilador_usa_hashlib(self):
        with tempfile.TemporaryDirectory() as d:
            varrer, tipo = ptgminer.obter_varredor(cc=None, cache=d)
            self.assertEqual(tipo, "python")
            self.assertEqual(varrer(CAB76, ALVO, 0, self.esperado + 100), self.esperado)

    def test_cabecalho_do_notify_igual_ao_pool(self):
        import json
        v = json.loads((RAIZ / "web/vetores.json").read_text())
        cab = ptgminer.cabecalho_do_notify(v["notify"], bytes.fromhex(v["en1"]), bytes.fromhex(v["en2"]), v["ntime"],
                                           v["nonce"])
        self.assertEqual(cab.hex(), v["cabecalho"])
        self.assertEqual(ptgminer.alvo_de_dificuldade(v["dif"]), int(v["alvo"], 16))


@unittest.skipUnless(PORTGIGAD.exists() and CLI.exists(), f"portgigad não encontrado em {PORTGIGAD}")
class TestMineradorNoPool(BaseIntegracao):
    async def test_minera_bloco_no_pool_de_verdade(self):
        c = codificar("bcrt", 0, bytes([2]) * 20)
        antes = self.cli("getblockcount")
        proc = subprocess.Popen([sys.executable, str(RAIZ / "minerador-pc/ptgminer.py"), "-o", f"127.0.0.1:{self.ps}",
                                 "-u", c + ".pc", "-t", "2"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for _ in range(200):
                if self.cli("getblockcount") >= antes + 2:
                    break
                await asyncio.sleep(0.1)
        finally:
            proc.terminate()
            try:
                saida = proc.communicate(timeout=10)[0].decode()
            except subprocess.TimeoutExpired:
                proc.kill()
                saida = "(não saiu com SIGTERM) " + proc.communicate()[0].decode()
        topo = self.cli("getblockcount")
        self.assertNotIn("não saiu", saida)
        self.assertGreaterEqual(topo, antes + 2, saida)
        saidas, _ = self.coinbase(topo)
        self.assertIn(c, saidas)


if __name__ == "__main__":
    unittest.main()


class TestVarredura(unittest.TestCase):
    def setUp(self):
        import json
        self.v = json.loads((RAIZ / "web/vetores.json").read_text())

    def test_mudar_dificuldade_nao_volta_ao_comeco(self):
        var = ptgminer.Varredura(0, 1, ptgminer._varrer_python, bloco=1000)
        var.aplicar(("trab", self.v["notify"], bytes.fromhex(self.v["en1"]), 1.0))   # dif 1: sem cotas em 5000 nonces
        for _ in range(5):
            var.passo()
        pos = (var.en2, var.nonce)
        self.assertEqual(pos, (0, 5000))
        var.aplicar(("dif", 2.0))
        self.assertEqual((var.en2, var.nonce), pos)
        self.assertEqual(var.alvo, ptgminer.alvo_de_dificuldade(2.0))

    def test_trabalho_novo_volta_ao_comeco(self):
        var = ptgminer.Varredura(1, 4, ptgminer._varrer_python, bloco=1000)
        var.aplicar(("trab", self.v["notify"], bytes.fromhex(self.v["en1"]), 1e-9))
        var.passo()
        var.aplicar(("trab", self.v["notify"], bytes.fromhex(self.v["en1"]), 1e-9))
        self.assertEqual((var.en2, var.nonce), (1, 0))

    def test_passo_acha_a_cota_do_vetor(self):
        v = self.v
        var = ptgminer.Varredura(0, 1, ptgminer._varrer_python, bloco=v["nonce"] + 10)
        n = list(v["notify"])
        n[7] = f"{v['ntime']:08x}"       # o vetor usa ntime do notify + 5
        var.aplicar(("trab", n, bytes.fromhex(v["en1"]), v["dif"]))
        var.en2 = int(v["en2"], 16)
        var._preparar()
        achados = var.passo()
        self.assertIn((n[0], v["en2"], n[7], f"{v['nonce']:08x}"), achados)
