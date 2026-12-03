// Atualização sem cabo (OTA) do minerador Portgiga.
//
// A placa confere https://portgiga.pages.dev/firmware/esp32.json 1 min depois de ligar e depois a cada ~6 h:
//   {"versao": "2.5.1", "url": "https://portgiga.pages.dev/firmware/....bin", "sha256": "...", "tamanho": N,
//    "assinatura": "<ECDSA P-256 em DER, hex>"}
// Só instala se: a versão for maior que a atual, não estiver marcada como ruim, a assinatura bater com a chave
// pública abaixo (a chave privada fica só no PC do dono) e o sha256 do arquivo baixado bater com o do manifesto.
// Mensagem assinada: "portgiga-ota:esp32:" + versao + ":" + sha256 + ":" + tamanho
//
// Volta sozinha para a versão anterior se a nova reiniciar 3 vezes seguidas ou ficar 15 min sem nenhuma cota
// aceita; a versão que falhou fica marcada como ruim e não é baixada de novo.
#pragma once
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Update.h>
#include <Preferences.h>
#include "esp_ota_ops.h"
#include "mbedtls/sha256.h"
#include "mbedtls/pk.h"
#include "certificados.h"

static const char *OTA_MANIFESTO = "https://portgiga.pages.dev/firmware/esp32.json";
static const char *OTA_PREFIXO_URL = "https://portgiga.pages.dev/firmware/";
static const char OTA_CHAVE_PUBLICA[] =
  "-----BEGIN PUBLIC KEY-----\n"
  "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAErcjP682bw+ysPS7Xf6HDqqTUa1le\n"
  "ik5W/F91Hlrs6oQLarLP7dcXPGTSajSy2t8M4/yzp3qH7xIZL/r4VhZlvg==\n"
  "-----END PUBLIC KEY-----\n";
static const uint32_t OTA_INTERVALO_MS = 6UL * 3600UL * 1000UL;
static const uint32_t OTA_PRAZO_COTA_MS = 15UL * 60UL * 1000UL;
static const uint8_t OTA_MAX_BOOTS = 3;

String otaStatus = "ainda nao conferiu";
bool otaEmTeste = false;            // rodando uma versão recém-instalada que ainda não provou que minera
uint32_t otaProxima = 60000;        // primeira conferência 1 min depois de ligar

// "2.5.1" -> 2005001 (até 3 partes; o que não for número conta 0)
uint32_t otaNumero(const String &v) {
  uint32_t partes[3] = {0, 0, 0};
  int p = 0;
  for (size_t i = 0; i < v.length() && p < 3; i++) {
    char c = v[i];
    if (c == '.') p++;
    else if (c >= '0' && c <= '9') partes[p] = partes[p] * 10 + (c - '0');
    else break;
  }
  return partes[0] * 1000000UL + partes[1] * 1000UL + partes[2];
}

// valor de "chave": "texto" ou "chave": 123 num JSON simples (sem objetos aninhados)
String otaCampo(const String &j, const char *chave) {
  String k = String("\"") + chave + "\"";
  int i = j.indexOf(k);
  if (i < 0) return "";
  i = j.indexOf(':', i + k.length());
  if (i < 0) return "";
  i++;
  while (i < (int)j.length() && (j[i] == ' ' || j[i] == '\n')) i++;
  if (i < (int)j.length() && j[i] == '"') {
    int f = j.indexOf('"', i + 1);
    return f < 0 ? "" : j.substring(i + 1, f);
  }
  int f = i;
  while (f < (int)j.length() && isdigit((unsigned char)j[f])) f++;
  return j.substring(i, f);
}

bool otaHexParaBytes(const String &h, uint8_t *saida, size_t max, size_t &n) {
  if (h.length() % 2 || h.length() / 2 > max) return false;
  n = h.length() / 2;
  for (size_t i = 0; i < n; i++) {
    char a = h[2 * i], b = h[2 * i + 1];
    if (!isxdigit((unsigned char)a) || !isxdigit((unsigned char)b)) return false;
    saida[i] = (uint8_t)strtol(String(h.substring(2 * i, 2 * i + 2)).c_str(), nullptr, 16);
  }
  return true;
}

bool otaAssinaturaOk(const String &mensagem, const String &assinaturaHex) {
  uint8_t sig[80];
  size_t nSig;
  if (!otaHexParaBytes(assinaturaHex, sig, sizeof(sig), nSig)) return false;
  uint8_t hash[32];
  mbedtls_sha256((const unsigned char *)mensagem.c_str(), mensagem.length(), hash, 0);
  mbedtls_pk_context pk;
  mbedtls_pk_init(&pk);
  bool ok = mbedtls_pk_parse_public_key(&pk, (const unsigned char *)OTA_CHAVE_PUBLICA, sizeof(OTA_CHAVE_PUBLICA)) == 0 &&
            mbedtls_pk_verify(&pk, MBEDTLS_MD_SHA256, hash, sizeof(hash), sig, nSig) == 0;
  mbedtls_pk_free(&pk);
  return ok;
}

String otaHex(const uint8_t *b, size_t n) {
  static const char *d = "0123456789abcdef";
  String r;
  r.reserve(n * 2);
  for (size_t i = 0; i < n; i++) { r += d[b[i] >> 4]; r += d[b[i] & 15]; }
  return r;
}

// volta para a partição que estava rodando antes da atualização e marca a versão atual como ruim
void otaVoltar(const char *motivo) {
  Preferences p;
  p.begin("ota", false);
  String anterior = p.getString("anterior", "");
  p.putString("ruim", VERSAO);
  p.putBool("teste", false);
  p.putUChar("boots", 0);
  p.end();
  Serial.printf("ATUALIZACAO: a versao %s falhou (%s); voltando para a anterior (%s)\n", VERSAO, motivo, anterior.c_str());
  const esp_partition_t *part = anterior.length()
      ? esp_partition_find_first(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_ANY, anterior.c_str()) : nullptr;
  if (part) esp_ota_set_boot_partition(part);
  delay(300);
  ESP.restart();
}

// chamar no começo do setup: conta os boots de uma versão recém-instalada
void otaAoIniciar() {
  Preferences p;
  p.begin("ota", false);
  otaEmTeste = p.getBool("teste", false);
  if (otaEmTeste) {
    uint8_t boots = p.getUChar("boots", 0) + 1;
    p.putUChar("boots", boots);
    p.end();
    Serial.printf("ATUALIZACAO: versao %s em teste (boot %u de %u)\n", VERSAO, boots, OTA_MAX_BOOTS);
    if (boots > OTA_MAX_BOOTS) otaVoltar("reiniciou varias vezes");
    otaStatus = "versao nova em teste";
    return;
  }
  p.end();
}

// chamar a cada cota aceita: a versão nova provou que minera
void otaConfirmar() {
  if (!otaEmTeste) return;
  otaEmTeste = false;
  Preferences p;
  p.begin("ota", false);
  p.putBool("teste", false);
  p.putUChar("boots", 0);
  p.end();
  otaStatus = "versao " + String(VERSAO) + " confirmada";
  Serial.printf("ATUALIZACAO: versao %s confirmada (cota aceita)\n", VERSAO);
}

bool otaBaixarEInstalar(const String &url, const String &shaEsperado, uint32_t tamanho, const String &versao) {
  WiFiClientSecure c;
  c.setCACert(CERTIFICADOS_RAIZ);
  HTTPClient http;
  http.setTimeout(20000);
  if (!http.begin(c, url)) { otaStatus = "nao abriu o endereco do arquivo"; return false; }
  int cod = http.GET();
  if (cod != 200) { otaStatus = "download recusado (" + String(cod) + ")"; http.end(); return false; }
  if ((uint32_t)http.getSize() != tamanho) { otaStatus = "tamanho diferente do manifesto"; http.end(); return false; }
  if (!Update.begin(tamanho)) { otaStatus = "sem espaco para a atualizacao"; http.end(); return false; }
  mbedtls_sha256_context sha;
  mbedtls_sha256_init(&sha);
  mbedtls_sha256_starts(&sha, 0);
  WiFiClient *s = http.getStreamPtr();
  std::unique_ptr<uint8_t[]> buf(new uint8_t[4096]);
  uint32_t lidos = 0, ultimoDado = millis();
  while (lidos < tamanho && millis() - ultimoDado < 20000) {
    size_t n = s->available();
    if (!n) { delay(2); continue; }
    n = s->readBytes(buf.get(), min((size_t)4096, (size_t)(tamanho - lidos)));
    if (!n) continue;
    mbedtls_sha256_update(&sha, buf.get(), n);
    if (Update.write(buf.get(), n) != n) break;
    lidos += n;
    ultimoDado = millis();
    digitalWrite(2, (lidos / 32768) % 2);   // LED piscando enquanto baixa
  }
  http.end();
  uint8_t h[32];
  mbedtls_sha256_finish(&sha, h);
  mbedtls_sha256_free(&sha);
  if (lidos != tamanho || otaHex(h, 32) != shaEsperado) {
    Update.abort();
    otaStatus = lidos != tamanho ? "download incompleto" : "arquivo baixado nao confere (sha256)";
    Serial.println("ATUALIZACAO: " + otaStatus);
    return false;
  }
  const esp_partition_t *rodando = esp_ota_get_running_partition();
  if (!Update.end(true)) { otaStatus = "falha ao gravar"; return false; }
  Preferences p;
  p.begin("ota", false);
  p.putBool("teste", true);
  p.putUChar("boots", 0);
  p.putString("anterior", rodando ? rodando->label : "");
  p.end();
  Serial.printf("ATUALIZACAO: versao %s instalada, reiniciando\n", versao.c_str());
  delay(300);
  ESP.restart();
  return true;
}

// confere o manifesto e instala se houver versão nova assinada
void otaVerificar() {
  WiFiClientSecure c;
  c.setCACert(CERTIFICADOS_RAIZ);
  HTTPClient http;
  http.setTimeout(10000);
  if (!http.begin(c, OTA_MANIFESTO)) { otaStatus = "nao abriu o manifesto"; return; }
  int cod = http.GET();
  String j = cod == 200 ? http.getString() : "";
  http.end();
  if (cod != 200) { otaStatus = "manifesto indisponivel (" + String(cod) + ")"; return; }
  String versao = otaCampo(j, "versao"), url = otaCampo(j, "url"), sha = otaCampo(j, "sha256");
  uint32_t tamanho = otaCampo(j, "tamanho").toInt();
  String assinatura = otaCampo(j, "assinatura");
  Preferences p;
  p.begin("ota", true);
  String ruim = p.getString("ruim", "");
  p.end();
  if (!versao.length() || otaNumero(versao) <= otaNumero(VERSAO)) { otaStatus = "em dia (versao " + String(VERSAO) + ")"; return; }
  if (versao == ruim) { otaStatus = "versao " + versao + " falhou antes nesta placa: ignorada"; return; }
  if (!url.startsWith(OTA_PREFIXO_URL) || sha.length() != 64 || tamanho < 100000 || tamanho > 1300000) {
    otaStatus = "manifesto invalido"; return;
  }
  String mensagem = "portgiga-ota:esp32:" + versao + ":" + sha + ":" + String(tamanho);
  if (!otaAssinaturaOk(mensagem, assinatura)) { otaStatus = "assinatura da versao " + versao + " NAO confere: recusada"; Serial.println("ATUALIZACAO: " + otaStatus); return; }
  Serial.printf("ATUALIZACAO: versao %s disponivel (assinatura ok), baixando %u bytes\n", versao.c_str(), tamanho);
  otaStatus = "baixando a versao " + versao;
  otaBaixarEInstalar(url, sha, tamanho, versao);
}

// chamar no loop (com Wi-Fi): confere na hora marcada e vigia a versão em teste
void otaVigiar() {
  if (otaEmTeste && millis() > OTA_PRAZO_COTA_MS) otaVoltar("15 min sem cota aceita");
  if ((int32_t)(millis() - otaProxima) >= 0) {
    otaVerificar();
    otaProxima = millis() + OTA_INTERVALO_MS + (esp_random() % (30UL * 60UL * 1000UL));
  }
}
