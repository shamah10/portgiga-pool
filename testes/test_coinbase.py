import unittest

from ptgpool.cabecalho import sha256d
from ptgpool.coinbase import Coinbase

SCRIPT_A = bytes.fromhex("0014") + bytes(20)
SCRIPT_B = bytes.fromhex("0014") + bytes([1]) * 20
COMPROMISSO = bytes.fromhex("6a24aa21a9ed") + bytes([7]) * 32
EN1, EN2 = bytes.fromhex("01020304"), bytes.fromhex("0a0b0c0d")


class TestCoinbase(unittest.TestCase):
    def test_coinbase_txid_igual_ao_hash_de_coinb1_en_coinb2(self):
        cb = Coinbase(150, [(SCRIPT_A, 7 * 10**8), (SCRIPT_B, 3 * 10**8)], COMPROMISSO)
        c1, c2 = cb.partes()
        self.assertEqual(sha256d(bytes.fromhex(c1) + EN1 + EN2 + bytes.fromhex(c2)), cb.txid(EN1, EN2))

    def test_altura_bip34_no_inicio_do_scriptsig(self):
        # versão(4) + 1 entrada + prevout nulo(36) + tamanho do scriptSig(1) = 42 bytes antes do scriptSig
        c1, _ = Coinbase(150, [(SCRIPT_A, 1)], None).partes()
        self.assertEqual(c1[84:84 + 6], "029600")
        c1, _ = Coinbase(1, [(SCRIPT_A, 1)], None).partes()
        self.assertEqual(c1[84:86], "51")
        c1, _ = Coinbase(16, [(SCRIPT_A, 1)], None).partes()
        self.assertEqual(c1[84:86], "60")
        c1, _ = Coinbase(128, [(SCRIPT_A, 1)], None).partes()
        self.assertEqual(c1[84:84 + 6], "028000")   # 128 precisa de um byte de sinal

    def test_saidas_e_compromisso_por_ultimo(self):
        cb = Coinbase(150, [(SCRIPT_A, 5), (SCRIPT_B, 6)], COMPROMISSO)
        _, c2 = cb.partes()
        self.assertTrue(c2.endswith("00" * 4))  # locktime
        self.assertIn("0000000000000000" + "26" + COMPROMISSO.hex(), c2)
        self.assertLess(c2.index(SCRIPT_A.hex()), c2.index(SCRIPT_B.hex()))

    def test_witness_serializa_32_zeros(self):
        cb = Coinbase(150, [(SCRIPT_A, 1)], COMPROMISSO)
        b = cb.serializar_com_witness(EN1, EN2)
        self.assertEqual(b[4:6], b"\x00\x01")
        self.assertTrue(b.endswith(b"\x01\x20" + bytes(32) + bytes(4)))
        sem = Coinbase(150, [(SCRIPT_A, 1)], None).serializar_com_witness(EN1, EN2)
        self.assertNotEqual(sem[4:6], b"\x00\x01")

    def test_scriptsig_ate_100_bytes(self):
        with self.assertRaises(ValueError):
            Coinbase(150, [(SCRIPT_A, 1)], None, marca=b"x" * 95)


if __name__ == "__main__":
    unittest.main()
