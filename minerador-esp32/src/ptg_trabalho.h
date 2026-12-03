// Trabalho Stratum da Portgiga em C++ puro (sem Arduino): testado no PC por teste_nativo/teste_trabalho.cpp.
// Convenções iguais às do pool (ptgpool/cabecalho.py e trabalho.py).
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <string>
#include <vector>
#include "sha_bloco.h"

struct Notify {
  std::string id;
  uint8_t prev[32];             // ordem interna (já desfeita a troca de palavras do Stratum)
  std::vector<uint8_t> coinb1, coinb2;
  std::vector<std::vector<uint8_t>> ramo;
  uint32_t versao = 0, nbits = 0, ntime = 0;
  bool limpar = false;
};

// ---------------------------------------------------------------- leitor JSON mínimo
static const char *pularEspacos(const char *p) { while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++; return p; }

static const char *lerTexto(const char *p, std::string &out) {   // p aponta para '"'
  p = pularEspacos(p);
  if (*p != '"') return nullptr;
  out.clear();
  for (p++; *p && *p != '"'; p++) {
    if (*p == '\\' && p[1]) p++;
    out += *p;
  }
  return *p == '"' ? p + 1 : nullptr;
}

static const char *acharParams(const char *json) {
  const char *p = strstr(json, "\"params\"");
  if (!p) return nullptr;
  p = pularEspacos(p + 8);
  if (*p != ':') return nullptr;
  p = pularEspacos(p + 1);
  return *p == '[' ? p + 1 : nullptr;
}

static bool hexParaVetor(const std::string &h, std::vector<uint8_t> &out) {
  if (h.size() % 2) return false;
  out.resize(h.size() / 2);
  for (size_t i = 0; i < out.size(); i++) {
    char b[3] = {h[2 * i], h[2 * i + 1], 0};
    char *fim;
    out[i] = (uint8_t)strtoul(b, &fim, 16);
    if (*fim) return false;
  }
  return true;
}

static bool hexParaU32(const std::string &h, uint32_t &v) {
  if (h.size() != 8) return false;
  char *fim;
  v = (uint32_t)strtoul(h.c_str(), &fim, 16);
  return *fim == 0;
}

static bool lerNotify(const char *json, Notify &n) {
  const char *p = acharParams(json);
  if (!p) return false;
  std::string s[4];
  for (int i = 0; i < 4; i++) {
    p = lerTexto(p, s[i]);
    if (!p) return false;
    p = pularEspacos(p);
    if (*p != ',') return false;
    p++;
  }
  n.id = s[0];
  std::vector<uint8_t> prev;
  if (!hexParaVetor(s[1], prev) || prev.size() != 32) return false;
  for (int i = 0; i < 32; i += 4) for (int j = 0; j < 4; j++) n.prev[i + j] = prev[i + 3 - j];
  if (!hexParaVetor(s[2], n.coinb1) || !hexParaVetor(s[3], n.coinb2)) return false;
  p = pularEspacos(p);
  if (*p != '[') return false;
  p = pularEspacos(p + 1);
  n.ramo.clear();
  while (*p == '"') {
    std::string r;
    p = lerTexto(p, r);
    std::vector<uint8_t> b;
    if (!p || !hexParaVetor(r, b) || b.size() != 32) return false;
    n.ramo.push_back(b);
    p = pularEspacos(p);
    if (*p == ',') p = pularEspacos(p + 1);
  }
  if (*p != ']') return false;
  p = pularEspacos(p + 1);
  uint32_t *campos[3] = {&n.versao, &n.nbits, &n.ntime};
  for (int i = 0; i < 3; i++) {
    if (*p != ',') return false;
    std::string h;
    p = lerTexto(p + 1, h);
    if (!p || !hexParaU32(h, *campos[i])) return false;
    p = pularEspacos(p);
  }
  if (*p != ',') return false;
  p = pularEspacos(p + 1);
  n.limpar = strncmp(p, "true", 4) == 0;
  return true;
}

static bool lerDificuldade(const char *json, double &d) {
  const char *p = acharParams(json);
  if (!p) return false;
  char *fim;
  d = strtod(pularEspacos(p), &fim);
  return fim != p && d > 0;
}

// resposta do mining.subscribe: {"id":1,"result":[[...], "en1hex", 4], ...}
static bool lerSubscribe(const char *json, uint8_t en1[4], int &en2tam) {
  const char *p = strstr(json, "\"result\"");
  if (!p) return false;
  p = strchr(p, '[');
  if (!p) return false;
  // pula o primeiro elemento (lista de inscrições) contando colchetes
  p = pularEspacos(p + 1);
  if (*p == '[') {
    int prof = 0;
    for (; *p; p++) {
      if (*p == '[') prof++;
      else if (*p == ']' && --prof == 0) { p++; break; }
    }
  }
  p = pularEspacos(p);
  if (*p != ',') return false;
  std::string h;
  p = lerTexto(p + 1, h);
  std::vector<uint8_t> b;
  if (!p || !hexParaVetor(h, b) || b.size() != 4) return false;
  memcpy(en1, b.data(), 4);
  p = pularEspacos(p);
  if (*p != ',') return false;
  en2tam = atoi(pularEspacos(p + 1));
  return en2tam == 4;   // o trabalho é montado com extranonce2 de 4 bytes
}

// ---------------------------------------------------------------- cabeçalho
static void escreverLE(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }

// cabeçalho de 80 bytes com nonce 0 e o ntime do notify
static bool montarTrabalho(const Notify &n, const uint8_t en1[4], uint32_t en2, uint8_t cab80[80]) {
  std::vector<uint8_t> cb(n.coinb1);
  cb.insert(cb.end(), en1, en1 + 4);
  uint8_t e2[4] = {(uint8_t)(en2 >> 24), (uint8_t)(en2 >> 16), (uint8_t)(en2 >> 8), (uint8_t)en2};
  cb.insert(cb.end(), e2, e2 + 4);
  cb.insert(cb.end(), n.coinb2.begin(), n.coinb2.end());
  uint8_t h[64];
  sha256Completo(cb.data(), cb.size(), h);
  sha256Completo(h, 32, h);
  for (const auto &r : n.ramo) {
    memcpy(h + 32, r.data(), 32);
    sha256Completo(h, 64, h);
    sha256Completo(h, 32, h);
  }
  escreverLE(cab80, n.versao);
  memcpy(cab80 + 4, n.prev, 32);
  memcpy(cab80 + 36, h, 32);
  escreverLE(cab80 + 68, n.ntime);
  escreverLE(cab80 + 72, n.nbits);
  escreverLE(cab80 + 76, 0);
  return true;
}

// mid: estado depois do primeiro bloco ("PTG\x01" + cab[0..60)). resto: segundo bloco já com o padding.
static void prepararMidstate(const uint8_t cab80[80], uint32_t mid[8], uint8_t resto[64]) {
  uint8_t b1[64] = {'P', 'T', 'G', 1};
  memcpy(b1 + 4, cab80, 60);
  memcpy(mid, SHA_H0, 32);
  sha256Comprimir(mid, b1);
  memset(resto, 0, 64);
  memcpy(resto, cab80 + 60, 20);
  resto[20] = 0x80;
  resto[62] = (84 * 8) >> 8;
  resto[63] = (84 * 8) & 0xff;
}

static inline uint32_t inverter32(uint32_t v) { return (v >> 24) | ((v >> 8) & 0xff00) | ((v << 8) & 0xff0000) | (v << 24); }

// h: estado final do segundo SHA. O hash é lido em little-endian: a palavra 7 invertida é a mais significativa.
static inline bool IRAM_ATTR atendeAlvo(const uint32_t h[8], const uint32_t alvo[8]) {
  for (int i = 0; i < 8; i++) {
    uint32_t v = inverter32(h[7 - i]);
    if (v != alvo[i]) return v < alvo[i];
  }
  return true;
}

// alvo[0] = 32 bits mais significativos do alvo de 256 bits (o hash é lido em little-endian)
static bool IRAM_ATTR testarNonce(const uint32_t mid[8], uint8_t resto[64], uint32_t nonce, const uint32_t alvo[8]) {
  escreverLE(resto + 16, nonce);
  uint32_t st[8];
  memcpy(st, mid, 32);
  sha256Comprimir(st, resto);
  uint8_t b2[64];
  for (int i = 0; i < 8; i++) { b2[4 * i] = st[i] >> 24; b2[4 * i + 1] = st[i] >> 16; b2[4 * i + 2] = st[i] >> 8; b2[4 * i + 3] = st[i]; }
  memset(b2 + 32, 0, 32);
  b2[32] = 0x80;
  b2[62] = 1;   // 256 bits
  uint32_t h[8];
  memcpy(h, SHA_H0, 32);
  sha256Comprimir(h, b2);
  return atendeAlvo(h, alvo);
}

// ---------------------------------------------------------------- acelerador de SHA da ESP32
// O acelerador da ESP32 (a original) não aceita um estado inicial: cada tentativa refaz o primeiro bloco.
// Ele recebe palavras de 32 bits big-endian; depois do LOAD o hash fica nas palavras 0..7 do texto, no mesmo
// formato, e serve direto de entrada para o segundo SHA (só falta escrever as palavras 8..15).
static inline uint32_t palavraBE(const uint8_t *p) { return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3]; }

// o nonce fica nos bytes 16..19 do segundo bloco, em little-endian: como palavra big-endian, invertido
static inline uint32_t palavraNonceHw(uint32_t nonce) { return inverter32(nonce); }

static void prepararBlocosHw(const uint8_t cab80[80], uint32_t b1[16], uint32_t b2[16]) {
  uint8_t bloco1[64] = {'P', 'T', 'G', 1};
  memcpy(bloco1 + 4, cab80, 60);
  uint8_t bloco2[64] = {0};
  memcpy(bloco2, cab80 + 60, 20);
  bloco2[20] = 0x80;
  bloco2[62] = (84 * 8) >> 8;
  bloco2[63] = (84 * 8) & 0xff;
  for (int i = 0; i < 16; i++) { b1[i] = palavraBE(bloco1 + 4 * i); b2[i] = palavraBE(bloco2 + 4 * i); }
}

// segundo SHA: 32 bytes do primeiro hash (palavras 0..7, já no lugar) + padding de uma mensagem de 256 bits
static inline void completarSegundoHw(uint32_t texto[16]) {
  texto[8] = 0x80000000u;
  for (int i = 9; i < 15; i++) texto[i] = 0;
  texto[15] = 256;
}

// alvo = floor(0xFFFF * 2^208 * 10^12 / round(d * 10^12)), igual ao pool; divisão longa bit a bit
static void alvoDeDificuldade(double d, uint32_t alvo[8]) {
  uint64_t escala, numer;
  if (d < 1e7) {
    escala = (uint64_t)(d * 1e12 + 0.5);
    numer = 65535ULL * 1000000000000ULL;   // < 2^56
  } else {
    // d*1e12 não caberia em 64 bits: 0xFFFF*2^208 / ceil(d) (igual ao pool para d inteiro, um pouco menor senão)
    escala = (uint64_t)ceil(d);
    numer = 65535ULL;
  }
  if (escala == 0) escala = 1;
  // N = numer << 208, com 264 bits; quociente em 9 palavras (a de cima só serve para saturar)
  uint32_t q[9] = {0};
  uint64_t rem = 0;
  for (int bit = 263; bit >= 0; bit--) {
    int b = bit - 208;
    uint32_t nb = (b >= 0 && b < 56) ? (uint32_t)((numer >> b) & 1) : 0;
    rem = (rem << 1) | nb;
    if (rem >= escala) {
      rem -= escala;
      int palavra = 8 - bit / 32;
      if (palavra >= 0) q[palavra] |= 1u << (bit % 32);
    }
  }
  bool satura = false;
  // bits 256..263 caem na palavra de índice 0 (q[0]); as de 1..8 são o alvo
  if (q[0]) satura = true;
  for (int i = 0; i < 8; i++) alvo[i] = satura ? 0xffffffffu : q[i + 1];
}

// ---------------------------------------------------------------- respostas do pool
// valor depois de "chave": (aceita espaço depois dos dois-pontos, como o json.dumps do pool manda)
static const char *valorDe(const char *json, const char *chave) {
  std::string k = std::string("\"") + chave + "\"";
  const char *p = strstr(json, k.c_str());
  if (!p) return nullptr;
  p = pularEspacos(p + k.size());
  if (*p != ':') return nullptr;
  return pularEspacos(p + 1);
}

// a mensagem é a chamada `metodo` do pool? (olha o campo "method", não qualquer menção ao nome)
static bool ehMetodo(const char *json, const char *metodo) {
  const char *v = valorDe(json, "method");
  if (!v || *v != '"') return false;
  size_t n = strlen(metodo);
  return strncmp(v + 1, metodo, n) == 0 && v[1 + n] == '"';
}

// resposta a um pedido nosso (id numérico). ok = "result": true; erro = "error" diferente de null
static bool lerResposta(const char *json, long &id, bool &ok, bool &erro) {
  const char *p = valorDe(json, "id");
  if (!p || *p < '0' || *p > '9') return false;
  id = strtol(p, nullptr, 10);
  const char *r = valorDe(json, "result");
  ok = r && strncmp(r, "true", 4) == 0;
  const char *e = valorDe(json, "error");
  erro = e && strncmp(e, "null", 4) != 0;
  return true;
}

// texto do erro: "error": [código, "mensagem", ...]
static bool lerMensagemErro(const char *json, std::string &msg) {
  const char *e = valorDe(json, "error");
  if (!e || *e != '[') return false;
  e = strchr(e, ',');
  if (!e) return false;
  return lerTexto(e + 1, msg) != nullptr;
}
