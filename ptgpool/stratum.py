"""Servidor Stratum v1 do pool Portgiga."""
import asyncio
import itertools
import json
import logging
import re
import struct
import time

from .cabecalho import alvo_de_dificuldade, dificuldade_de_alvo, hash_como_int, pow_hash, sha256d
from .divisao import Janela, dividir
from .endereco import EnderecoInvalido, script_de_endereco, separar_usuario
from .no import ErroRPC, NoForaDoAr
from .coinbase import Coinbase
from .trabalho import Trabalho

log = logging.getLogger("ptgpool.stratum")

DIF_MIN = 0.00001
LIMITE_LINHA = 4096
LIMITE_BUFFER = 256 * 1024     # cliente que não lê: passou disso, a conexão é fechada
PESO_MAX_SAIDA = 4 * 51        # pior caso de uma saída (8 valor + 1 tamanho + script de até 42 bytes) em peso
VARDIFF_COTAS = 16
VARDIFF_SEGUNDOS = 30.0
GRACA_DIF = 30.0               # segundos em que cotas da dificuldade anterior ainda valem
GERACOES_VALIDAS = 8           # renovações (mesma ponta) em que um trabalho ainda vale (~4 min)
_HEX8 = re.compile(r"^[0-9a-fA-F]{8}$")

E_PARAMS = [20, "parâmetros inválidos", None]
E_VELHO = [21, "trabalho velho", None]
E_REPETIDA = [22, "cota repetida", None]
E_DIF = [23, "cota abaixo da dificuldade", None]
E_NAO_AUT = [24, "não autorizado", None]


class Sessao:
    _contador = itertools.count(1)

    def __init__(self, enviar_fn, tamanho_buffer=None, fechar=None):
        self._enviar = enviar_fn
        self._tamanho_buffer = tamanho_buffer
        self._fechar = fechar
        self.en1 = struct.pack(">I", next(self._contador) & 0xFFFFFFFF)
        self.inscrito = False
        self.endereco = None
        self.placa = None
        self.dif = None
        self.dif_anterior = None
        self.dif_sugerida = None
        self.t_dif = 0.0
        self.cotas_desde = 0
        self.t_retarget = None
        self.fechada = False

    def enviar(self, texto: str):
        if self.fechada:
            return
        try:
            self._enviar(texto)
        except Exception:
            self.fechada = True
            return
        if self._tamanho_buffer and self._tamanho_buffer() > LIMITE_BUFFER:
            log.warning("cliente não está lendo os trabalhos; fechando a conexão")
            self.fechada = True
            if self._fechar:
                self._fechar()

    def notificar(self, metodo, params):
        self.enviar(json.dumps({"id": None, "method": metodo, "params": params}))


class ServidorStratum:
    def __init__(self, no, janela: Janela, hrp: str, dif_inicial: float = 0.0001, segundos_por_cota: float = 15.0):
        self.no = no
        self.janela = janela
        self.hrp = hrp
        self.dif_inicial = dif_inicial
        self.segundos_por_cota = segundos_por_cota
        self.relogio = time.monotonic
        self.tempo_autorizar = 30.0     # segundos para mandar o authorize
        self.tempo_ocioso = 600.0       # segundos sem mandar nada depois de autorizado
        self._comum = None
        self.sessoes: set[Sessao] = set()
        self.trabalhos: dict[str, Trabalho] = {}
        self.modelo = None
        self.dif_rede = 1.0
        self.epoca = 0
        self.geracao = 0
        self.vistas: set = set()
        self._ids = itertools.count(1)
        self._trava = asyncio.Lock()
        self._servidor = None
        self._conexoes: set = set()
        self.no_ok = False

    # ------------------------------------------------------------------ trabalhos
    def _limitar(self, d: float) -> float:
        return min(max(d, DIF_MIN), self.dif_rede)

    def _novo_trabalho(self, saidas, dono=None) -> Trabalho:
        t = Trabalho.de_modelo(self.modelo, saidas, f"{next(self._ids):x}")
        t.epoca, t.geracao, t.dono = self.epoca, self.geracao, dono
        self.trabalhos[t.id] = t
        return t

    def _max_saidas(self) -> int:
        """Quantas saídas cabem no coinbase sem passar do peso máximo do bloco (o nó reserva só 8000 WU)."""
        m = self.modelo
        limite = m.get("weightlimit", 4_000_000)
        usado = sum(t.get("weight", 2 * len(t.get("data", ""))) for t in m.get("transactions", []))
        compromisso = m.get("default_witness_commitment")
        base = Coinbase(m["height"], [], bytes.fromhex(compromisso) if compromisso else None)
        en = bytes(4)
        peso_base = 3 * len(base._sem_witness(en, en)) + len(base.serializar_com_witness(en, en))
        sobra = limite - usado - 4 * (80 + 5) - peso_base
        return max(1, min(200, sobra // PESO_MAX_SAIDA))

    def _saidas(self, pesos: dict[str, float]):
        validos = {}
        for e, p in pesos.items():
            try:
                validos[script_de_endereco(e, self.hrp)] = validos.get(script_de_endereco(e, self.hrp), 0) + p
            except EnderecoInvalido:
                log.warning("endereço %s na janela não é desta rede; ignorado", e)
        if not validos:
            return None
        por_hex = {k.hex(): v for k, v in validos.items()}
        return [(bytes.fromhex(h), v) for h, v in dividir(self.modelo["coinbasevalue"], por_hex,
                                                           max_saidas=self._max_saidas())]

    async def atualizar_trabalho(self, clean: bool):
        async with self._trava:
            try:
                self.modelo = await self.no.modelo()
            except (NoForaDoAr, ErroRPC) as e:
                if self.no_ok:
                    log.warning("nó indisponível: %s", e)
                self.no_ok = False
                return False
            if not self.no_ok:
                clean = True        # voltou: tudo que as placas tinham ficou velho
            self.no_ok = True
            self.dif_rede = dificuldade_de_alvo(int(self.modelo["target"], 16))
            if clean:
                self.epoca += 1
                self.vistas.clear()
            self.geracao += 1
            # só os trabalhos desta geração e da anterior (mesma época) continuam valendo
            self.trabalhos = {i: t for i, t in self.trabalhos.items()
                              if t.epoca == self.epoca and t.geracao > self.geracao - GERACOES_VALIDAS}
            self._comum = None
            saidas = self._saidas(self.janela.pesos(self.dif_rede))
            if saidas:
                self._comum = self._novo_trabalho(saidas)
            for s in list(self.sessoes):
                if s.endereco:
                    self._mandar_trabalho(s, clean)
            self.janela.podar(self.dif_rede)
            return True

    def ponta(self):
        """Bloco anterior do trabalho atual (None antes do primeiro modelo)."""
        return self.modelo.get("previousblockhash") if self.modelo else None

    def _trabalho_para(self, s: Sessao) -> Trabalho:
        if self._comum is not None:
            return self._comum
        return self._novo_trabalho(self._saidas({s.endereco: 1.0}), dono=s)

    def _mandar_trabalho(self, s: Sessao, clean: bool):
        if self.modelo is None or not self.no_ok:
            return
        nova = self._limitar(s.dif if s.dif else (s.dif_sugerida or self.dif_inicial))
        if nova != s.dif:
            s.dif_anterior, s.dif, s.t_dif = s.dif, nova, self.relogio()
            s.notificar("mining.set_difficulty", [nova])
        s.notificar("mining.notify", self._trabalho_para(s).notify(clean))

    # ------------------------------------------------------------------ protocolo
    async def tratar_linha(self, s: Sessao, linha: str) -> list[str]:
        try:
            m = json.loads(linha)
            if not isinstance(m, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return [json.dumps({"id": None, "result": None, "error": E_PARAMS})]
        id_ = m.get("id")
        metodo = m.get("method")
        params = m.get("params") or []
        if not isinstance(params, list):
            params = []

        def resp(result=None, error=None):
            return [json.dumps({"id": id_, "result": result, "error": error}, ensure_ascii=False)]

        if metodo == "mining.subscribe":
            s.inscrito = True
            return resp([[["mining.set_difficulty", s.en1.hex()], ["mining.notify", s.en1.hex()]], s.en1.hex(), 4])
        if metodo == "mining.configure":
            return resp({})
        if metodo == "mining.extranonce.subscribe":
            return resp(True)
        if metodo == "mining.suggest_difficulty":
            try:
                d = float(params[0])
                if d > 0:
                    s.dif_sugerida = d
            except (IndexError, TypeError, ValueError):
                return resp(None, E_PARAMS)
            return resp(True)
        if metodo == "mining.authorize":
            if not params or not isinstance(params[0], str):
                return resp(False, E_PARAMS)
            endereco, placa = separar_usuario(params[0])
            endereco = endereco.lower()       # bech32 aceita tudo maiúsculo; na janela fica uma entrada só
            try:
                script_de_endereco(endereco, self.hrp)
            except EnderecoInvalido as e:
                return resp(False, [24, str(e), None])
            s.endereco, s.placa = endereco, placa
            s.t_retarget = self.relogio()
            s.cotas_desde = 0
            saida = resp(True)
            # a resposta vai antes do primeiro trabalho
            s.enviar(saida[0])
            self._mandar_trabalho(s, True)
            return []
        if metodo == "mining.submit":
            return resp(*await self._submeter(s, params))
        return resp(None, [20, "método desconhecido", None])

    async def _submeter(self, s: Sessao, params):
        if not s.endereco:
            return False, E_NAO_AUT
        if s.dif is None or not self.no_ok:
            return False, E_VELHO           # sem trabalho válido agora (nó fora do ar)
        if len(params) < 5 or not all(isinstance(p, str) for p in params[:5]):
            return False, E_PARAMS
        _, id_trab, en2_hex, ntime_hex, nonce_hex = params[:5]
        if not (_HEX8.match(en2_hex) and _HEX8.match(ntime_hex) and _HEX8.match(nonce_hex)):
            return False, E_PARAMS
        t = self.trabalhos.get(id_trab)
        if t is None or (t.dono is not None and t.dono is not s):
            return False, E_VELHO
        en2 = bytes.fromhex(en2_hex)
        ntime = int(ntime_hex, 16)
        nonce = int(nonce_hex, 16)
        if not (t.mintime <= ntime <= t.ntime + 7200):
            return False, [20, "ntime fora do intervalo", None]
        cab = t.cabecalho(s.en1, en2, ntime, nonce)
        # a chave é o próprio cabeçalho: dois trabalhos com o mesmo coinbase não contam a mesma conta duas vezes
        if cab in self.vistas:
            return False, E_REPETIDA
        valor = hash_como_int(pow_hash(cab))
        na_graca = s.dif_anterior is not None and self.relogio() - s.t_dif <= GRACA_DIF
        dif_ok = min(s.dif, s.dif_anterior) if na_graca else s.dif
        if valor > alvo_de_dificuldade(dif_ok) and valor > t.alvo_rede:
            return False, E_DIF
        credito = s.dif if valor <= alvo_de_dificuldade(s.dif) else dif_ok
        self.vistas.add(cab)
        janela_vazia = self._comum is None
        self.janela.adicionar(s.endereco, s.placa, credito, time.time())
        if valor <= t.alvo_rede:
            await self._bloco(s, t, en2, ntime, nonce, cab)
        elif janela_vazia:
            await self.atualizar_trabalho(False)
        self._vardiff(s)
        return True, None

    async def _bloco(self, s, t, en2, ntime, nonce, cab):
        hexbloco = t.montar_bloco(s.en1, en2, ntime, nonce).hex()
        hash_ = sha256d(cab)[::-1].hex()
        try:
            r = await self.no.enviar_bloco(hexbloco)
        except (NoForaDoAr, ErroRPC) as e:
            log.error("não consegui enviar o bloco %s: %s", hash_, e)
            return
        if r is None:
            log.info("BLOCO %d aceito: %s (achado por %s)", t.altura, hash_, s.endereco)
            self.janela.registrar_bloco(t.altura, hash_, s.endereco)
            await self.atualizar_trabalho(True)
        else:
            log.warning("bloco %s recusado pelo nó: %s", hash_, r)

    def _vardiff(self, s: Sessao):
        s.cotas_desde += 1
        agora = self.relogio()
        passou = agora - s.t_retarget
        if s.cotas_desde < VARDIFF_COTAS and passou < VARDIFF_SEGUNDOS:
            return
        media = max(passou, 1e-3) / s.cotas_desde
        fator = min(4.0, max(0.25, self.segundos_por_cota / media))
        nova = self._limitar(s.dif * fator)
        s.t_retarget, s.cotas_desde = agora, 0
        if abs(nova - s.dif) / s.dif > 0.1:
            s.dif_anterior, s.dif, s.t_dif = s.dif, nova, agora
            s.notificar("mining.set_difficulty", [nova])

    # ------------------------------------------------------------------ rede
    async def _cliente(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        s = Sessao(lambda texto: writer.write((texto + "\n").encode()),
                   tamanho_buffer=writer.transport.get_write_buffer_size, fechar=writer.close)
        self.sessoes.add(s)
        self._conexoes.add(writer)
        try:
            while not s.fechada:
                espera = self.tempo_ocioso if s.endereco else self.tempo_autorizar
                try:
                    linha = await asyncio.wait_for(reader.readline(), espera)
                except asyncio.TimeoutError:
                    break
                if not linha or not linha.endswith(b"\n"):
                    break
                for r in await self.tratar_linha(s, linha.decode("utf-8", "replace")):
                    s.enviar(r)
                await writer.drain()
        except (ValueError, asyncio.LimitOverrunError, ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            s.fechada = True
            self.sessoes.discard(s)
            self._conexoes.discard(writer)
            writer.close()

    async def iniciar(self, host: str, porta: int) -> int:
        self._servidor = await asyncio.start_server(self._cliente, host, porta, limit=LIMITE_LINHA)
        return self._servidor.sockets[0].getsockname()[1]

    def adicionar_sessao(self, s: Sessao):
        self.sessoes.add(s)

    def remover_sessao(self, s: Sessao):
        s.fechada = True
        self.sessoes.discard(s)

    async def parar(self):
        if self._servidor:
            self._servidor.close()
            for w in list(self._conexoes):     # no Python 3.12, wait_closed espera as conexões abertas
                w.close()
            await self._servidor.wait_closed()
