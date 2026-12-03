// MINERADOR DA REDE PORTGIGA (PTG) - ESP32 - versao 2 (Stratum)
// Conecta num pool Stratum da Portgiga, recebe trabalhos e procura o nonce em que
// SHA256d("PTG\x01" + cabecalho do bloco) fica abaixo do alvo da cota. Cada bloco achado pelo pool
// paga direto, dentro do proprio bloco, todo mundo que mandou cotas.
//
// Configuracao sem programar: na primeira vez (ou segurando o botao BOOT por 5 s com a placa ligada) ela cria
// a rede Wi-Fi "Portgiga-XXXXXX". Conecte o celular nela e preencha Wi-Fi, endereco, nome e pool.
// Depois de configurada, a mesma pagina fica em http://<ip da placa>/ para ver o status ou mudar algo.
//
// LED azul: piscada curta = cota aceita | aceso direto = conectando no Wi-Fi |
//           piscando devagar = pool fora do ar | duas piscadas seguidas = modo configuracao
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <DNSServer.h>
#include <Preferences.h>
#include "mbedtls/sha256.h"
#include "ptg_trabalho.h"
#include "sha_hw.h"
#include "certificados.h"

#ifndef PTG_VERSAO
#define PTG_VERSAO "2.5.4"
#endif
static const char *VERSAO = PTG_VERSAO;
static const char *LINK_FIXO = "https://portgiga.pages.dev/link.json";   // link do dia do túnel (modo "auto")
#include "ota.h"   // atualização sem cabo (usa VERSAO)
static const int LED = 2;
static const int BOTAO = 0;   // botao BOOT da placa

Preferences prefs;
WebServer web(80);
DNSServer dns;
String cfgSsid, cfgSenha, cfgCarteira, cfgNome, cfgPool, cfgPinHash, pinAP;
uint8_t errosPin = 0;
uint32_t bloqueadoAte = 0;
String idMinerador, ultimoStatus = "iniciando";
uint32_t aceitas = 0, recusadas = 0;
float ultimaVelocidade = 0;
bool modoConfig = false;
uint32_t wifiForaDesde = 0, wifiUltimaTentativa = 0;   // reconexao no meio da mineracao
uint32_t falhasHw = 0;
#ifdef AUDITORIA_HW
uint32_t auditadas = 0, divergentes = 0;
#endif        // candidatas do acelerador que o software não confirmou
bool usarHw = false;          // acelerador de SHA da ESP32 (decidido pelo autoteste no começo)
uint32_t blocoHw1[16], blocoHw2[16];

// ------------------------------------------------------------------ utilidades
String html(const String &s) {
  String r = s;
  r.replace("&", "&amp;"); r.replace("<", "&lt;"); r.replace(">", "&gt;"); r.replace("\"", "&quot;");
  return r;
}

// endereco da rede nova: ptg1q + 38 letras do alfabeto bech32 (43 no total)
bool carteiraValida(const String &c) {
  if (c.length() != 43 || !c.startsWith("ptg1q")) return false;
  const char *alfabeto = "qpzry9x8gf2tvdw0s3jn54khce6mua7l";
  for (int i = 4; i < 43; i++) if (!strchr(alfabeto, c[i])) return false;
  return true;
}

// pool pela internet: "auto" (link do dia em portgiga.pages.dev) ou "wss://host/caminho" (Stratum por WebSocket com TLS)
bool poolPelaInternet(const String &pool) {
  String p = pool;
  p.trim();
  p.toLowerCase();
  return p == "auto" || p.startsWith("wss://");
}

// "host:porta" -> partes; sem porta usa 3333 ("auto" e "wss://..." também valem)
bool separarPool(const String &pool, String &host, uint16_t &porta) {
  String p = pool;
  p.trim();
  if (p.equalsIgnoreCase("auto")) { host = "auto"; porta = 443; return true; }
  if (p.startsWith("wss://")) {
    String r = p.substring(6);
    int barra = r.indexOf('/');
    host = barra < 0 ? r : r.substring(0, barra);
    porta = 443;
    return host.length() > 3 && host.indexOf(':') < 0 && host.indexOf(' ') < 0;
  }
  p.replace("stratum+tcp://", "");
  int i = p.lastIndexOf(':');
  host = i < 0 ? p : p.substring(0, i);
  long n = i < 0 ? 3333 : p.substring(i + 1).toInt();
  porta = (uint16_t)n;
  return host.length() > 0 && n > 0 && n < 65536;
}

// nome da placa no usuario Stratum (carteira.nome): sem espacos nem pontos
String nomeStratum() {
  String n = cfgNome.length() ? cfgNome : idMinerador;
  String r;
  for (unsigned char c : n) r += (isalnum(c) || c == '-' || c == '_') ? (char)c : '_';
  return r.substring(0, 32);
}

// senha da placa (igual à v1.4/1.5): guarda só o hash (sha256 de "portgiga-pin:" + id da placa + senha)
String hashPin(const String &pin) {
  String t = "portgiga-pin:" + idMinerador + ":" + pin;
  uint8_t h[32];
  mbedtls_sha256((const unsigned char *)t.c_str(), t.length(), h, 0);
  String r;
  char b[3];
  for (int i = 0; i < 32; i++) { snprintf(b, sizeof(b), "%02x", h[i]); r += b; }
  return r;
}

bool pinValido(const String &p) { return p.length() >= 8 && p.length() <= 32; }

// confere a senha com bloqueio contra tentativa e erro; devolve "" se ok, ou o motivo
String conferirPin(const String &pin) {
  if (!cfgPinHash.length()) return "";
  if (bloqueadoAte && (int32_t)(millis() - bloqueadoAte) < 0) return "Muitas senhas erradas: espere 5 minutos";
  if (hashPin(pin) == cfgPinHash) { errosPin = 0; bloqueadoAte = 0; return ""; }
  if (++errosPin >= 5) { bloqueadoAte = millis() + 300000; errosPin = 0; }
  return "Senha da placa errada";
}

void carregarConfig() {
  prefs.begin("portgiga", true);
  cfgSsid = prefs.getString("ssid", "");
  cfgSenha = prefs.getString("senha", "");
  cfgCarteira = prefs.getString("carteira", "");
  cfgNome = prefs.getString("nome", "");
  cfgPool = prefs.getString("pool", "");
  cfgPinHash = prefs.getString("pin", "");
  pinAP = prefs.getString("pinap", "");      // a rede Wi-Fi de configuração precisa da senha em si (WPA2)
  prefs.end();
  // v2.5.4: a pool saiu do PC de casa (10.0.0.186) e foi para o servidor da rede. Placas que apontavam
  // para o PC passam sozinhas para o endereço fixo (uma vez só; quem configurou outra pool não muda).
  if (cfgPool == "10.0.0.186:3333" || cfgPool == "10.0.0.186") {
    cfgPool = "pool.portgiga.com.br:3333";
    prefs.begin("portgiga", false);
    prefs.putString("pool", cfgPool);
    prefs.end();
  }
}

void salvarConfig(const String &ssid, const String &senha, const String &carteira, const String &nome, String pool, const String &novoPin = "") {
  pool.trim();
  prefs.begin("portgiga", false);
  prefs.putString("ssid", ssid);
  prefs.putString("senha", senha);
  prefs.putString("carteira", carteira);
  prefs.putString("nome", nome);
  prefs.putString("pool", pool);
  if (novoPin.length()) { prefs.putString("pin", hashPin(novoPin)); prefs.putString("pinap", novoPin); }
  prefs.putBool("config", false);
  prefs.end();
}

// segurar o BOOT por 5 s com a placa ligada = volta para o modo configuracao
void checarBotao() {
  static uint32_t apertadoDesde = 0;
  if (digitalRead(BOTAO) == LOW) {
    if (!apertadoDesde) apertadoDesde = millis();
    if (millis() - apertadoDesde > 5000) {
      Serial.println("BOOT segurado por 5 s: entrando no modo configuracao");
      prefs.begin("portgiga", false);
      prefs.putBool("config", true);
      prefs.end();
      for (int i = 0; i < 10; i++) { digitalWrite(LED, i % 2); delay(80); }
      ESP.restart();
    }
  } else apertadoDesde = 0;
}

// ------------------------------------------------------------------ pagina de configuracao
const char CSS[] PROGMEM = "<style>body{font-family:system-ui,sans-serif;background:#0a120e;color:#e6f0ea;margin:0;padding:16px}"
  ".c{max-width:460px;margin:0 auto;background:#111d17;border:1px solid #1d2e25;border-radius:16px;padding:18px}"
  "h1{font-size:20px;margin:0 0 4px}p{color:#93a69b;font-size:13px}label{display:block;font-size:12px;color:#93a69b;margin-top:12px}"
  "input,select{width:100%;box-sizing:border-box;padding:11px;border-radius:10px;border:1px solid #1d2e25;background:#0a120e;color:#e6f0ea;font-size:15px;margin-top:4px}"
  "button{width:100%;margin-top:18px;padding:13px;border:0;border-radius:12px;background:#3ccf7d;color:#06210f;font-weight:700;font-size:16px}"
  ".s{background:#14301f;border-radius:10px;padding:10px;font-size:13px;margin-top:10px}.e{color:#ef6b5c}b{color:#fff}</style>";

void paginaConfig() {
  String redes;
  int n = WiFi.scanComplete();
  if (n == WIFI_SCAN_FAILED || n == WIFI_SCAN_RUNNING) n = 0;
  for (int i = 0; i < n; i++) {
    String s = WiFi.SSID(i);
    if (s.length() && redes.indexOf(">" + html(s) + "<") < 0) redes += "<option value=\"" + html(s) + "\">" + html(s) + "</option>";
  }
  WiFi.scanNetworks(true);   // atualiza a lista para a proxima vez
  String h = F("<!doctype html><html lang='pt-br'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Minerador Portgiga</title>");
  h += FPSTR(CSS);
  h += F("</head><body><div class='c'><h1>&#127795; Minerador Portgiga</h1><p>Preencha e toque em Salvar. A placa reinicia e comeca a minerar.</p>");
  if (!modoConfig) {
    h += "<div class='s'>Status: <b>" + html(ultimoStatus) + "</b><br>Cotas aceitas: <b>" + String(aceitas) + "</b> | recusadas: " + String(recusadas) +
         "<br>Velocidade: <b>" + String(ultimaVelocidade / 1000.0, 1) + " kH/s</b> (" + String(usarHw ? "acelerador" : "software") + ")<br>Pool: " + html(cfgPool) + "<br>ID: " + idMinerador + " | versao " + VERSAO + "<br>Atualizacao sem cabo: " + html(otaStatus) + "</div>";
  }
  if (!modoConfig) {
    h += F("<p>Para mudar o Wi-Fi, a carteira ou o pool, segure o botao BOOT da placa por 5 segundos: ela abre a rede de configuracao.</p></div></body></html>");
    web.send(200, "text/html; charset=utf-8", h);
    return;
  }
  if (web.hasArg("erro")) h += "<p class='e'>" + html(web.arg("erro")) + "</p>";
  h += F("<form method='post' action='/salvar'><label>Rede Wi-Fi da casa (2,4 GHz)</label><input name='ssid' list='redes' required value='");
  h += html(cfgSsid) + "'><datalist id='redes'>" + redes + "</datalist>";
  h += F("<label>Senha do Wi-Fi</label><input name='senha' type='password' placeholder='(deixe vazio para manter a atual)'>");
  h += F("<label>Endereco da rede nova que recebe as moedas (ptg1q...)</label><input name='carteira' required placeholder='ptg1q...' value='");
  h += html(cfgCarteira) + F("'><label>Nome deste minerador no painel</label><input name='nome' maxlength='24' placeholder='ex.: Placa do Joao' value='");
  h += html(cfgNome) + F("'><label>Pool: escreva <b>auto</b> para minerar pela internet (de qualquer lugar), ou endereco:porta na rede da casa do servidor</label><input name='pool' required placeholder='auto' value='");
  h += html(cfgPool.length() ? cfgPool : String("auto")) + "'>";
  if (cfgPinHash.length()) {
    h += F("<label>Senha da placa (obrigatoria para salvar)</label><input name='pin' type='password' required autocomplete='current-password'>"
           "<label>Nova senha da placa (opcional, 8 a 32 caracteres)</label><input name='novopin' type='password' minlength='8' maxlength='32' autocomplete='new-password'>");
  } else {
    h += F("<label>Crie a senha da placa (8 a 32 caracteres; protege a configuracao)</label>"
           "<input name='novopin' type='password' required minlength='8' maxlength='32' autocomplete='new-password'>"
           "<label>Repita a senha da placa</label><input name='novopin2' type='password' required minlength='8' maxlength='32'>");
  }
  h += F("<button>Salvar e comecar a minerar</button></form>"
       "<p>O endereco da rede nova aparece no painel da Portgiga, na aba Carteira, no cartao Rede nova.</p></div></body></html>");
  web.send(200, "text/html; charset=utf-8", h);
}

void voltarComErro(const String &msg) {
  String m = msg;
  m.replace(" ", "+");
  web.sendHeader("Location", "/?erro=" + m);
  web.send(303);
}

void salvarDoFormulario() {
  String motivo = conferirPin(web.arg("pin"));
  if (motivo.length()) { voltarComErro(motivo); return; }
  String novoPin = web.arg("novopin");
  if (!cfgPinHash.length()) {                       // primeira configuracao: a senha da placa e obrigatoria
    if (!pinValido(novoPin)) { voltarComErro("Crie uma senha da placa com 8 a 32 caracteres"); return; }
    if (novoPin != web.arg("novopin2")) { voltarComErro("As senhas da placa nao sao iguais"); return; }
  } else if (novoPin.length() && !pinValido(novoPin)) { voltarComErro("A nova senha da placa precisa de 8 a 32 caracteres"); return; }
  String carteira = web.arg("carteira");
  carteira.trim();
  carteira.toLowerCase();
  String senha = web.arg("senha");
  if (!senha.length() && web.arg("ssid") == cfgSsid) senha = cfgSenha;
  if (!carteiraValida(carteira)) {
    web.sendHeader("Location", "/?erro=Endereco+invalido:+deve+comecar+com+ptg1q+e+ter+43+caracteres");
    web.send(303);
    return;
  }
  String host;
  uint16_t porta;
  if (!separarPool(web.arg("pool"), host, porta)) {
    web.sendHeader("Location", "/?erro=Pool+invalido:+use+auto+ou+endereco:porta");
    web.send(303);
    return;
  }
  salvarConfig(web.arg("ssid"), senha, carteira, web.arg("nome").substring(0, 24), web.arg("pool"), novoPin);
  web.send(200, "text/html; charset=utf-8", String(F("<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>")) +
           FPSTR(CSS) + F("<div class='c'><h1>Salvo!</h1><p>A placa vai reiniciar e conectar no seu Wi-Fi. Quando o LED azul der piscadas curtas, ela esta minerando. "
           "Confira o nome dela no painel da rede.</p></div>"));
  delay(1500);
  ESP.restart();
}

void iniciarModoConfig() {
  modoConfig = true;
  String rede = "Portgiga-" + idMinerador.substring(6);
  WiFi.mode(WIFI_AP_STA);
  if (cfgPinHash.length() && pinAP.length() >= 8) WiFi.softAP(rede.c_str(), pinAP.c_str());   // WPA2 com a senha da placa
  else WiFi.softAP(rede.c_str());
  WiFi.scanNetworks(true);
  dns.start(53, "*", WiFi.softAPIP());   // qualquer endereco digitado cai na pagina de configuracao
  web.on("/", paginaConfig);
  web.on("/salvar", HTTP_POST, salvarDoFormulario);
  web.onNotFound([] { web.sendHeader("Location", "http://192.168.4.1/"); web.send(302); });
  web.begin();
  Serial.println("MODO CONFIGURACAO: conecte na rede Wi-Fi '" + rede + "' e abra http://192.168.4.1/");
  uint32_t inicio = millis();
  for (;;) {
    dns.processNextRequest();
    web.handleClient();
    uint32_t t = millis() % 1200;
    digitalWrite(LED, t < 100 || (t > 200 && t < 300));
    // 10 min sem ninguem configurar e ja existe configuracao: tenta minerar de novo (ex.: o Wi-Fi da casa caiu)
    if (cfgSsid.length() && carteiraValida(cfgCarteira) && cfgPool.length() && millis() - inicio > 600000) ESP.restart();
    delay(2);
  }
}

// configuracao pelo cabo USB (para quem grava muitas placas):
// CONFIG rede|senha|carteira|nome|pool|senha_da_placa   (a senha da placa e opcional; vazia = mantem a atual)
void checarSerial() {
  if (!Serial.available()) return;
  String l = Serial.readStringUntil('\n');
  l.trim();
  if (!l.startsWith("CONFIG ")) return;
  String p[6];
  int ini = 7;
  for (int i = 0; i < 6; i++) {
    int f = l.indexOf('|', ini);
    p[i] = f < 0 ? l.substring(ini) : l.substring(ini, f);
    ini = f + 1;
    if (f < 0) break;
  }
  String host;
  uint16_t porta;
  if (!carteiraValida(p[2])) { Serial.println("CONFIG recusada: endereco invalido (ptg1q..., 43 letras)"); return; }
  if (!separarPool(p[4], host, porta)) { Serial.println("CONFIG recusada: pool invalido (auto, wss://... ou endereco:porta)"); return; }
  if (p[5].length() && !pinValido(p[5])) { Serial.println("CONFIG recusada: senha da placa precisa de 8 a 32 caracteres"); return; }
  salvarConfig(p[0], p[1], p[2], p[3], p[4], p[5]);
  Serial.println("CONFIG salva, reiniciando");
  delay(300);
  ESP.restart();
}

// ------------------------------------------------------------------ mineracao
void setup() {
  pinMode(LED, OUTPUT);
  pinMode(BOTAO, INPUT_PULLUP);
  digitalWrite(LED, HIGH);
  Serial.begin(115200);
  Serial.setTimeout(200);
  // o laço roda no núcleo 0 (ARDUINO_RUNNING_CORE=0): o aperto de mão TLS e os lotes de hash ocupam o núcleo por
  // segundos e o vigia da tarefa ociosa reiniciaria a placa. O Wi-Fi tem prioridade maior e continua rodando.
  disableCore0WDT();
  delay(300);
  uint8_t mac[6];
  WiFi.macAddress(mac);
  char id[20];
  snprintf(id, sizeof(id), "esp32-%02x%02x%02x", mac[3], mac[4], mac[5]);
  idMinerador = id;
  carregarConfig();
  Serial.printf("\nMINERADOR PORTGIGA v%s %s\n", VERSAO, id);
  otaAoIniciar();
#ifdef PTG_TESTE_QUEBRA
  Serial.println("TESTE: versao quebrada de proposito (reinicia ao ligar)");
  delay(500);
  ESP.restart();
#endif
  usarHw = hwAutoteste();
  Serial.println(usarHw ? "SHA: acelerador da placa" : "SHA: software (o autoteste do acelerador falhou)");
  // 2 s para mandar CONFIG pelo cabo antes de comecar
  for (uint32_t t = millis(); millis() - t < 2000;) { checarSerial(); delay(10); }

  prefs.begin("portgiga", true);
  bool pediuConfig = prefs.getBool("config", false);
  prefs.end();
  if (pediuConfig || !cfgSsid.length() || !carteiraValida(cfgCarteira) || !cfgPool.length()) iniciarModoConfig();

  Serial.println("carteira " + cfgCarteira + " | pool " + cfgPool + " | Wi-Fi " + cfgSsid);
  WiFi.mode(WIFI_STA);
  WiFi.begin(cfgSsid.c_str(), cfgSenha.c_str());
  // placa ja configurada nunca abre o modo configuracao sozinha: se o Wi-Fi caiu (falta de luz, roteador
  // reiniciando), fica tentando de novo a cada 30 s. O modo configuracao so abre segurando o BOOT por 5 s.
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(250);
    checarSerial();
    checarBotao();
    digitalWrite(LED, (millis() / 500) % 2);
    if (millis() - t0 > 30000) {
      Serial.println("Wi-Fi ainda fora do ar: tentando de novo");
      WiFi.disconnect(true);
      delay(200);
      WiFi.mode(WIFI_STA);
      WiFi.begin(cfgSsid.c_str(), cfgSenha.c_str());
      t0 = millis();
    }
  }
  Serial.println("Wi-Fi conectado: " + WiFi.localIP().toString() + " | pagina da placa: http://" + WiFi.localIP().toString() + "/");
  delay(1500);   // da tempo da rede se acertar antes de conectar no pool
  // minerando, a pagina so mostra o status: mudar carteira ou pool exige o modo configuracao (BOOT por 5 s),
  // senao qualquer aparelho da rede (ou um site aberto no celular) poderia trocar a carteira que recebe
  web.on("/", paginaConfig);
  web.begin();
  digitalWrite(LED, LOW);
}

// ------------------------------------------------------------------ cliente Stratum
WiFiClient pool;              // pool na rede local (TCP puro)
WiFiClientSecure poolTls;     // pool pela internet (Stratum por WebSocket com TLS)
bool usandoWs = false;
String hostWs, caminhoWs = "/ws";
String linhaPool;
uint8_t en1[4];
bool temEn1 = false, autorizado = false, temTrabalho = false;
Notify trabalho;
uint32_t alvo[8], en2 = 0, nonce = 0, proximoId = 10;
uint32_t mid[8];
uint8_t resto[64], cab[80];
uint32_t tentativas = 0, tVelocidade = 0, tUltimoTrabalho = 0;
const uint32_t SEM_TRABALHO_MS = 180000;   // o pool renova a cada 30 s: 3 min sem nada = conexao morta

bool poolConectado() { return usandoWs ? poolTls.connected() : pool.connected(); }
void pararPool() { if (usandoWs) poolTls.stop(); else pool.stop(); }

// ---- WebSocket (RFC 6455, só o necessário): o cliente manda quadros de texto mascarados, o servidor manda sem máscara
void wsQuadro(uint8_t opcode, const uint8_t *dados, size_t n) {
  uint8_t cab[14];
  size_t c = 0;
  cab[c++] = 0x80 | opcode;
  if (n < 126) cab[c++] = 0x80 | n;
  else if (n < 65536) { cab[c++] = 0x80 | 126; cab[c++] = n >> 8; cab[c++] = n & 0xff; }
  else { cab[c++] = 0x80 | 127; for (int i = 7; i >= 0; i--) cab[c++] = i < 4 ? (n >> (8 * i)) & 0xff : 0; }
  uint32_t m = esp_random();
  uint8_t masc[4] = {(uint8_t)m, (uint8_t)(m >> 8), (uint8_t)(m >> 16), (uint8_t)(m >> 24)};
  memcpy(cab + c, masc, 4);
  c += 4;
  // monta tudo num pedaço só (uma gravação TLS por mensagem)
  std::unique_ptr<uint8_t[]> buf(new uint8_t[c + n]);
  memcpy(buf.get(), cab, c);
  for (size_t i = 0; i < n; i++) buf[c + i] = dados[i] ^ masc[i & 3];
  poolTls.write(buf.get(), c + n);
}

void enviarPool(const String &json) {
  if (usandoWs) wsQuadro(1, (const uint8_t *)json.c_str(), json.length());
  else pool.print(json + "\n");
}

// lê o link do dia (https://xxxx.trycloudflare.com) do endereço fixo e devolve só o host
String hostDoLinkDoDia() {
  WiFiClientSecure c;
  c.setCACert(CERTIFICADOS_RAIZ);
  HTTPClient http;
  http.setTimeout(10000);
  if (!http.begin(c, LINK_FIXO)) return "";
  int cod = http.GET();
  String corpo = cod == 200 ? http.getString() : "";
  http.end();
  int i = corpo.indexOf("\"portgiga\"");
  if (i < 0) return "";
  i = corpo.indexOf("https://", i);
  if (i < 0) return "";
  int f = corpo.indexOf('"', i);
  String host = corpo.substring(i + 8, f);
  int barra = host.indexOf('/');
  if (barra >= 0) host = host.substring(0, barra);
  return host.length() > 3 && host.length() < 120 ? host : "";
}

// abre o TLS e faz o aperto de mão do WebSocket
bool conectarWs() {
  String p = cfgPool;
  p.trim();
  if (p.equalsIgnoreCase("auto")) {
    hostWs = hostDoLinkDoDia();
    caminhoWs = "/ws";
    if (!hostWs.length()) { ultimoStatus = "nao consegui ler o link do dia (portgiga.pages.dev)"; return false; }
  } else {
    String r = p.substring(6);
    int barra = r.indexOf('/');
    hostWs = barra < 0 ? r : r.substring(0, barra);
    caminhoWs = barra < 0 ? "/ws" : r.substring(barra);
  }
  poolTls.setCACert(CERTIFICADOS_RAIZ);
  poolTls.setHandshakeTimeout(15);
  if (!poolTls.connect(hostWs.c_str(), 443)) { ultimoStatus = "pool pela internet fora do ar (" + hostWs + ")"; return false; }
  uint8_t k[16];
  esp_fill_random(k, sizeof(k));
  static const char *b64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  String chave;
  for (int i = 0; i < 16; i += 3) {
    uint32_t v = (uint32_t)k[i] << 16 | (i + 1 < 16 ? (uint32_t)k[i + 1] << 8 : 0) | (i + 2 < 16 ? k[i + 2] : 0);
    chave += b64[(v >> 18) & 63]; chave += b64[(v >> 12) & 63];
    chave += i + 1 < 16 ? b64[(v >> 6) & 63] : '='; chave += i + 2 < 16 ? b64[v & 63] : '=';
  }
  poolTls.print("GET " + caminhoWs + " HTTP/1.1\r\nHost: " + hostWs + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Key: " + chave + "\r\nSec-WebSocket-Version: 13\r\nUser-Agent: portgiga-esp32/" + VERSAO + "\r\n\r\n");
  poolTls.setTimeout(10);
  String status = poolTls.readStringUntil('\n');
  if (status.indexOf(" 101") < 0) { ultimoStatus = "o servidor nao aceitou o WebSocket: " + status.substring(0, 40); poolTls.stop(); return false; }
  for (;;) {   // pula o resto dos cabeçalhos
    String l = poolTls.readStringUntil('\n');
    if (l.length() <= 1) break;
  }
  poolTls.setTimeout(3);
  return true;
}

void tratarLinha(const String &l);
// lê os quadros que já chegaram; cada mensagem de texto pode ter uma ou mais linhas JSON do Stratum
void lerWs() {
  while (poolTls.available() >= 2) {
    uint8_t b0 = poolTls.read(), b1 = poolTls.read();
    uint8_t op = b0 & 0x0f;
    uint64_t n = b1 & 0x7f;
    if (n == 126) { uint8_t e[2]; if (poolTls.readBytes(e, 2) != 2) { poolTls.stop(); return; } n = (uint16_t)e[0] << 8 | e[1]; }
    else if (n == 127) { uint8_t e[8]; if (poolTls.readBytes(e, 8) != 8) { poolTls.stop(); return; } n = 0; for (int i = 0; i < 8; i++) n = n << 8 | e[i]; }
    uint8_t masc[4] = {0, 0, 0, 0};
    bool mascarado = b1 & 0x80;
    if (mascarado && poolTls.readBytes(masc, 4) != 4) { poolTls.stop(); return; }
    if (n > 32768) { Serial.println("quadro grande demais do pool"); poolTls.stop(); return; }
    std::unique_ptr<uint8_t[]> d(new uint8_t[n + 1]);
    if (n && poolTls.readBytes(d.get(), n) != n) { poolTls.stop(); return; }
    if (mascarado) for (size_t i = 0; i < n; i++) d[i] ^= masc[i & 3];
    if (op == 8) { wsQuadro(8, nullptr, 0); poolTls.stop(); return; }   // o servidor fechou
    if (op == 9) { wsQuadro(10, d.get(), n); continue; }                // ping -> pong
    if (op != 1 && op != 0) continue;
    for (size_t i = 0; i < n; i++) {
      char c = d[i];
      if (c == '\n') { if (linhaPool.length()) tratarLinha(linhaPool); linhaPool = ""; }
      else if (linhaPool.length() < 32768) linhaPool += c;
    }
    if ((b0 & 0x80) && linhaPool.length()) { tratarLinha(linhaPool); linhaPool = ""; }   // fim da mensagem = fim da linha
  }
}

void conectarPool() {
  String host;
  uint16_t porta;
  separarPool(cfgPool, host, porta);
  temEn1 = autorizado = temTrabalho = false;
  linhaPool = "";
  linhaPool.reserve(32768);   // notify com muitos pagamentos: evita realocar a cada caractere
  tUltimoTrabalho = millis();
  usandoWs = poolPelaInternet(cfgPool);
  bool ok;
  if (usandoWs) ok = conectarWs();
  else { ok = pool.connect(host.c_str(), porta, 10000); if (!ok) ultimoStatus = "pool fora do ar (" + cfgPool + ")"; }
  if (!ok) {
    Serial.println(ultimoStatus + ", tentando em 5 s");
    for (int i = 0; i < 5; i++) { digitalWrite(LED, HIGH); delay(250); web.handleClient(); checarBotao(); digitalWrite(LED, LOW); delay(750); }
    return;
  }
  if (usandoWs) { poolTls.setNoDelay(true); Serial.println("conectado pela internet: wss://" + hostWs + caminhoWs); }
  else pool.setNoDelay(true);
  alvoDeDificuldade(0.0001, alvo);   // até o pool mandar a dificuldade
  ultimoStatus = "conectado ao pool, entrando";
  enviarPool("{\"id\":1,\"method\":\"mining.subscribe\",\"params\":[\"portgiga-esp32/" + String(VERSAO) + "\"]}");
  enviarPool("{\"id\":2,\"method\":\"mining.authorize\",\"params\":[\"" + cfgCarteira + "." + nomeStratum() + "\",\"x\"]}");
}

void novoTrabalho() {
  montarTrabalho(trabalho, en1, en2, cab);
  prepararMidstate(cab, mid, resto);
  prepararBlocosHw(cab, blocoHw1, blocoHw2);
  nonce = 0;
}

void tratarLinha(const String &l) {
  const char *s = l.c_str();
  if (ehMetodo(s, "mining.notify")) {
    Notify n;
    if (!lerNotify(s, n)) { Serial.println("notify invalido"); return; }
    trabalho = n;
    en2 = 0;
    tUltimoTrabalho = millis();
    temTrabalho = true;
    if (temEn1) novoTrabalho();
    ultimoStatus = "minerando";
  } else if (ehMetodo(s, "mining.set_difficulty")) {
    double d;
    if (lerDificuldade(s, d)) alvoDeDificuldade(d, alvo);
  } else {
    long id;
    bool ok, erro;
    if (!lerResposta(s, id, ok, erro)) return;
    if (id == 1) {
      int tam;
      temEn1 = lerSubscribe(s, en1, tam);
      if (!temEn1) { ultimoStatus = "resposta do pool nao suportada (extranonce2)"; Serial.println(ultimoStatus); }
      if (temEn1 && temTrabalho) novoTrabalho();
    } else if (id == 2) {
      autorizado = ok;
      if (!ok) {
        std::string m;
        ultimoStatus = lerMensagemErro(s, m) ? "pool recusou: " + String(m.c_str()) : String("pool recusou o endereco");
        Serial.println(ultimoStatus);
      }
    } else if (ok) {
      aceitas++;
      otaConfirmar();
      digitalWrite(LED, HIGH); delay(30); digitalWrite(LED, LOW);
      Serial.printf("COTA ACEITA #%u | %.1f kH/s | falhas do acelerador %u\n", aceitas, ultimaVelocidade / 1000.0, falhasHw);
#ifdef AUDITORIA_HW
      Serial.printf("AUDITORIA %u conferidas, %u divergentes\n", auditadas, divergentes);
#endif
    } else if (erro) {
      recusadas++;
      std::string m;
      Serial.println("cota recusada: " + String(lerMensagemErro(s, m) ? m.c_str() : ""));
    }
  }
}

void lerPool() {
  if (usandoWs) { lerWs(); return; }
  while (pool.available()) {
    char c = pool.read();
    if (c == '\n') { tratarLinha(linhaPool); linhaPool = ""; }
    else if (linhaPool.length() < 32768) linhaPool += c;   // notify com muitos pagamentos pode ter ~20 KB
  }
}

void enviarCota(uint32_t n) {
  char hex[3][9];
  snprintf(hex[0], 9, "%08x", (unsigned)en2);
  snprintf(hex[1], 9, "%08x", (unsigned)trabalho.ntime);
  snprintf(hex[2], 9, "%08x", (unsigned)n);
  enviarPool("{\"id\":" + String(proximoId++) + ",\"method\":\"mining.submit\",\"params\":[\"" + cfgCarteira + "." + nomeStratum() +
             "\",\"" + String(trabalho.id.c_str()) + "\",\"" + hex[0] + "\",\"" + hex[1] + "\",\"" + hex[2] + "\"]}");
}

void loop() {
  web.handleClient();
  checarSerial();
  checarBotao();
  if (WiFi.status() == WL_CONNECTED) wifiForaDesde = 0;
  else {
    // caiu no meio da mineracao: reconecta; se passar de 1 min fora, recomeca a conexao do zero a cada 30 s
    if (!wifiForaDesde) { wifiForaDesde = millis(); wifiUltimaTentativa = 0; pararPool(); }
    ultimoStatus = "sem Wi-Fi";
    digitalWrite(LED, HIGH);
    if (millis() - wifiForaDesde > 60000 && millis() - wifiUltimaTentativa > 30000) {
      Serial.println("Wi-Fi fora ha mais de 1 min: reconectando do zero");
      WiFi.disconnect(true);
      delay(200);
      WiFi.mode(WIFI_STA);
      WiFi.begin(cfgSsid.c_str(), cfgSenha.c_str());
      wifiUltimaTentativa = millis();
    } else if (!wifiUltimaTentativa || millis() - wifiUltimaTentativa > 30000) {
      WiFi.reconnect();
      wifiUltimaTentativa = millis();
    }
    delay(500);
    return;
  }
  otaVigiar();   // atualização sem cabo: confere na hora marcada e vigia a versão recém-instalada
  if (!poolConectado()) { conectarPool(); return; }
  if (millis() - tUltimoTrabalho > SEM_TRABALHO_MS) {
    Serial.println("3 min sem trabalho novo do pool: reconectando");
    pararPool();
    return;
  }
  lerPool();
  if (!autorizado || !temTrabalho || !temEn1) { delay(5); return; }

  // um lote de tentativas entre uma olhada e outra no pool e na pagina
  const uint32_t LOTE = usarHw ? 32768 : 16384;
  uint32_t feitos = 0;
  if (usarHw) {
    // o acelerador fica reservado durante o lote (o Wi-Fi também pode usá-lo); as cotas saem depois de liberar
    uint32_t achados[8];
    int nAchados = 0;
    const uint32_t alvo0 = alvo[0];
    esp_sha_lock_engine(SHA2_256);
    for (; feitos < LOTE; feitos++) {
      uint32_t p7 = hwHashNonce(blocoHw1, blocoHw2, palavraNonceHw(nonce));
#ifdef AUDITORIA_HW
      if ((nonce & 255) == 0) {
        uint32_t h[8], sw[8];
        hwLerHash(h);
        swHashNonce(cab, nonce, sw);
        auditadas++;
        if (memcmp(h, sw, 32) != 0 || p7 != sw[7]) divergentes++;
      }
#endif
      if (inverter32(p7) <= alvo0) {
        uint32_t h[8];
        hwLerHash(h);
        if (atendeAlvo(h, alvo) && nAchados < 8) achados[nAchados++] = nonce;
      }
      if (++nonce == 0) { feitos++; break; }
    }
    esp_sha_unlock_engine(SHA2_256);
    for (int i = 0; i < nAchados; i++)
      if (testarNonce(mid, resto, achados[i], alvo)) enviarCota(achados[i]);   // confere em software antes de mandar
      else falhasHw++;
    if (nonce == 0) { en2++; novoTrabalho(); }   // acabaram os 4 bilhoes de nonces: muda o extranonce2
  } else {
    for (; feitos < LOTE; feitos++) {
      if (testarNonce(mid, resto, nonce, alvo)) enviarCota(nonce);
      if (++nonce == 0) { feitos++; en2++; novoTrabalho(); break; }
    }
  }
  tentativas += feitos;
  uint32_t agora = millis();
  if (agora - tVelocidade >= 5000) {
    ultimaVelocidade = tentativas * 1000.0f / (agora - tVelocidade);
    tentativas = 0;
    tVelocidade = agora;
  }
  vTaskDelay(1);   // o laço roda no núcleo 0, junto com o Wi-Fi: 1 ms por lote deixa a tarefa ociosa (watchdog) rodar
}
