// Mineração com o acelerador de SHA-256 da ESP32 (a original, ESP32-D0WD).
// Cada tentativa: START (bloco 1), CONTINUE (bloco 2 com o nonce), LOAD, palavras 8..15 do segundo SHA,
// START, LOAD. Só a palavra 7 do hash é lida em toda tentativa (o teste rápido contra o alvo); o hash inteiro
// só é lido quando ela passa, e toda cota ainda é conferida pelo SHA em software antes de ir para o pool.
#pragma once
#include "soc/hwcrypto_reg.h"
#include "soc/dport_access.h"
#include "sha/sha_parallel_engine.h"
#include "ptg_trabalho.h"

static volatile uint32_t *const SHA_TXT = (volatile uint32_t *)SHA_TEXT_BASE;

// leitura direta (sem a proteção da errata de DPORT): o laço quente não pode pagar a leitura protegida.
// Uma leitura errada só estraga aquela tentativa: toda cota é conferida em software (e contada em falhasHw).
static inline void IRAM_ATTR hwEsperar() {
  while (_DPORT_REG_READ(SHA_256_BUSY_REG)) {}
}

// calcula SHA256d para o nonce e devolve a palavra 7 do hash final (o hash inteiro fica no texto do acelerador)
static uint32_t IRAM_ATTR hwHashNonce(const uint32_t b1[16], const uint32_t b2[16], uint32_t palavraNonce) {
  for (int i = 0; i < 16; i++) SHA_TXT[i] = b1[i];
  DPORT_REG_WRITE(SHA_256_START_REG, 1);
  hwEsperar();
  for (int i = 0; i < 16; i++) SHA_TXT[i] = (i == 4) ? palavraNonce : b2[i];
  DPORT_REG_WRITE(SHA_256_CONTINUE_REG, 1);
  hwEsperar();
  DPORT_REG_WRITE(SHA_256_LOAD_REG, 1);
  hwEsperar();
  SHA_TXT[8] = 0x80000000u;
  for (int i = 9; i < 15; i++) SHA_TXT[i] = 0;
  SHA_TXT[15] = 256;
  DPORT_REG_WRITE(SHA_256_START_REG, 1);
  hwEsperar();
  DPORT_REG_WRITE(SHA_256_LOAD_REG, 1);
  hwEsperar();
  return _DPORT_REG_READ(SHA_TEXT_BASE + 28);
}

static void hwLerHash(uint32_t h[8]) { esp_dport_access_read_buffer(h, SHA_TEXT_BASE, 8); }

// hash final em software, no mesmo formato (estado do segundo SHA)
static void swHashNonce(const uint8_t cab80[80], uint32_t nonce, uint32_t h[8]) {
  uint32_t mid[8];
  uint8_t resto[64];
  prepararMidstate(cab80, mid, resto);
  escreverLE(resto + 16, nonce);
  uint32_t st[8];
  memcpy(st, mid, 32);
  sha256Comprimir(st, resto);
  uint8_t b2[64] = {0};
  for (int i = 0; i < 8; i++) { b2[4 * i] = st[i] >> 24; b2[4 * i + 1] = st[i] >> 16; b2[4 * i + 2] = st[i] >> 8; b2[4 * i + 3] = st[i]; }
  b2[32] = 0x80;
  b2[62] = 1;
  memcpy(h, SHA_H0, 32);
  sha256Comprimir(h, b2);
}

// autoteste: o acelerador dá o mesmo hash que o software para alguns cabeçalhos e nonces?
static bool hwAutoteste() {
  uint8_t cab[80];
  for (int i = 0; i < 80; i++) cab[i] = (uint8_t)(i * 37 + 11);
  uint32_t b1[16], b2[16];
  prepararBlocosHw(cab, b1, b2);
  bool ok = true;
  esp_sha_lock_engine(SHA2_256);
  for (uint32_t n = 0; n < 64 && ok; n += 7) {
    uint32_t hw[8], sw[8];
    uint32_t p7 = hwHashNonce(b1, b2, palavraNonceHw(n));
    hwLerHash(hw);
    swHashNonce(cab, n, sw);
    ok = memcmp(hw, sw, 32) == 0 && p7 == sw[7];
  }
  esp_sha_unlock_engine(SHA2_256);
  return ok;
}
