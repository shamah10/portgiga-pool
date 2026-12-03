"""Testes das correções da revisão final."""
import asyncio
import unittest

from ptgpool.cabecalho import alvo_de_nbits
from ptgpool.divisao import Janela
from ptgpool.endereco import codificar
from ptgpool.stratum import Sessao, ServidorStratum
from testes.cliente_stratum import Cliente
from testes.test_stratum import A, NoFalso


class NoCheio(NoFalso):
    """Modelo com o bloco quase cheio de transações."""
    async def modelo(self):
        m = await super().modelo()
        m["weightlimit"] = 4_000_000
        m["transactions"][0]["weight"] = 4_000_000 - 8000 - 3000   # sobra ~11 kWU para coinbase e cabeçalho
        return m


class TestPesoDoBloco(unittest.IsolatedAsyncioTestCase):
    async def test_coinbase_cabe_no_espaco_que_sobra(self):
        j = Janela(":memory:", fator=1e9)
        for i in range(300):
            j.adicionar(codificar("bcrt", 1, bytes([i % 256, i // 256]) + bytes(30)), "p", 1.0 + i, 1)
        srv = ServidorStratum(NoCheio(), j, "bcrt")
        await srv.atualizar_trabalho(True)
        t = srv._comum
        en = bytes(4)
        cb = t.coinbase
        peso_cb = 3 * len(cb._sem_witness(en, en)) + len(cb.serializar_com_witness(en, en))
        peso_tx = 4_000_000 - 8000 - 3000
        self.assertLessEqual(peso_cb + 4 * 81 + peso_tx, 4_000_000)
        self.assertGreater(len(cb.saidas), 10)
        self.assertLess(len(cb.saidas), 200)

    async def test_sem_peso_no_modelo_usa_limite_padrao(self):
        j = Janela(":memory:")
        j.adicionar(A, "p", 1.0, 1)
        srv = ServidorStratum(NoFalso(), j, "bcrt")
        await srv.atualizar_trabalho(True)
        self.assertEqual(len(srv._comum.coinbase.saidas), 1)


class TestEnderecoDeOutraRede(unittest.IsolatedAsyncioTestCase):
    async def test_janela_com_endereco_de_outra_rede_nao_derruba(self):
        j = Janela(":memory:")
        j.adicionar(A, "p", 1.0, 1)                                        # bcrt, rede errada para "ptg"
        ptg = codificar("ptg", 0, bytes(20))
        j.adicionar(ptg, "p", 1.0, 2)
        srv = ServidorStratum(NoFalso(), j, "ptg")
        self.assertTrue(await srv.atualizar_trabalho(True))
        self.assertEqual(len(srv._comum.coinbase.saidas), 1)

    async def test_janela_so_com_outra_rede_vira_trabalho_proprio(self):
        j = Janela(":memory:")
        j.adicionar(A, "p", 1.0, 1)
        srv = ServidorStratum(NoFalso(), j, "ptg")
        self.assertTrue(await srv.atualizar_trabalho(True))
        self.assertIsNone(srv._comum)

    def test_banco_separado_por_rede(self):
        from ptgpool.__main__ import argumentos, caminho_janela
        self.assertTrue(caminho_janela(argumentos(["--rede", "regtest", "--dados", "d"])).endswith("janela-regtest.sqlite"))
        self.assertTrue(caminho_janela(argumentos(["--dados", "d"])).endswith("janela-main.sqlite"))


class TestVigiar(unittest.IsolatedAsyncioTestCase):
    async def test_erro_inesperado_nao_para_o_pool(self):
        from ptgpool.__main__ import vigiar

        class NoInstavel(NoFalso):
            chamadas = 0

            async def melhor_hash(self):
                NoInstavel.chamadas += 1
                if NoInstavel.chamadas == 1:
                    raise RuntimeError("defeito inesperado")
                return self.anterior

        no = NoInstavel()
        srv = ServidorStratum(no, Janela(":memory:"), "bcrt")
        parar = asyncio.Event()
        tarefa = asyncio.create_task(vigiar(srv, no, parar, intervalo=0.01, espera_erro=0.01))
        for _ in range(200):
            if srv.no_ok:
                break
            await asyncio.sleep(0.01)
        parar.set()
        await tarefa
        self.assertTrue(srv.no_ok)
        self.assertGreaterEqual(NoInstavel.chamadas, 2)


class TestConexoesPresas(unittest.IsolatedAsyncioTestCase):
    def test_buffer_cheio_fecha_a_sessao(self):
        fechou = []
        s = Sessao(lambda t: None, tamanho_buffer=lambda: 10**7, fechar=lambda: fechou.append(1))
        s.enviar("x")
        self.assertTrue(s.fechada)
        self.assertEqual(fechou, [1])

    async def test_sem_authorize_fecha_por_tempo(self):
        srv = ServidorStratum(NoFalso(), Janela(":memory:"), "bcrt")
        srv.tempo_autorizar = 0.3
        await srv.atualizar_trabalho(True)
        porta = await srv.iniciar("127.0.0.1", 0)
        c = await Cliente.conectar("127.0.0.1", porta)
        await c.chamar("mining.subscribe", [])
        self.assertEqual(await asyncio.wait_for(c.r.read(), 5), b"")
        await srv.parar()

    async def test_parado_depois_de_autorizar_fecha_por_tempo(self):
        srv = ServidorStratum(NoFalso(), Janela(":memory:"), "bcrt")
        srv.tempo_ocioso = 0.3
        await srv.atualizar_trabalho(True)
        porta = await srv.iniciar("127.0.0.1", 0)
        c = await Cliente.conectar("127.0.0.1", porta)
        await c.iniciar(A)
        resto = await asyncio.wait_for(c.r.read(), 5)
        self.assertNotIn(b"result", resto)
        await srv.parar()


if __name__ == "__main__":
    unittest.main()
