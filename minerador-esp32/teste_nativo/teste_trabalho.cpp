// Teste nativo (no PC) da montagem do trabalho Stratum do firmware ESP32.
// g++ -std=c++17 -O2 -I minerador-esp32/src minerador-esp32/teste_nativo/teste_trabalho.cpp -o t && ./t
#include <cstdio>
#include <cstring>
#include "ptg_trabalho.h"
#include "vetores.h"

static int falhas = 0;
#define CONFERE(c, msg) do { if (!(c)) { printf("FALHOU: %s\n", msg); falhas++; } } while (0)

int main() {
  uint8_t en1[4] = {0};
  int en2tam = 0;
  CONFERE(lerSubscribe(V_SUBSCRIBE, en1, en2tam), "lerSubscribe");
  CONFERE(en2tam == 4, "en2 tem 4 bytes");

  double dif = 0;
  CONFERE(lerDificuldade(V_SETDIF, dif), "lerDificuldade");
  CONFERE(dif == V_DIF, "valor da dificuldade");

  Notify n;
  CONFERE(lerNotify(V_NOTIFY, n), "lerNotify");
  CONFERE(n.limpar, "clean_jobs");
  uint8_t cab[80];
  CONFERE(montarTrabalho(n, en1, V_EN2, cab), "montarTrabalho");
  cab[76] = V_NONCE & 0xff; cab[77] = (V_NONCE >> 8) & 0xff; cab[78] = (V_NONCE >> 16) & 0xff; cab[79] = V_NONCE >> 24;
  // o ntime do vetor é o do notify + 5: o firmware usa o do notify, então ajusta aqui como o pool aceita
  cab[68] = V_NTIME & 0xff; cab[69] = (V_NTIME >> 8) & 0xff; cab[70] = (V_NTIME >> 16) & 0xff; cab[71] = V_NTIME >> 24;
  CONFERE(memcmp(cab, V_CABECALHO, 80) == 0, "cabeçalho igual ao do Python");

  uint32_t alvo[8];
  alvoDeDificuldade(V_DIF, alvo);
  CONFERE(memcmp(alvo, V_ALVO, 32) == 0, "alvo da dificuldade do vetor");
  alvoDeDificuldade(0.0001, alvo);
  CONFERE(memcmp(alvo, V_ALVO_0001, 32) == 0, "alvo de 0.0001");
  alvoDeDificuldade(0.3, alvo);
  CONFERE(memcmp(alvo, V_ALVO_0_3, 32) == 0, "alvo de 0.3");

  uint32_t mid[8];
  uint8_t resto[64];
  prepararMidstate(cab, mid, resto);
  CONFERE(testarNonce(mid, resto, V_NONCE, V_ALVO), "nonce do vetor aceito");
  CONFERE(!testarNonce(mid, resto, V_NONCE + 1, V_ALVO), "nonce+1 recusado");

  Notify ruim;
  CONFERE(!lerNotify("{\"method\":\"mining.notify\",\"params\":[\"1\",\"zz\"]}", ruim), "notify quebrado recusado");
  CONFERE(!lerNotify("lixo", ruim), "lixo recusado");

  // respostas no formato do pool (json.dumps põe espaço depois dos dois-pontos) e sem espaço
  long id; bool ok; bool erro;
  CONFERE(lerResposta("{\"id\": 10, \"result\": true, \"error\": null}", id, ok, erro) && id == 10 && ok && !erro, "resposta aceita com espaços");
  CONFERE(lerResposta("{\"id\":11,\"result\":true,\"error\":null}", id, ok, erro) && id == 11 && ok && !erro, "resposta aceita sem espaços");
  CONFERE(lerResposta("{\"id\": 12, \"result\": false, \"error\": [21, \"trabalho velho\", null]}", id, ok, erro) && id == 12 && !ok && erro, "resposta recusada");
  CONFERE(lerResposta("{\"id\": 2, \"result\": null, \"error\": [24, \"x\", null]}", id, ok, erro) && id == 2 && !ok && erro, "authorize recusado");
  CONFERE(!lerResposta("{\"id\": null, \"method\": \"mining.notify\", \"params\": []}", id, ok, erro), "notificação não é resposta");
  std::string msg;
  CONFERE(lerMensagemErro("{\"id\": 2, \"result\": false, \"error\": [24, \"endereço da rede antiga\", null]}", msg) && msg == "endereço da rede antiga", "mensagem de erro");

  // extranonce2 que não seja de 4 bytes não é aceito (o firmware só sabe montar 4)
  uint8_t en1b[4];
  int tam8 = 0;
  CONFERE(!lerSubscribe("{\"id\": 1, \"result\": [[], \"00000007\", 8], \"error\": null}", en1b, tam8),
          "en2 de 8 bytes recusado");

  // dificuldade alta (d*1e12 não cabe em 64 bits): igual ao pool para d inteiro
  const uint32_t alvo2e7[8] = {0x00000000u, 0x000000d6u, 0xbebe1650u, 0xa45d41fau, 0x76534373u, 0xf316e371u,
                               0x54003254u, 0xe6e221c8u};
  alvoDeDificuldade(2e7, alvo);
  CONFERE(memcmp(alvo, alvo2e7, 32) == 0, "alvo de 2e7 sem estouro");

  // mensagens reais do pool (capturadas no teste com a placa): a resposta do subscribe cita "mining.notify"
  // na lista de inscrições e não pode ser confundida com um trabalho
  CONFERE(!ehMetodo(V_SUBSCRIBE, "mining.notify"), "subscribe não é notify");
  CONFERE(!ehMetodo(V_SUBSCRIBE, "mining.set_difficulty"), "subscribe não é set_difficulty");
  CONFERE(ehMetodo(V_SETDIF, "mining.set_difficulty"), "set_difficulty reconhecido");
  const char *notifyReal = "{\"id\": null, \"method\": \"mining.notify\", \"params\": [\"6\", \"88c174ce17722b7192d5bcdaa56c1cbb426b90682d472273e6b881670aa36506\", \"02000000010000000000000000000000000000000000000000000000000000000000000000ffffffff1a5208\", \"0f2f506f72746769676120706f6f6c2fffffffff0200ca9a3b00000000160014bee1ecbc602255c6269d05bc0594adfc2fd844c30000000000000000266a24aa21a9ede2f61c3f71d1defd3fa999dfa36953755c690689799962b48bebd836974e8cf900000000\", [], \"20000000\", \"1e0fffff\", \"6af8deb4\", true]}";
  CONFERE(ehMetodo(notifyReal, "mining.notify"), "notify real reconhecido");
  Notify nr;
  CONFERE(lerNotify(notifyReal, nr), "notify real (ramo vazio) lido");
  CONFERE(ehMetodo("{\"id\":null,\"method\":\"mining.notify\",\"params\":[]}", "mining.notify"), "sem espaços");

  // acelerador de SHA da ESP32: modelo em software (START = estado inicial + bloco, CONTINUE = mais um bloco,
  // LOAD = o hash fica nas palavras 0..7 do texto, que servem direto de entrada para o segundo SHA)
  {
    uint32_t b1[16], b2[16];
    prepararBlocosHw(cab, b1, b2);          // cab do vetor, com o nonce e o ntime do vetor
    CONFERE(b2[4] == palavraNonceHw(V_NONCE), "nonce na palavra 4 do segundo bloco");
    uint32_t st[8], texto[16];
    uint8_t bytes[64];
    auto comprimirPalavras = [&](uint32_t estado[8], const uint32_t w[16]) {
      for (int i = 0; i < 16; i++) { bytes[4*i] = w[i] >> 24; bytes[4*i+1] = w[i] >> 16; bytes[4*i+2] = w[i] >> 8; bytes[4*i+3] = w[i]; }
      sha256Comprimir(estado, bytes);
    };
    memcpy(st, SHA_H0, 32); comprimirPalavras(st, b1);       // START
    comprimirPalavras(st, b2);                               // CONTINUE
    memcpy(texto, st, 32);                                   // LOAD
    completarSegundoHw(texto);                               // palavras 8..15
    memcpy(st, SHA_H0, 32); comprimirPalavras(st, texto);    // START
    CONFERE(atendeAlvo(st, V_ALVO), "hash do modelo do acelerador atende o alvo do vetor");
    b2[4] = palavraNonceHw(V_NONCE + 1);
    memcpy(st, SHA_H0, 32); comprimirPalavras(st, b1); comprimirPalavras(st, b2);
    memcpy(texto, st, 32); completarSegundoHw(texto);
    memcpy(st, SHA_H0, 32); comprimirPalavras(st, texto);
    CONFERE(!atendeAlvo(st, V_ALVO), "nonce+1 recusado no modelo do acelerador");
  }

  if (falhas) { printf("%d falha(s)\n", falhas); return 1; }
  printf("vetores OK\n");
  return 0;
}
