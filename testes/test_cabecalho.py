import importlib.util
import unittest
from pathlib import Path

from ptgpool.cabecalho import (alvo_de_dificuldade, alvo_de_nbits, anterior_de_stratum, dificuldade_de_alvo,
                               hash_como_int, montar_cabecalho, pow_hash, prevhash_stratum, raiz_merkle,
                               ramo_merkle, sha256d)

POW_REF = Path.home() / "projetos/portgiga-core/contrib/portgiga/pow_ref.py"
MERKLE_GENESIS_INTERNO = bytes.fromhex("11875663980e63b4a96331a9a2a6c520c35d8316d2f43507a613863817eb38fe")[::-1]
HASH_GENESIS_PRINCIPAL = "9c263318bf10cf437221c73a86068f93a202afaad118e2a032ee7e3ba415d2b1"


def arvore_completa(txids):
    nivel = list(txids)
    while len(nivel) > 1:
        if len(nivel) % 2:
            nivel.append(nivel[-1])
        nivel = [sha256d(nivel[i] + nivel[i + 1]) for i in range(0, len(nivel), 2)]
    return nivel[0]


class TestCabecalho(unittest.TestCase):
    def test_genesis_principal_confere_com_o_no(self):
        h = montar_cabecalho(1, bytes(32), MERKLE_GENESIS_INTERNO, 1794614400, 0x1e0fffff, 424577)
        self.assertEqual(sha256d(h)[::-1].hex(), HASH_GENESIS_PRINCIPAL)
        self.assertLessEqual(hash_como_int(pow_hash(h)), alvo_de_nbits(0x1e0fffff))

    @unittest.skipUnless(POW_REF.exists(), "pow_ref.py do portgiga-core não encontrado")
    def test_pow_igual_a_referencia(self):
        spec = importlib.util.spec_from_file_location("pow_ref", POW_REF)
        pow_ref = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pow_ref)
        h = bytes(range(80))
        self.assertEqual(pow_hash(h), pow_ref.pow_hash(h))

    def test_dificuldade_ida_e_volta(self):
        self.assertEqual(alvo_de_dificuldade(1), 0xFFFF << 208)
        self.assertAlmostEqual(dificuldade_de_alvo(alvo_de_dificuldade(0.000147)), 0.000147, places=9)

    def test_prevhash_stratum_ida_e_volta(self):
        a = bytes(range(32))
        self.assertEqual(anterior_de_stratum(prevhash_stratum(a)), a)
        self.assertEqual(prevhash_stratum(a)[:8], "03020100")

    def test_merkle_com_ramo_igual_a_arvore_completa(self):
        for n in (1, 2, 5, 8):
            txids = [sha256d(bytes([i])) for i in range(n)]
            self.assertEqual(raiz_merkle(txids[0], ramo_merkle(txids)), arvore_completa(txids))


if __name__ == "__main__":
    unittest.main()
