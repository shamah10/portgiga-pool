# Portgiga Pool

Pool Stratum aberto e mineradores (PC, navegador e ESP32) da rede Portgiga.

- **Sem guardar moedas:** cada bloco achado já paga, direto no próprio bloco, todo mundo que mandou trabalho na janela recente (PPLNS), proporcional às cotas válidas. Não há taxa, saldo no pool nem pagamento manual.
- **Prova de trabalho da Portgiga:** `SHA256d("PTG\x01" + cabeçalho de 80 bytes)`. Por isso mineradores de Bitcoin prontos não funcionam; use os daqui.
- As moedas de um bloco só podem ser gastas **100 blocos depois** (cerca de 1 h 40 min).

## Rodar seu próprio pool

Qualquer pessoa pode rodar um pool; quanto mais pools, menos a rede depende de alguém.

1. Rode um nó `portgigad` e espere ele sincronizar. Nó pronto para Linux e Windows: <https://github.com/shamah10/portgiga-core/releases/latest> (guia em 3 passos: <https://portgiga.pages.dev/no/>). O nó acha a rede sozinho.
2. Python 3.10 ou mais novo, sem bibliotecas extras.
3. Na pasta deste repositório:

```bash
python3 -m ptgpool --rpc http://127.0.0.1:9787 --rede main --dados ./dados
```

O pool lê o arquivo `~/.portgiga/.cookie` do nó para se autenticar (ou use `--rpcuser`/`--rpcpassword`).

| Porta | Para quê |
|-------|----------|
| 3333  | Stratum (ESP32 e minerador de PC) |
| 3334  | WebSocket (minerador do navegador) |
| 3335  | Página do minerador do navegador e estatísticas (`/api/totais`, `/api/carteira?endereco=`); também atende o WebSocket em `/ws` |

Abra as portas 3333–3335 no firewall do servidor. Atrás de um túnel https (Cloudflare, por exemplo), basta levar a porta
3335: a página aberta por `https://` usa o mesmo endereço para minerar (`wss://…/ws`). A lista de placas de cada carteira (`/api/placas`) só responde para o próprio servidor (127.0.0.1), para o painel; quem olha de fora vê só o poder total de cada carteira.

Opções úteis: `--dif-inicial` (dificuldade inicial das cotas, padrão 0.0001), `--fator-janela` (janela PPLNS = fator × dificuldade da rede, padrão 2), `--host` (padrão 0.0.0.0).

## Testes

```bash
python3 -m unittest discover -s testes -t . -v
node web/teste_minerador.mjs
```

Os testes de integração sobem um `portgigad -regtest` de verdade (variável `PORTGIGAD`, padrão `~/projetos/portgiga-core/build/bin/portgigad`) e são pulados se ele não existir.

## Firmware da ESP32 (versão 2.5.4)

Em `minerador-esp32/` (PlatformIO). Jeito mais fácil de gravar: pelo navegador, em <https://portgiga.pages.dev/gravar/>. Na primeira vez a placa abre a rede Wi-Fi `Portgiga-XXXXXX`; pelo celular, preencha o Wi-Fi, o endereço da rede nova (`ptg1q…`), um nome e o pool:

- `auto` (padrão): minera pela internet de qualquer lugar, por Stratum dentro de `wss://` (sem abrir portas);
- `endereço:porta`: um pool Stratum direto, por exemplo `pool.portgiga.com.br:3333` ou o seu próprio pool.

A placa usa o acelerador de SHA-256 da própria ESP32 (cerca de 320 kH/s numa ESP32-D0WD, contra 21 kH/s só com software). No começo ela faz um autoteste comparando o acelerador com o software; se não bater, minera em software. Toda cota achada pelo acelerador é conferida em software antes de ir para o pool, e as que não passam aparecem como "falhas do acelerador" no cabo USB.

**Atualização sem cabo (OTA):** a placa confere `https://portgiga.pages.dev/firmware/esp32.json` 1 minuto depois de ligar e a cada ~6 h. Só aceita firmware assinado (ECDSA P-256; a chave pública está em `src/ota.h`) e volta sozinha para a versão anterior se a nova não minerar. Quem compila o próprio firmware pode trocar a chave pública ou apagar a checagem em `src/ota.h`.

Para gravar várias placas (no lançamento): ligue uma por vez no USB e rode `minerador-esp32/gravar_placa.sh REDE_WIFI SENHA ENDERECO_ptg1q NOME POOL:PORTA` (ou `gravar_todas.sh ENDERECO_ptg1q REDE_WIFI`, que espera uma placa atrás da outra). Ele copia a memória da placa para `~/projetos/backups-esp32` antes de gravar, configura pelo cabo e espera a primeira cota aceita.

Teste no PC: `g++ -std=c++17 -O2 -I minerador-esp32/src minerador-esp32/teste_nativo/teste_trabalho.cpp -o t && ./t` (os vetores vêm de `python3 testes/gerar_vetores_esp32.py`).
