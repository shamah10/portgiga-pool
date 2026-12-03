#!/usr/bin/env bash
# Grava o firmware Portgiga v2.x numa placa ligada no USB e já configura pelo cabo.
# Uso: ./gravar_placa.sh REDE_WIFI SENHA_WIFI ENDERECO_ptg1q NOME POOL:PORTA [porta_serial] [--sem-gravar]
#   --sem-gravar: só faz a cópia de segurança e mostra qual placa está ligada (para conferir antes).
# Antes de gravar, guarda a memória inteira da placa em ~/projetos/backups-esp32 (para voltar ao firmware antigo).
set -euo pipefail
cd "$(dirname "$0")"
[ $# -ge 5 ] || { sed -n 2,5p "$0"; exit 1; }
SSID=$1; SENHA=$2; ENDERECO=$3; NOME=$4; POOL=$5; PORTA=${6:-/dev/ttyUSB0}; SO_COPIA=0
for a in "$@"; do [ "$a" = "--sem-gravar" ] && SO_COPIA=1; done
[ "$PORTA" = "--sem-gravar" ] && PORTA=/dev/ttyUSB0
[[ $ENDERECO =~ ^ptg1q[02-9ac-hj-np-z]{38}$ ]] || { echo "endereço inválido: precisa ser ptg1q… com 43 letras"; exit 1; }
ESPTOOL="python3 $HOME/.platformio/packages/tool-esptoolpy/esptool.py"

MAC=$($ESPTOOL --port "$PORTA" read_mac 2>/dev/null | grep -m1 "^MAC:" | awk '{print $2}' | tr -d :)
[ -n "$MAC" ] || { echo "nenhuma placa respondeu em $PORTA"; exit 1; }
mkdir -p "$HOME/projetos/backups-esp32"
COPIA="$HOME/projetos/backups-esp32/placa-$MAC-antes-v2-$(date +%Y%m%d-%H%M%S).bin"
echo "placa $MAC: copiando a memória para $COPIA"
$ESPTOOL --port "$PORTA" -b 921600 read_flash 0 0x400000 "$COPIA" >/dev/null
chmod 600 "$COPIA"
[ $SO_COPIA = 1 ] && { echo "cópia feita; nada gravado (--sem-gravar)"; exit 0; }

# senha da placa (v2.3+): a mesma que a placa já tinha no arquivo de senhas (v1.4); senão, uma nova de 12 letras.
# Fica só em ~/projetos/backups-esp32/senhas-das-placas.txt (600) e nunca é mostrada na tela.
SENHAS="$HOME/projetos/backups-esp32/senhas-das-placas.txt"
PIN=$(python3 -I - "$SENHAS" "$MAC" <<'PY'
import os, secrets, sys
arq, mac = sys.argv[1], sys.argv[2].lower()
pin = None
if os.path.exists(arq):
    for linha in open(arq, encoding="utf-8"):
        c = linha.rstrip("\n").split("\t")
        if len(c) >= 4 and c[2].replace(":", "").lower() == mac:
            pin = c[3]
print(pin or "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(12)))
PY
)
pio run -t upload --upload-port "$PORTA" >/dev/null
echo "firmware gravado; configurando pelo cabo"
python3 - "$PORTA" "$SSID|$SENHA|$ENDERECO|$NOME|$POOL|$PIN" <<'PY'
import sys, time, serial
s = serial.Serial(sys.argv[1], 115200, timeout=0.2)
s.dtr = False; s.rts = True; time.sleep(0.1); s.rts = False
buf, enviado, t0 = b"", False, time.time()
while time.time() - t0 < 60:
    buf += s.read(512)
    if not enviado and b"MINERADOR PORTGIGA" in buf:
        time.sleep(0.2); s.write(f"CONFIG {sys.argv[2]}\n".encode()); enviado = True
    for marca, msg in ((b"COTA ACEITA", "placa minerando: primeira cota aceita"), (b"CONFIG recusada", "a placa recusou a configuração")):
        if marca in buf:
            print(msg); sys.exit(0 if marca == b"COTA ACEITA" else 1)
print("sem cota aceita em 60 s; confira o Wi-Fi e o pool (página da placa ou monitor serial)"); sys.exit(1)
PY
umask 077; touch "$SENHAS"; chmod 600 "$SENHAS"
MAC_DP=$(echo "$MAC" | sed 's/../&:/g; s/:$//')   # mesmo formato do arquivo (c4:de:e2:…)
grep -qi "$MAC_DP\|$MAC" "$SENHAS" || printf '%s\t%s\t%s\t%s\n' "$(date +%F)" "$NOME" "$MAC_DP" "$PIN" >> "$SENHAS"
echo "senha da placa \"$NOME\" guardada em $SENHAS (não aparece aqui)"
