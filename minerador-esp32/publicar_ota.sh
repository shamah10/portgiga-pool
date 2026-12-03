#!/usr/bin/env bash
# Prepara uma versão do minerador para a atualização sem cabo (OTA).
# Uso: ./publicar_ota.sh VERSAO        (ex.: ./publicar_ota.sh 2.5.1)
# Compila com essa versão, assina com a chave do dono (~/.local/share/portgiga/ota/chave-ota.pem, nunca sai do PC)
# e grava em ~/projetos/rede-portgiga/distribuir/ota/:
#   esp32.json                                 manifesto (versao, url, sha256, tamanho, assinatura)
#   portgiga-minerador-esp32-vVERSAO-app.bin   só o programa (o que a placa grava na outra partição)
# Depois publique o site:  bash ~/projetos/rede-portgiga/pages/publicar.sh
# As placas conferem a cada ~6 h (e 1 min depois de ligar).
set -euo pipefail
cd "$(dirname "$0")"
V=${1:?uso: $0 VERSAO (ex.: 2.5.1)}
[[ $V =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "versão inválida: use números, ex.: 2.5.1"; exit 1; }
CHAVE="$HOME/.local/share/portgiga/ota/chave-ota.pem"
[ -f "$CHAVE" ] || { echo "falta a chave de assinatura em $CHAVE"; exit 1; }
DEST="$HOME/projetos/rede-portgiga/distribuir/ota"
mkdir -p "$DEST"
PLATFORMIO_BUILD_FLAGS="-DPTG_VERSAO=\\\"$V\\\" ${PTG_FLAGS_TESTE:-}" pio run >/dev/null   # PTG_FLAGS_TESTE só para testes
BIN="portgiga-minerador-esp32-v$V-app.bin"
cp .pio/build/esp32dev/firmware.bin "$DEST/$BIN"
strings "$DEST/$BIN" | grep -x "$V" >/dev/null || { echo "o binário não tem a versão $V"; exit 1; }
SHA=$(sha256sum "$DEST/$BIN" | cut -d' ' -f1)
TAM=$(stat -c %s "$DEST/$BIN")
MSG="portgiga-ota:esp32:$V:$SHA:$TAM"
ASSIN=$(printf '%s' "$MSG" | openssl dgst -sha256 -sign "$CHAVE" | xxd -p | tr -d '\n')
# confere a assinatura com a chave pública antes de publicar
printf '%s' "$MSG" | openssl dgst -sha256 -verify <(openssl ec -in "$CHAVE" -pubout 2>/dev/null) -signature <(echo "$ASSIN" | xxd -r -p) >/dev/null
cat > "$DEST/esp32.json" <<JSON
{"versao": "$V", "url": "https://portgiga.pages.dev/firmware/$BIN", "sha256": "$SHA", "tamanho": $TAM, "assinatura": "$ASSIN"}
JSON
# só a versão publicada fica na pasta (as antigas saem do site)
find "$DEST" -name 'portgiga-minerador-esp32-v*-app.bin' ! -name "$BIN" -delete
echo "pronto: versão $V ($TAM bytes, sha256 ${SHA:0:16}…) em $DEST"
echo "falta publicar o site: bash ~/projetos/rede-portgiga/pages/publicar.sh"
