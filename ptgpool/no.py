"""Cliente JSON-RPC do nó portgigad (getblocktemplate / submitblock)."""
import asyncio
import base64
import json
import os
import urllib.error
import urllib.request


class NoForaDoAr(Exception):
    pass


class ErroRPC(Exception):
    pass


class No:
    def __init__(self, url: str, usuario: str | None = None, senha: str | None = None, cookie: str | None = None,
                 tempo_limite: float = 30.0):
        self.url = url
        self.usuario, self.senha, self.cookie = usuario, senha, cookie
        self.tempo_limite = tempo_limite
        self._id = 0

    def _autorizacao(self) -> str | None:
        if self.cookie:
            # o cookie muda a cada reinício do nó: ler toda vez
            with open(os.path.expanduser(self.cookie)) as f:
                cred = f.read().strip()
        elif self.usuario is not None:
            cred = f"{self.usuario}:{self.senha or ''}"
        else:
            return None
        return "Basic " + base64.b64encode(cred.encode()).decode()

    def _chamar_sinc(self, metodo: str, params: list):
        self._id += 1
        corpo = json.dumps({"jsonrpc": "1.0", "id": self._id, "method": metodo, "params": params}).encode()
        req = urllib.request.Request(self.url, data=corpo, headers={"Content-Type": "application/json"})
        try:
            aut = self._autorizacao()
        except OSError as e:
            raise NoForaDoAr(f"cookie do nó não encontrado: {e}") from e
        if aut:
            req.add_header("Authorization", aut)
        try:
            with urllib.request.urlopen(req, timeout=self.tempo_limite) as r:
                resp = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                resp = json.load(e)
            except Exception:
                raise NoForaDoAr(f"nó respondeu HTTP {e.code}") from e
        except (OSError, ValueError) as e:
            raise NoForaDoAr(str(e)) from e
        if resp.get("error"):
            erro = resp["error"]
            # -9/-10: nó sem conexões ou baixando blocos — tratar como fora do ar para o pool esperar
            if isinstance(erro, dict) and erro.get("code") in (-9, -10, -28):
                raise NoForaDoAr(erro.get("message", "nó indisponível"))
            raise ErroRPC(erro)
        return resp.get("result")

    async def chamar(self, metodo: str, *params):
        return await asyncio.to_thread(self._chamar_sinc, metodo, list(params))

    async def modelo(self) -> dict:
        return await self.chamar("getblocktemplate", {"rules": ["segwit"]})

    async def enviar_bloco(self, hexbloco: str) -> str | None:
        return await self.chamar("submitblock", hexbloco)

    async def melhor_hash(self) -> str:
        return await self.chamar("getbestblockhash")
