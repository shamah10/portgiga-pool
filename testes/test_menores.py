"""Testes dos ajustes pequenos deixados para depois na revisão final do plano 2."""
import asyncio
import json
import os
import sys
import unittest

from ptgpool.__main__ import vigiar
from ptgpool.cabecalho import alvo_de_nbits, dificuldade_de_alvo
from ptgpool.divisao import Janela
from ptgpool.stratum import Sessao, ServidorStratum
from testes.cliente_stratum import resolver
from testes.test_minerador_pc import RAIZ, ptgminer
from testes.test_stratum import A, FACIL, BaseStratum, NoFalso


def sessao_servidor(srv) -> Sessao:
    (s,) = [s for s in srv.sessoes if s.endereco]
    return s


class TestPoolMenores(BaseStratum):
    async def test_cota_que_e_bloco_nunca_cai_por_dificuldade(self):
        self.no.bits = FACIL
        await self.srv.atualizar_trabalho(True)
        c = await self.cliente()
        s = sessao_servidor(self.srv)
        s.dif, s.dif_anterior = 1e6, None          # alvo da sessão menor que o da rede (arredondamento)
        dif_rede = dificuldade_de_alvo(alvo_de_nbits(int(FACIL, 16)))
        r, _ = await c.minerar_cota(A, dif=dif_rede * 1.01)
        self.assertIs(r["result"], True, r)
        self.assertEqual(len(self.no.enviados), 1)

    async def test_trabalho_de_tres_renovacoes_atras_ainda_vale(self):
        c = await self.cliente()
        velho = c.notify
        for _ in range(3):
            await self.srv.atualizar_trabalho(False)
        c.notify = velho                      # minera o trabalho velho de propósito
        r, _ = await c.minerar_cota(A, en2=7)
        self.assertIs(r["result"], True, r)

    async def test_submit_sem_dificuldade_nao_derruba(self):
        await self.cliente()                  # cria um trabalho válido
        s = Sessao(lambda t: None)
        self.srv.adicionar_sessao(s)
        s.endereco, s.placa = A, "p"      # autorizada, mas ainda sem dificuldade (nó caiu no authorize)
        id_, t = next(iter(self.srv.trabalhos.items()))
        t.dono = None                         # trabalho comum, aberto a qualquer sessão
        r = await self.srv.tratar_linha(s, json.dumps(
            {"id": 5, "method": "mining.submit", "params": [A, id_, "00000000", "6b49d200", "00000000"]}))
        self.assertEqual(json.loads(r[0])["error"][0], 21)

    async def test_json_muito_aninhado_responde_erro(self):
        s = Sessao(lambda t: None)
        r = await self.srv.tratar_linha(s, "[" * 2000 + "]" * 2000)
        self.assertEqual(json.loads(r[0])["error"][0], 20)

    async def test_endereco_em_maiusculas_vira_o_mesmo(self):
        c = await self.cliente(A.upper() + ".sala")
        r, _ = await c.minerar_cota(A.upper())
        self.assertIs(r["result"], True, r)
        self.assertEqual(set(self.janela.pesos(1.0)), {A})

    async def test_tolerancia_da_dificuldade_anterior_expira(self):
        c = await self.cliente()
        s = sessao_servidor(self.srv)
        agora = [1000.0]
        self.srv.relogio = lambda: agora[0]
        s.dif_anterior, s.dif, s.t_dif = 0.00001, 1.0, 1000.0
        agora[0] = 1000.0 + 5
        r, _ = await c.minerar_cota(A, dif=0.00001)
        self.assertIs(r["result"], True, "dentro da tolerância")
        agora[0] = 1000.0 + 120
        r, _ = await c.minerar_cota(A, en2=1, dif=0.00001)
        self.assertEqual(r["error"][0], 23, "tolerância vencida")

    async def test_cota_recusada_com_no_fora_do_ar(self):
        c = await self.cliente()
        self.no.fora = True
        await self.srv.atualizar_trabalho(False)
        r, _ = await c.minerar_cota(A)
        self.assertEqual(r["error"][0], 21)


class TestVigiar(unittest.IsolatedAsyncioTestCase):
    async def test_bloco_proprio_limpa_so_uma_vez(self):
        no = NoFalso()
        srv = ServidorStratum(no, Janela(":memory:"), "bcrt")
        parar = asyncio.Event()
        tarefa = asyncio.create_task(vigiar(srv, no, parar, intervalo=0.01))
        for _ in range(100):
            if srv.no_ok:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        antes = srv.epoca
        no.anterior = "22" * 32               # o pool achou o bloco e já pediu o trabalho novo
        await srv.atualizar_trabalho(True)
        await asyncio.sleep(0.1)              # o vigiar vê a ponta nova várias vezes
        parar.set()
        await tarefa
        self.assertEqual(srv.epoca, antes + 1)


class TestBanco(unittest.TestCase):
    def test_historico_tem_indice_por_tempo_e_poda_espacada(self):
        j = Janela(":memory:")
        nomes = {r[0] for r in j._db.execute("select name from sqlite_master where type='index'")}
        self.assertIn("hist_quando", nomes)
        apagados = []
        j._db.set_trace_callback(lambda q: apagados.append(q) if q.startswith("delete from historico") else None)
        for i in range(100):
            j.adicionar(A, "p", 1.0, 5000 + i * 0.1)
        self.assertLessEqual(len(apagados), 1)
        j.adicionar(A, "p", 1.0, 5000 + 3600 + 100)
        self.assertEqual(j._db.execute("select count(*) from historico").fetchone()[0], 1)


class PoolFalso:
    """Pool Stratum mínimo para testar o minerador de PC sem nó."""

    def __init__(self, aceitar=True):
        self.aceitar = aceitar
        self.conexoes = 0
        self.envios = asyncio.Queue()
        self.fechar_primeira = asyncio.Event()

    async def tratar(self, r, w):
        self.conexoes += 1
        n = self.conexoes
        notify = ["j1", "00" * 32, "01", "02", [], "20000000", "207fffff", "6b49d200", True]
        while True:
            linha = await r.readline()
            if not linha:
                break
            m = json.loads(linha)
            if m["method"] == "mining.subscribe":
                w.write((json.dumps({"id": 1, "result": [[], "00000001", 4], "error": None}) + "\n").encode())
            elif m["method"] == "mining.authorize":
                erro = None if self.aceitar else [24, "endereço inválido", None]
                w.write((json.dumps({"id": 2, "result": self.aceitar, "error": erro}) + "\n").encode())
                if self.aceitar:
                    w.write((json.dumps({"id": None, "method": "mining.set_difficulty", "params": [1]}) + "\n"
                             + json.dumps({"id": None, "method": "mining.notify", "params": notify}) + "\n").encode())
            elif m["method"] == "mining.submit":
                await self.envios.put(m["params"])
            await w.drain()
            if n == 1 and self.aceitar:
                await self.fechar_primeira.wait()
                break
        w.close()


class TestMineradorPCMenores(unittest.IsolatedAsyncioTestCase):
    async def test_endereco_recusado_sai_com_codigo_2(self):
        pool = PoolFalso(aceitar=False)
        srv = await asyncio.start_server(pool.tratar, "127.0.0.1", 0)
        porta = srv.sockets[0].getsockname()[1]
        p = await asyncio.create_subprocess_exec(
            sys.executable, str(RAIZ / "minerador-pc/ptgminer.py"), "-o", f"127.0.0.1:{porta}", "-u", "x", "-t", "1",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        codigo = await asyncio.wait_for(p.wait(), 30)
        srv.close()
        self.assertEqual(codigo, 2)

    async def test_cota_depois_de_reconectar_nao_se_perde(self):
        pool = PoolFalso()
        srv = await asyncio.start_server(pool.tratar, "127.0.0.1", 0)
        porta = srv.sockets[0].getsockname()[1]
        m = ptgminer.Minerador("127.0.0.1", porta, "u", 0, False)
        m.espera_reconectar = 0.1
        tarefa = asyncio.create_task(m.rodar())
        try:
            for _ in range(200):
                if m.notify:
                    break
                await asyncio.sleep(0.01)
            pool.fechar_primeira.set()            # derruba a primeira conexão
            for _ in range(300):
                if pool.conexoes >= 2 and m.notify:
                    break
                await asyncio.sleep(0.01)
            self.assertGreaterEqual(pool.conexoes, 2)
            await asyncio.sleep(0.2)
            m.resultados.put(("j1", "00000000", "6b49d200", "0000002a"))
            params = await asyncio.wait_for(pool.envios.get(), 5)
            self.assertEqual(params[4], "0000002a")
        finally:
            tarefa.cancel()
            srv.close()


if __name__ == "__main__":
    unittest.main()
