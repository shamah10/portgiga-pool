import asyncio
import json
import unittest

from ptgpool.divisao import Janela
from ptgpool.http import ServidorHTTP

A = "bcrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kygt080"


class TestHTTP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import time
        self.janela = Janela(":memory:")
        self.janela.adicionar(A, "sala", 0.001, time.time())
        self.http = ServidorHTTP(self.janela, None)

    def test_placas_so_localhost(self):
        st, _, corpo = self.http.responder("GET", f"/api/placas?endereco={A}", "10.0.0.5", {"x-forwarded-for": "127.0.0.1"})
        self.assertEqual(st, 403)
        st, _, corpo = self.http.responder("GET", f"/api/placas?endereco={A}", "127.0.0.1", {})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(corpo)[0]["placa"], "sala")

    def test_placas_atras_de_tunel_recusa(self):
        # túnel local (cloudflared) chega como 127.0.0.1 mas traz cabeçalho de encaminhamento
        st, _, _ = self.http.responder("GET", f"/api/placas?endereco={A}", "127.0.0.1", {"cf-connecting-ip": "1.2.3.4"})
        self.assertEqual(st, 403)

    def test_carteira_publica_sem_nomes(self):
        st, tipo, corpo = self.http.responder("GET", f"/api/carteira?endereco={A}", "8.8.8.8", {})
        self.assertEqual(st, 200)
        self.assertIn("json", tipo)
        self.assertNotIn(b"sala", corpo)
        self.assertGreater(json.loads(corpo)["poder_hs"], 0)

    def test_totais_e_paginas(self):
        st, _, corpo = self.http.responder("GET", "/api/totais", "8.8.8.8", {})
        self.assertEqual(json.loads(corpo)["mineradores"], 1)
        st, tipo, corpo = self.http.responder("GET", "/", "8.8.8.8", {})
        self.assertEqual(st, 200)
        self.assertIn("text/html", tipo)
        self.assertIn("100 blocos".encode(), corpo)
        st, tipo, _ = self.http.responder("GET", "/ptg.mjs", "8.8.8.8", {})
        self.assertIn("javascript", tipo)
        st, _, _ = self.http.responder("GET", "/../ptgpool/http.py", "8.8.8.8", {})
        self.assertEqual(st, 404)

    async def test_servidor_de_verdade(self):
        porta = await self.http.iniciar("127.0.0.1", 0)
        r, w = await asyncio.open_connection("127.0.0.1", porta)
        w.write(b"GET /api/totais HTTP/1.1\r\nHost: x\r\n\r\n")
        resp = await asyncio.wait_for(r.read(), 5)
        self.assertTrue(resp.startswith(b"HTTP/1.1 200"))
        self.assertIn(b'"mineradores"', resp)
        await self.http.parar()


if __name__ == "__main__":
    unittest.main()
