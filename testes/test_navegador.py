"""Minerador do navegador de ponta a ponta: Chromium (Playwright) + pool + portgigad regtest."""
import asyncio
import unittest

from ptgpool.endereco import codificar
from testes.test_integracao import CLI, PORTGIGAD, BaseIntegracao

try:
    from playwright.async_api import async_playwright
except ImportError:          # pragma: no cover
    async_playwright = None


@unittest.skipUnless(async_playwright and PORTGIGAD.exists() and CLI.exists(), "precisa de playwright e portgigad")
class TestNavegador(BaseIntegracao):
    async def test_navegador_minera_sem_cota_recusada(self):
        endereco = codificar("bcrt", 0, bytes([3]) * 20)
        antes = self.cli("getblockcount")
        async with async_playwright() as p:
            nav = await p.chromium.launch()
            pagina = await nav.new_page()
            erros = []
            pagina.on("pageerror", lambda e: erros.append(str(e)))
            await pagina.goto(f"http://127.0.0.1:{self.ph}/?ws=ws://127.0.0.1:{self.pw}")
            await pagina.fill("#end", endereco)
            await pagina.click("#botao")
            for _ in range(150):
                if int(await pagina.text_content("#ok")) >= 5 and self.cli("getblockcount") >= antes + 3:
                    break
                await asyncio.sleep(0.1)
            aceitas = int(await pagina.text_content("#ok"))
            situacao = await pagina.text_content("#sit")
            recusas = await pagina.evaluate("window.ptgRecusas")
            await nav.close()
        self.assertEqual(erros, [])
        self.assertGreaterEqual(aceitas, 5)
        self.assertNotIn("recusada", situacao)
        # "trabalho velho" acontece de verdade logo depois de cada bloco; qualquer outro motivo é defeito do minerador
        self.assertEqual({k: v for k, v in recusas.items() if k != "trabalho velho"}, {})
        self.assertGreaterEqual(self.cli("getblockcount"), antes + 3)
        saidas, _ = self.coinbase(self.cli("getblockcount"))
        self.assertIn(endereco, saidas)


@unittest.skipUnless(async_playwright, "precisa de playwright")
class TestEscolhaDoWebSocket(unittest.IsolatedAsyncioTestCase):
    async def url(self, protocolo, host, busca=""):
        import functools, http.server, threading
        from pathlib import Path
        web = Path(__file__).resolve().parent.parent / "web"
        manipulador = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(web))
        manipulador.log_message = lambda *a: None
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), manipulador)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        async with async_playwright() as p:
            nav = await p.chromium.launch()
            pagina = await nav.new_page()
            await pagina.goto("http://127.0.0.1:%d/index.html" % srv.server_address[1])
            await pagina.wait_for_function("typeof window.escolherUrlWs === 'function'")
            r = await pagina.evaluate("([pr, h, b]) => escolherUrlWs({protocol: pr, host: h, hostname: h.split(':')[0]}, new URLSearchParams(b))",
                                      [protocolo, host, busca])
            await nav.close()
        return r

    async def test_pagina_https_usa_mesmo_host(self):
        self.assertEqual(await self.url("https:", "abc.trycloudflare.com"), "wss://abc.trycloudflare.com/ws")

    async def test_pagina_http_usa_porta_3334(self):
        self.assertEqual(await self.url("http:", "10.0.0.186:3335"), "ws://10.0.0.186:3334")

    async def test_parametro_ws_continua_valendo(self):
        self.assertEqual(await self.url("https:", "h", "?ws=ws://x:1"), "ws://x:1")


if __name__ == "__main__":
    unittest.main()
