# Minerador de PC da Portgiga

Minera Portgiga num pool Stratum (o pool oficial ou qualquer outro que rode o `portgiga-pool`).

## Como usar

1. Tenha o Python 3.10 ou mais novo. Para minerar rápido, tenha também um compilador C (no Linux: `sudo apt install gcc`; no Windows, use o WSL).
2. Rode:

```bash
python3 ptgminer.py -o ENDERECO_DO_POOL:3333 -u SEU_ENDERECO.nome_do_pc -t 4
```

- `-u`: o seu endereço da rede nova (começa com `ptg1q`). Depois do ponto, um nome para reconhecer esta máquina no painel.
- `-t`: quantos núcleos usar (padrão: todos).

Na primeira vez ele compila o `nucleo.c` e guarda o resultado em `~/.cache/ptgminer`. Sem compilador ele minera com o próprio Python, bem mais devagar.

A cada 10 segundos aparecem a velocidade e as cotas aceitas. Cada bloco que o pool acha é dividido, no próprio bloco, entre quem mandou trabalho; as moedas podem ser gastas 100 blocos depois.

Para parar: Ctrl+C.
