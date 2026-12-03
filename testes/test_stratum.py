import asyncio
import json
import unittest

from ptgpool.cabecalho import alvo_de_dificuldade, alvo_de_nbits, hash_como_int, pow_hash, sha256d
from ptgpool.divisao import Janela
from ptgpool.endereco import script_de_endereco
from ptgpool.stratum import ServidorStratum
from testes.cliente_stratum import Cliente

A = "bcrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kygt080"
B = "bcrt1qqqqsyqcyq5rqwzqfpg9scrgwpugpzysnzs23v9ccrydpk8qarc0scjhmyt"   # P2WSH
DIFICIL, FACIL = "1d00ffff", "207fffff"


class NoFalso:
    def __init__(self, bits=DIFICIL):
        self.bits = bits
        self.altura = 200
        self.anterior = "11" * 32
        self.enviados = []
        self.fora = False

    async def modelo(self):
        if self.fora:
            from ptgpool.no import NoForaDoAr
            raise NoForaDoAr("teste")
        tx = {"data": "02000000000100", "txid": "ab" * 32, "hash": "ab" * 32}
        return {"height": self.altura, "version": 0x20000000, "previousblockhash": self.anterior, "bits": self.bits,
                "target": f"{alvo_de_nbits(int(self.bits, 16)):064x}", "curtime": 1800000000, "mintime": 1799999000,
                "coinbasevalue": 10 * 10**8 + 500, "transactions": [tx],
                "default_witness_commitment": "6a24aa21a9ed" + "07" * 32}

    async def enviar_bloco(self, hexbloco):
        self.enviados.append(hexbloco)
        return None

    async def melhor_hash(self):
        return self.anterior


class BaseStratum(unittest.IsolatedAsyncioTestCase):
    bits = DIFICIL

    async def asyncSetUp(self):
        self.no = NoFalso(self.bits)
        self.janela = Janela(":memory:")
        self.srv = ServidorStratum(self.no, self.janela, "bcrt", dif_inicial=0.00001)
        await self.srv.atualizar_trabalho(True)
        self.porta = await self.srv.iniciar("127.0.0.1", 0)
        self.clientes = []

    async def asyncTearDown(self):
        for c in self.clientes:
            c.fechar()
        await self.srv.parar()

    async def cliente(self, usuario=A + ".sala"):
        c = await Cliente.conectar("127.0.0.1", self.porta)
        self.clientes.append(c)
        await c.iniciar(usuario)
        return c


class TestStratum(BaseStratum):
    async def test_fluxo_completo_cota_aceita(self):
        c = await self.cliente()
        self.assertEqual(len(c.en1), 4)
        self.assertEqual(c.en2_tam, 4)
        self.assertEqual(len(c.notify), 9)
        r, _ = await c.minerar_cota(A + ".sala")
        self.assertIs(r["result"], True, r)
        self.assertIn(A, self.janela.pesos(1.0))
        self.assertEqual(self.janela.placas(A, 1e12)[0]["placa"], "sala")

    async def test_trabalho_velho_recusado_sem_derrubar(self):
        c = await self.cliente()
        velho = c.notify
        await self.srv.atualizar_trabalho(True)
        await c.esperar(lambda: c.notify is not velho and c.notify[0] != velho[0])
        c.notify, novo = velho, c.notify
        r, _ = await c.minerar_cota(A)
        self.assertEqual(r["error"], [21, "trabalho velho", None])
        c.notify = novo
        r, _ = await c.minerar_cota(A)
        self.assertIs(r["result"], True)

    async def test_cota_repetida(self):
        c = await self.cliente()
        r, p = await c.minerar_cota(A)
        self.assertIs(r["result"], True)
        r2 = await c.chamar("mining.submit", [A, c.notify[0], *p])
        self.assertEqual(r2["error"], [22, "cota repetida", None])

    async def test_parametros_invalidos(self):
        c = await self.cliente()
        for params in ([A, c.notify[0], "00000000", c.notify[7], "zz"],
                       [A, c.notify[0], "00000000", "abcdef", "00000000"],
                       [A, c.notify[0], "00", c.notify[7], "00000000"],
                       [A, c.notify[0]]):
            r = await c.chamar("mining.submit", params)
            self.assertEqual(r["error"], [20, "parâmetros inválidos", None], params)

    async def test_cota_abaixo_da_dificuldade(self):
        c = await self.cliente()
        # acha um nonce que NÃO atende a dificuldade da sessão
        from testes.cliente_stratum import cabecalho_do_notify
        alvo = alvo_de_dificuldade(c.dif)
        n = 0
        while hash_como_int(pow_hash(cabecalho_do_notify(c.notify, c.en1, bytes(4), int(c.notify[7], 16), n))) <= alvo:
            n += 1
        r = await c.chamar("mining.submit", [A, c.notify[0], "00000000", c.notify[7], f"{n:08x}"])
        self.assertEqual(r["error"][0], 23)

    async def test_linha_grande_fecha_so_essa_conexao(self):
        ruim = await self.cliente()
        boa = await self.cliente()
        ruim.w.write(b"x" * 5000)
        await ruim.w.drain()
        self.assertEqual(await asyncio.wait_for(ruim.r.read(), 5), b"")
        antes = boa.notify
        await self.srv.atualizar_trabalho(True)
        await boa.esperar(lambda: boa.notify is not antes)

    async def test_json_invalido_responde_erro(self):
        c = await self.cliente()
        c.w.write(b"{nao e json\n")
        await c.w.drain()
        m = await c._ler_uma()
        self.assertEqual(m["error"][0], 20)
        r, _ = await c.minerar_cota(A)
        self.assertIs(r["result"], True)

    async def test_authorize_endereco_antigo(self):
        c = await Cliente.conectar("127.0.0.1", self.porta)
        self.clientes.append(c)
        a = await c.iniciar("ptg1" + "a" * 38 + ".placa")
        self.assertIs(a["result"], False)
        self.assertEqual(a["error"], [24, "endereço da rede antiga: registre o endereço novo no painel", None])

    async def test_submit_sem_authorize(self):
        c = await Cliente.conectar("127.0.0.1", self.porta)
        self.clientes.append(c)
        await c.chamar("mining.subscribe", [])
        r = await c.chamar("mining.submit", [A, "1", "00000000", "00000000", "00000000"])
        self.assertEqual(r["error"][0], 24)

    async def test_configure_e_suggest(self):
        c = await Cliente.conectar("127.0.0.1", self.porta)
        self.clientes.append(c)
        r = await c.chamar("mining.configure", [["version-rolling"], {}])
        self.assertEqual(r["result"], {})
        await c.chamar("mining.subscribe", [])
        r = await c.chamar("mining.suggest_difficulty", [0.0005])
        self.assertIs(r["result"], True)
        await c.chamar("mining.authorize", [A, ""])
        await c.esperar(lambda: c.dif is not None)
        self.assertAlmostEqual(c.dif, 0.0005)

    async def test_vardiff_sobe_com_cotas_rapidas(self):
        t = [1000.0]
        self.srv.relogio = lambda: t[0]
        c = await self.cliente()
        inicial = c.dif
        for i in range(16):
            t[0] += 0.1
            r, _ = await c.minerar_cota(A, en2=i)
            self.assertIs(r["result"], True)
        await c.esperar(lambda: len(c.difs) >= 2)
        self.assertGreater(c.difs[-1], inicial)
        self.assertLessEqual(c.difs[-1], 1.0)


class TestBloco(BaseStratum):
    bits = FACIL

    async def test_janela_vazia_paga_quem_minerou(self):
        cb = await self.cliente(B + ".x")
        r, _ = await cb.minerar_cota(B)
        self.assertIs(r["result"], True)
        self.assertEqual(len(self.no.enviados), 1)
        bloco = bytes.fromhex(self.no.enviados[0])
        self.assertIn(script_de_endereco(B, "bcrt"), bloco)
        self.assertNotIn(script_de_endereco(A, "bcrt"), bloco)

    async def test_cota_que_atinge_alvo_da_rede_envia_bloco(self):
        self.janela.adicionar(A, "p", 0.00001, 1)
        await self.srv.atualizar_trabalho(True)
        c = await self.cliente(B + ".x")
        r, _ = await c.minerar_cota(B)
        self.assertIs(r["result"], True)
        self.assertEqual(len(self.no.enviados), 1)
        bloco = bytes.fromhex(self.no.enviados[0])
        h = bloco[:80]
        self.assertLessEqual(hash_como_int(pow_hash(h)), alvo_de_nbits(int(FACIL, 16)))
        self.assertIn(script_de_endereco(A, "bcrt"), bloco)       # o trabalho comum paga a janela
        self.assertTrue(bloco.endswith(bytes.fromhex("02000000000100")))
        self.assertEqual(self.janela.totais(1e12)["blocos"], 1)
        self.assertEqual(self.janela.carteira(B, 1e12)["blocos"], 1)
        await c.esperar(lambda: c.notifies[-1][8] is True and len(c.notifies) >= 2)


if __name__ == "__main__":
    unittest.main()
