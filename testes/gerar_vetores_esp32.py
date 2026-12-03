"""Gera minerador-esp32/teste_nativo/vetores.h a partir de ptgpool (mesmos vetores do navegador)."""
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from ptgpool.cabecalho import alvo_de_dificuldade  # noqa: E402
from testes.gerar_vetores_js import vetores  # noqa: E402


def c_bytes(b: bytes) -> str:
    return "{" + ",".join(f"0x{x:02x}" for x in b) + "}"


def c_palavras(alvo: int) -> str:
    b = alvo.to_bytes(32, "big")
    return "{" + ",".join(f"0x{int.from_bytes(b[i:i + 4], 'big'):08x}u" for i in range(0, 32, 4)) + "}"


def main():
    v = vetores()
    linha = json.dumps({"id": None, "method": "mining.notify", "params": v["notify"]})
    sub = json.dumps({"id": 1, "result": [[["mining.notify", v["en1"]]], v["en1"], 4], "error": None})
    h = f"""// gerado por testes/gerar_vetores_esp32.py — não editar
static const char *V_NOTIFY = {json.dumps(linha)};
static const char *V_SUBSCRIBE = {json.dumps(sub)};
static const char *V_SETDIF = "{{\\"id\\":null,\\"method\\":\\"mining.set_difficulty\\",\\"params\\":[{v['dif']}]}}";
static const uint32_t V_EN2 = 0x{v['en2']};
static const uint32_t V_NTIME = {v['ntime']}u;
static const uint32_t V_NONCE = {v['nonce']}u;
static const uint8_t V_CABECALHO[80] = {c_bytes(bytes.fromhex(v['cabecalho']))};
static const double V_DIF = {v['dif']!r};
static const uint32_t V_ALVO[8] = {c_palavras(int(v['alvo'], 16))};
static const uint32_t V_ALVO_0001[8] = {c_palavras(alvo_de_dificuldade(0.0001))};
static const uint32_t V_ALVO_0_3[8] = {c_palavras(alvo_de_dificuldade(0.3))};
"""
    (RAIZ / "minerador-esp32/teste_nativo/vetores.h").write_text(h)
    print("ok")


if __name__ == "__main__":
    main()
