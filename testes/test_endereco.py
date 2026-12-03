import unittest

from ptgpool.endereco import EnderecoInvalido, script_de_endereco, separar_usuario

ENDERECO_PTG_DO_VETOR = "ptg1qw508d6qejxtdg4y5r3zarvary0c5xw7kl879ey"   # programa do vetor BIP173, hrp ptg
ENDERECO_BCRT_DO_VETOR = "bcrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kygt080"
P2WSH_PTG = "ptg1qqqqsyqcyq5rqwzqfpg9scrgwpugpzysnzs23v9ccrydpk8qarc0shj5sr2"


class TestEndereco(unittest.TestCase):
    def test_endereco_antigo_recusado_com_mensagem(self):
        with self.assertRaises(EnderecoInvalido) as c:
            script_de_endereco("ptg1" + "a" * 38, "ptg")
        self.assertEqual(str(c.exception), "endereço da rede antiga: registre o endereço novo no painel")

    def test_p2wpkh_vetor_bip173(self):
        self.assertEqual(script_de_endereco(ENDERECO_PTG_DO_VETOR, "ptg").hex(),
                         "0014751e76e8199196d454941c45d1b3a323f1433bd6")
        self.assertEqual(script_de_endereco(ENDERECO_PTG_DO_VETOR.upper(), "ptg").hex(),
                         "0014751e76e8199196d454941c45d1b3a323f1433bd6")

    def test_p2wsh(self):
        self.assertEqual(script_de_endereco(P2WSH_PTG, "ptg"), bytes([0, 32]) + bytes(range(32)))

    def test_hrp_errado_e_checksum_ruim(self):
        with self.assertRaises(EnderecoInvalido):
            script_de_endereco(ENDERECO_BCRT_DO_VETOR, "ptg")
        ruim = ENDERECO_PTG_DO_VETOR[:-1] + ("q" if ENDERECO_PTG_DO_VETOR[-1] != "q" else "p")
        with self.assertRaises(EnderecoInvalido):
            script_de_endereco(ruim, "ptg")
        for lixo in ("", "ptg1", "x" * 200, "ptg1qw508d6qejxtdg4y5r3zarvary0c5xw7kl879eÿ"):
            with self.assertRaises(EnderecoInvalido):
                script_de_endereco(lixo, "ptg")

    def test_separar_usuario(self):
        self.assertEqual(separar_usuario("ptg1qabc.sala"), ("ptg1qabc", "sala"))
        self.assertEqual(separar_usuario("ptg1qabc"), ("ptg1qabc", "placa"))
        self.assertEqual(separar_usuario("ptg1qabc."), ("ptg1qabc", "placa"))
        self.assertEqual(separar_usuario("ptg1qabc." + "n" * 50)[1], "n" * 32)


if __name__ == "__main__":
    unittest.main()


class TestCodificar(unittest.TestCase):
    def test_ida_e_volta(self):
        from ptgpool.endereco import codificar
        self.assertEqual(codificar("ptg", 0, bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6")),
                         ENDERECO_PTG_DO_VETOR)
        self.assertEqual(codificar("ptg", 0, bytes(range(32))), P2WSH_PTG)
