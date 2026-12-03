"""Gera web/vetores.json (e minerador-esp32/teste_nativo/vetores.h na Tarefa 8) a partir de ptgpool."""
import asyncio
import json
import struct
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from ptgpool.cabecalho import alvo_de_dificuldade, hash_como_int, pow_hash  # noqa: E402
from ptgpool.endereco import script_de_endereco  # noqa: E402
from ptgpool.trabalho import Trabalho  # noqa: E402
from testes.test_stratum import A, NoFalso  # noqa: E402


def vetores() -> dict:
    modelo = asyncio.run(NoFalso().modelo())
    t = Trabalho.de_modelo(modelo, [(script_de_endereco(A, "bcrt"), modelo["coinbasevalue"])], "1f")
    notify = t.notify(True)
    en1, en2, ntime = bytes.fromhex("00000007"), bytes.fromhex("00000003"), modelo["curtime"] + 5
    dif = 0.00001
    alvo = alvo_de_dificuldade(dif)
    nonce = 0
    while hash_como_int(pow_hash(t.cabecalho(en1, en2, ntime, nonce))) > alvo:
        nonce += 1
    cab = t.cabecalho(en1, en2, ntime, nonce)
    return {"notify": notify, "en1": en1.hex(), "en2": en2.hex(), "ntime": ntime, "nonce": nonce,
            "cabecalho": cab.hex(), "hash_pow": pow_hash(cab).hex(), "dif": dif, "alvo": f"{alvo:064x}",
            "alvo_0001": f"{alvo_de_dificuldade(0.0001):064x}"}


if __name__ == "__main__":
    v = vetores()
    (RAIZ / "web").mkdir(exist_ok=True)
    (RAIZ / "web/vetores.json").write_text(json.dumps(v, indent=1))
    print("nonce", v["nonce"])
