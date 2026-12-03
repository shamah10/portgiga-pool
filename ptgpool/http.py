"""HTTP mínimo do pool: página do minerador do navegador e estatísticas."""
import asyncio
import json
import time
import urllib.parse
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
TIPOS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".mjs": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
ARQUIVOS = {"/": "index.html", "/index.html": "index.html", "/minerador.js": "minerador.js", "/ptg.mjs": "ptg.mjs"}
ENCAMINHAMENTO = ("x-forwarded-for", "cf-connecting-ip", "forwarded", "x-real-ip")


def _json(obj, status=200):
    return status, "application/json; charset=utf-8", json.dumps(obj).encode()


class ServidorHTTP:
    def __init__(self, janela, servidor, ponte=None):
        self.janela = janela
        self.srv = servidor
        self.ponte = ponte   # PonteWebSocket: GET /ws com Upgrade entra nela (um túnel só leva página e mineração)
        self._servidor = None

    def responder(self, metodo: str, caminho: str, peer: str, cabecalhos: dict) -> tuple[int, str, bytes]:
        if metodo not in ("GET", "HEAD"):
            return 405, "text/plain", b"metodo nao permitido"
        url = urllib.parse.urlsplit(caminho)
        q = urllib.parse.parse_qs(url.query)
        agora = time.time()
        if url.path in ARQUIVOS:
            arq = WEB / ARQUIVOS[url.path]
            return 200, TIPOS[arq.suffix], arq.read_bytes()
        if url.path == "/api/totais":
            return _json(self.janela.totais(agora))
        if url.path == "/api/carteira":
            return _json(self.janela.carteira(q.get("endereco", [""])[0], agora))
        if url.path == "/api/placas":
            local = peer in ("127.0.0.1", "::1") and not any(k in cabecalhos for k in ENCAMINHAMENTO)
            if not local:
                return _json({"erro": "só disponível no próprio servidor"}, 403)
            return _json(self.janela.placas(q.get("endereco", [""])[0], agora))
        if url.path == "/api/ativos":
            local = peer in ("127.0.0.1", "::1") and not any(k in cabecalhos for k in ENCAMINHAMENTO)
            if not local:
                return _json({"erro": "só disponível no próprio servidor"}, 403)
            conectados = {(x.endereco, x.placa) for x in list(getattr(self.srv, "sessoes", ()))
                          if x.endereco and not x.fechada}
            return _json(self.janela.ativos(agora, conectados))
        return 404, "text/plain", b"nao encontrado"

    async def _cliente(self, reader, writer):
        try:
            cab = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            linhas = cab.decode("latin-1").split("\r\n")
            metodo, caminho, _ = (linhas[0].split(" ") + ["", "", ""])[:3]
            h = {}
            for l in linhas[1:]:
                if ":" in l:
                    k, v = l.split(":", 1)
                    h[k.strip().lower()] = v.strip()
            peer = (writer.get_extra_info("peername") or ("",))[0]
            if self.ponte and caminho.split("?")[0] == "/ws" and h.get("upgrade", "").lower() == "websocket":
                await self.ponte.atender(reader, writer, h)   # a ponte cuida da conexão até o fim
                return
            st, tipo, corpo = self.responder(metodo, caminho, peer, h)
            writer.write((f"HTTP/1.1 {st} {'OK' if st == 200 else 'Erro'}\r\nContent-Type: {tipo}\r\n"
                          f"Content-Length: {len(corpo)}\r\nCache-Control: no-store\r\n"
                          "Connection: close\r\n\r\n").encode() + (b"" if metodo == "HEAD" else corpo))
            await writer.drain()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            pass
        finally:
            writer.close()

    async def iniciar(self, host: str, porta: int) -> int:
        self._servidor = await asyncio.start_server(self._cliente, host, porta, limit=8192)
        return self._servidor.sockets[0].getsockname()[1]

    async def parar(self):
        if self._servidor:
            self._servidor.close()
            await self._servidor.wait_closed()
