"""Ponte WebSocket (RFC 6455, só o necessário) que leva Stratum até o minerador do navegador."""
import asyncio
import base64
import hashlib
import logging
import struct

from .stratum import LIMITE_LINHA, Sessao, ServidorStratum

log = logging.getLogger("ptgpool.websocket")
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def chave_aceite(chave: str) -> str:
    return base64.b64encode(hashlib.sha1((chave + _GUID).encode()).digest()).decode()


def quadro(dados: bytes, opcode: int = 1) -> bytes:
    n = len(dados)
    if n < 126:
        cab = bytes([0x80 | opcode, n])
    elif n < 65536:
        cab = bytes([0x80 | opcode, 126]) + struct.pack(">H", n)
    else:
        cab = bytes([0x80 | opcode, 127]) + struct.pack(">Q", n)
    return cab + dados


class PonteWebSocket:
    def __init__(self, servidor: ServidorStratum):
        self.srv = servidor
        self._servidor = None
        self._conexoes: set = set()

    async def _aperto_de_mao(self, reader, writer) -> dict | None:
        """Lê o pedido HTTP do aperto de mão e devolve os cabeçalhos (em minúsculas)."""
        cab = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        h = {}
        for l in cab.decode("latin-1").split("\r\n")[1:]:
            if ":" in l:
                k, v = l.split(":", 1)
                h[k.strip().lower()] = v.strip()
        return h

    def _aceitar(self, writer, h: dict) -> bool:
        chave = h.get("sec-websocket-key")
        if h.get("upgrade", "").lower() != "websocket" or not chave:
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return False
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {chave_aceite(chave)}\r\n\r\n").encode())
        return True

    async def _ler_mensagem(self, reader):
        """Devolve (opcode, dados). Quadros fragmentados não são aceitos (o navegador manda texto curto inteiro)."""
        b0, b1 = await reader.readexactly(2)
        if not (b1 & 0x80):
            raise ValueError("quadro do cliente sem máscara")
        if not (b0 & 0x80):
            raise ValueError("fragmentação não suportada")
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", await reader.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", await reader.readexactly(8))[0]
        if n > LIMITE_LINHA:
            raise ValueError("mensagem grande demais")
        m = await reader.readexactly(4)
        dados = bytes(b ^ m[i % 4] for i, b in enumerate(await reader.readexactly(n)))
        return b0 & 0x0F, dados

    async def _cliente(self, reader, writer):
        try:
            h = await self._aperto_de_mao(reader, writer)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        await self.atender(reader, writer, h)

    async def atender(self, reader, writer, h: dict):
        """Sessão Stratum por WebSocket depois de lidos os cabeçalhos (porta 3334 ou /ws na porta HTTP)."""
        s = None
        self._conexoes.add(writer)
        try:
            if not self._aceitar(writer, h):
                return
            s = Sessao(lambda texto: writer.write(quadro(texto.encode())),
                       tamanho_buffer=writer.transport.get_write_buffer_size, fechar=writer.close)
            self.srv.adicionar_sessao(s)
            while not s.fechada:
                espera = self.srv.tempo_ocioso if s.endereco else self.srv.tempo_autorizar
                op, dados = await asyncio.wait_for(self._ler_mensagem(reader), espera)
                if op == 8:
                    writer.write(quadro(b"", 8))
                    break
                if op == 9:
                    writer.write(quadro(dados, 10))
                    continue
                if op != 1:
                    continue
                for linha in dados.decode("utf-8", "replace").splitlines():
                    if linha.strip():
                        for r in await self.srv.tratar_linha(s, linha):
                            s.enviar(r)
                await writer.drain()
        except (ValueError, ConnectionError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                asyncio.TimeoutError):
            pass
        finally:
            self._conexoes.discard(writer)
            if s:
                self.srv.remover_sessao(s)
            try:
                await writer.drain()
            except Exception:
                pass
            writer.close()

    async def iniciar(self, host: str, porta: int) -> int:
        self._servidor = await asyncio.start_server(self._cliente, host, porta, limit=LIMITE_LINHA)
        return self._servidor.sockets[0].getsockname()[1]

    async def parar(self):
        if self._servidor:
            self._servidor.close()
            for w in list(self._conexoes):
                w.close()
            await self._servidor.wait_closed()
