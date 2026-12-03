#!/usr/bin/env bash
# Regrava as placas uma por uma no Wi-Fi de casa, apontando para o pool da rede nova.
# Uso: ./gravar_todas.sh ENDERECO_ptg1q REDE_WIFI [POOL:PORTA]   (pool padrão: pool.portgiga.com.br:3333)
# Fica esperando: plugue uma placa no USB, ele grava, você tira e pluga a próxima. Ctrl+C para parar.
# - A senha do Wi-Fi vem do NetworkManager do PC (nunca aparece na tela).
# - O nome vem de ~/projetos/backups-esp32/senhas-das-placas.txt pelo MAC; placa nova ganha o próximo número livre.
set -uo pipefail
cd "$(dirname "$0")"
ENDERECO=${1:?uso: $0 ENDERECO_ptg1q REDE_WIFI [POOL:PORTA]}
SSID=${2:?uso: $0 ENDERECO_ptg1q REDE_WIFI [POOL:PORTA]}; POOL=${3:-pool.portgiga.com.br:3333}
SENHAS="$HOME/projetos/backups-esp32/senhas-das-placas.txt"
ESPTOOL="python3 $HOME/.platformio/packages/tool-esptoolpy/esptool.py"
WIFI=$(nmcli -s -g 802-11-wireless-security.psk connection show "$SSID") || { echo "não achei a senha do Wi-Fi $SSID"; exit 1; }
FEITAS="$HOME/projetos/backups-esp32/regravadas-rede-nova.txt"; touch "$FEITAS"

proximo_numero() {
  { grep -o 'Placa [0-9]*' "$SENHAS" 2>/dev/null; grep -o 'Placa [0-9]*' "$FEITAS"; } | awk '{print $2}' | sort -n | tail -1 | awk '{print $1+1}'
}

echo "Esperando placa no USB… (Ctrl+C para parar)"
while true; do
  PORTA=$(ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | head -1)
  [ -n "$PORTA" ] || { sleep 1; continue; }
  sleep 2
  MAC=$($ESPTOOL --port "$PORTA" read_mac 2>/dev/null | grep -m1 "^MAC:" | awk '{print tolower($2)}')
  if [ -z "$MAC" ]; then echo "placa em $PORTA não respondeu; tire e plugue de novo"; while [ -e "$PORTA" ]; do sleep 1; done; continue; fi
  NOME=$(awk -v m="$MAC" 'tolower($4)==m {print $2" "$3; exit}' "$SENHAS" 2>/dev/null)
  [ -n "$NOME" ] || NOME=$(awk -v m="$MAC" '$1==m {sub(/^[^ ]+ /,""); print; exit}' "$FEITAS")
  [ -n "$NOME" ] || NOME="Placa $(proximo_numero)"
  echo "== $NOME ($MAC) em $PORTA: gravando…"
  if ./gravar_placa.sh "$SSID" "$WIFI" "$ENDERECO" "$NOME" "$POOL" "$PORTA"; then
    grep -q "^$MAC " "$FEITAS" || echo "$MAC $NOME" >> "$FEITAS"
    echo "== $NOME PRONTA ($(wc -l < "$FEITAS") regravadas). Tire do USB e plugue a próxima."
  else
    echo "== $NOME FALHOU. Tire e plugue de novo para tentar outra vez."
  fi
  while [ -e "$PORTA" ]; do sleep 1; done
  echo "Esperando a próxima placa…"
done
