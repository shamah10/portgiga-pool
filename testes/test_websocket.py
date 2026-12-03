import asyncio
import base64
import json
import os
import struct
import unittest

from ptgpool.divisao import Janela
from ptgpool.stratum import ServidorStratum
from ptgpool.websocket import PonteWebSocket, chave_aceite
from testes.test_stratum import A, NoFalso


def quadro_cliente(texto: str, mascarar=True) -> bytes:
    dados = texto.encode()
    cab = bytes([0x81])
    n = len(dados)
    bit = 0x80 if mascarar else 0
    cab += bytes([bit | n]) if n < 126 else bytes([bit | 126]) + struct.pack(">H", n)
    if not mascarar:
        return cab + dados
    m = os.urandom(4)
    return cab + m + bytes(b ^ m[i % 4] for i, b in enumerate(dados))


async def ler_quadro(r):
    b0, b1 = await r.readexactly(2)
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack(">H", await r.readexactly(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", await r.readexactly(8))[0]
    return b0 & 0x0F, await r.readexactly(n)


class TestWebSocket(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.srv = ServidorStratum(NoFalso(), Janela(":memory:"), "bcrt", dif_inicial=0.00001)
        await self.srv.atualizar_trabalho(True)
        self.ponte = PonteWebSocket(self.srv)
        self.porta = await self.ponte.iniciar("127.0.0.1", 0)

    async def asyncTearDown(self):
        await self.ponte.parar()

    async def abrir(self):
        r, w = await asyncio.open_connection("127.0.0.1", self.porta)
        w.write(b"GET / HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
        cab = await r.readuntil(b"\r\n\r\n")
        return r, w, cab

    def test_chave_rfc6455(self):
        self.assertEqual(chave_aceite("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    async def test_websocket_leva_stratum(self):
        r, w, cab = await self.abrir()
        self.assertIn(b" 101 ", cab)
        self.assertIn(b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", cab)
        w.write(quadro_cliente(json.dumps({"id": 1, "method": "mining.subscribe", "params": []})))
        op, dados = await asyncio.wait_for(ler_quadro(r), 5)
        self.assertEqual(op, 1)
        self.assertEqual(json.loads(dados)["id"], 1)
        w.write(quadro_cliente(json.dumps({"id": 2, "method": "mining.authorize", "params": [A + ".navegador", ""]})))
        metodos = []
        for _ in range(3):
            _, dados = await asyncio.wait_for(ler_quadro(r), 5)
            metodos.append(json.loads(dados).get("method"))
        self.assertIn("mining.notify", metodos)
        self.assertEqual(len(self.srv.sessoes), 1)
        w.close()

    async def test_quadro_sem_mascara_fecha(self):
        r, w, _ = await self.abrir()
        w.write(quadro_cliente('{"id":1,"method":"mining.subscribe","params":[]}', mascarar=False))
        resto = await asyncio.wait_for(r.read(), 5)
        self.assertNotIn(b"mining", resto)   # no máximo um quadro de fechamento

    async def test_mensagem_grande_fecha(self):
        r, w, _ = await self.abrir()
        w.write(quadro_cliente("x" * 5000))
        resto = await asyncio.wait_for(r.read(), 5)
        self.assertNotIn(b"result", resto)

    async def test_sem_upgrade_recusa(self):
        r, w = await asyncio.open_connection("127.0.0.1", self.porta)
        w.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertIn(b"400", await asyncio.wait_for(r.read(), 5))


class TestWebSocketPelaPortaHttp(unittest.IsolatedAsyncioTestCase):
    """Um túnel só (para a porta HTTP) leva a página e a mineração: GET /ws com Upgrade entra na mesma ponte."""
    async def asyncSetUp(self):
        from ptgpool.http import ServidorHTTP
        self.srv = ServidorStratum(NoFalso(), Janela(":memory:"), "bcrt", dif_inicial=0.00001)
        await self.srv.atualizar_trabalho(True)
        self.http = ServidorHTTP(Janela(":memory:"), self.srv, PonteWebSocket(self.srv))
        self.porta = await self.http.iniciar("127.0.0.1", 0)

    async def asyncTearDown(self):
        await self.http.parar()

    async def test_websocket_pela_porta_http(self):
        r, w = await asyncio.open_connection("127.0.0.1", self.porta)
        w.write(b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
        cab = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
        self.assertIn(b" 101 ", cab)
        w.write(quadro_cliente(json.dumps({"id": 1, "method": "mining.subscribe", "params": []})))
        _, dados = await asyncio.wait_for(ler_quadro(r), 5)
        self.assertEqual(json.loads(dados)["id"], 1)
        w.write(quadro_cliente(json.dumps({"id": 2, "method": "mining.authorize", "params": [A + ".navegador", ""]})))
        metodos = []
        for _ in range(3):
            _, dados = await asyncio.wait_for(ler_quadro(r), 5)
            metodos.append(json.loads(dados).get("method"))
        self.assertIn("mining.notify", metodos)
        w.close()

    async def test_pagina_continua_na_porta_http(self):
        r, w = await asyncio.open_connection("127.0.0.1", self.porta)
        w.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        resp = await asyncio.wait_for(r.read(), 5)
        self.assertIn(b" 200 ", resp.split(b"\r\n")[0])


if __name__ == "__main__":
    unittest.main()
