import json
import os
import tempfile
import unittest

from ptgpool.divisao import Janela, dividir


class TestDividir(unittest.TestCase):
    def test_soma_exata_e_proporcional(self):
        r = dict(dividir(1_000_000_007, {"a": 2.0, "b": 1.0}))
        self.assertEqual(sum(r.values()), 1_000_000_007)
        self.assertAlmostEqual(r["a"] / r["b"], 2.0, places=6)

    def test_pequenos_cortados_e_redistribuidos(self):
        r = dict(dividir(10**9, {"grande": 1.0, "migalha": 1e-9}))
        self.assertNotIn("migalha", r)
        self.assertEqual(r["grande"], 10**9)

    def test_no_maximo_200_saidas(self):
        r = dividir(10**9, {f"e{i}": 1.0 + i for i in range(500)})
        self.assertEqual(len(r), 200)
        self.assertEqual(sum(v for _, v in r), 10**9)
        self.assertTrue(all(v >= 1000 for _, v in r))
        self.assertIn("e499", dict(r))
        self.assertNotIn("e0", dict(r))

    def test_ordem_e_vazio(self):
        self.assertEqual(dividir(10, {}), [])
        r = dividir(3 * 10**6, {"b": 1.0, "a": 1.0, "c": 1.0})
        self.assertEqual([e for e, _ in r], ["a", "b", "c"])

    def test_todos_pequenos_maior_leva_tudo(self):
        self.assertEqual(dividir(1500, {"a": 1.0, "b": 2.0}), [("b", 1500)])


class TestJanela(unittest.TestCase):
    def test_janela_pega_so_o_recente(self):
        j = Janela(":memory:")
        for t in range(10):
            j.adicionar("velho", "p", 1.0, t)
        for t in range(4):
            j.adicionar("novo", "p", 1.0, 100 + t)
        self.assertEqual(j.pesos(2.0), {"novo": 4.0})

    def test_sempre_inclui_a_ultima(self):
        j = Janela(":memory:")
        j.adicionar("a", "p", 50.0, 1)
        self.assertEqual(j.pesos(1.0), {"a": 50.0})

    def test_podar(self):
        j = Janela(":memory:")
        for t in range(10):
            j.adicionar("a", "p", 1.0, t)
        j.podar(2.0)
        self.assertEqual(j._db.execute("select count(*) from cotas").fetchone()[0], 4)

    def test_janela_sobrevive_a_reinicio(self):
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "j.sqlite")
            j = Janela(caminho)
            j.adicionar("a", "p", 1.0, 1)
            j.adicionar("b", "p", 3.0, 2)
            j.fechar()
            self.assertEqual(Janela(caminho).pesos(10.0), {"a": 1.0, "b": 3.0})

    def test_estatisticas_publicas_sem_nome_de_placa(self):
        j = Janela(":memory:")
        j.adicionar("a", "sala", 0.001, 1000)
        self.assertNotIn("sala", json.dumps(j.carteira("a", 1001)))
        self.assertEqual(j.placas("a", 1001)[0]["placa"], "sala")
        self.assertAlmostEqual(j.carteira("a", 1001)["poder_hs"], 0.001 * 2**32 / 600)

    def test_placas_contam_as_cotas(self):
        j = Janela(":memory:")
        for t in range(5):
            j.adicionar("a", "sala", 0.001, 1000 + t)
        j.adicionar("a", "quarto", 0.001, 1003)
        p = {x["placa"]: x["cotas"] for x in j.placas("a", 1010)}
        self.assertEqual(p, {"sala": 5, "quarto": 1})

    def test_ativos_por_endereco_sem_nome_de_placa(self):
        j = Janela(":memory:")
        j.adicionar("a", "sala", 0.001, 1000)
        j.adicionar("a", "quarto", 0.002, 1001)
        j.adicionar("b", "x", 0.001, 1002)
        j.adicionar("c", "velha", 0.001, 1)            # fora dos 10 min
        r = {x["endereco"]: x["placas"] for x in j.ativos(1010)}
        self.assertEqual(set(r), {"a", "b"})
        self.assertEqual(len(r["a"]), 2)
        self.assertNotIn("sala", json.dumps(r))
        j.adicionar("d", "Placa 3", 0.001, 1003)
        j.adicionar("d", "zorin", 0.001, 1004)
        tipos = sorted(p["tipo"] for x in j.ativos(1010) if x["endereco"] == "d" for p in x["placas"])
        self.assertEqual(tipos, ["esp32", "pc"])

    def test_totais_e_blocos(self):
        j = Janela(":memory:")
        j.adicionar("a", "x", 1.0, 1000)
        j.adicionar("b", "y", 1.0, 1000)
        j.registrar_bloco(5, "ab" * 32, "a")
        t = j.totais(1001)
        self.assertEqual((t["mineradores"], t["blocos"]), (2, 1))
        self.assertEqual(j.carteira("a", 1001)["blocos"], 1)
        self.assertEqual(j.carteira("a", 5000)["poder_hs"], 0)


if __name__ == "__main__":
    unittest.main()


def test_ativos_tira_aparelho_desligado(tmp_path):
    """Celular parado há 5 min não aparece minerando; conectado ou recente aparece."""
    from ptgpool.divisao import Janela
    j = Janela(str(tmp_path / "j.sqlite"), 2)
    agora = 1_000_000.0
    j.adicionar("ptg1qa", "Celular", 1e-4, agora - 300)    # parou há 5 min
    j.adicionar("ptg1qb", "Placa_1", 1e-4, agora - 30)     # respondeu agora há pouco
    j.adicionar("ptg1qc", "Placa_2", 1e-4, agora - 400)    # lenta, mas com conexão aberta
    ends = {a["endereco"] for a in j.ativos(agora, {("ptg1qc", "Placa_2")})}
    assert ends == {"ptg1qb", "ptg1qc"}
    assert {a["endereco"] for a in j.ativos(agora)} == {"ptg1qb"}
