/* Núcleo do minerador de PC da Portgiga.
 * hash_pow = SHA256d("PTG\x01" + cabeçalho de 80 bytes). O primeiro bloco do SHA ("PTG\x01" + cab[0:60])
 * é fixo para o trabalho (midstate); cada tentativa custa 2 compressões (segundo bloco + SHA externo). */
#include <stdint.h>
#include <string.h>

static const uint32_t K[64] = {
  0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,
  0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
  0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,
  0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
  0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
  0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
static const uint32_t H0[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
#define ROR(x,n) (((x)>>(n))|((x)<<(32-(n))))

static void comprimir(uint32_t st[8], const uint32_t blk[16]) {
  uint32_t w[64];
  for (int i = 0; i < 16; i++) w[i] = blk[i];
  for (int i = 16; i < 64; i++) {
    uint32_t s0 = ROR(w[i-15],7) ^ ROR(w[i-15],18) ^ (w[i-15] >> 3);
    uint32_t s1 = ROR(w[i-2],17) ^ ROR(w[i-2],19) ^ (w[i-2] >> 10);
    w[i] = w[i-16] + s0 + w[i-7] + s1;
  }
  uint32_t a=st[0],b=st[1],c=st[2],d=st[3],e=st[4],f=st[5],g=st[6],h=st[7];
  for (int i = 0; i < 64; i++) {
    uint32_t t1 = h + (ROR(e,6)^ROR(e,11)^ROR(e,25)) + ((e&f)^(~e&g)) + K[i] + w[i];
    uint32_t t2 = (ROR(a,2)^ROR(a,13)^ROR(a,22)) + ((a&b)^(a&c)^(b&c));
    h=g; g=f; f=e; e=d+t1; d=c; c=b; b=a; a=t1+t2;
  }
  st[0]+=a; st[1]+=b; st[2]+=c; st[3]+=d; st[4]+=e; st[5]+=f; st[6]+=g; st[7]+=h;
}

static uint32_t be(const uint8_t *p) { return ((uint32_t)p[0]<<24)|((uint32_t)p[1]<<16)|((uint32_t)p[2]<<8)|p[3]; }

/* cab76: cabeçalho sem o nonce. alvo_le: alvo de 32 bytes em little-endian. Varre [inicio, inicio+quantos).
 * Devolve 1 e escreve *achado se algum nonce atende o alvo. */
int ptg_varrer(const uint8_t cab76[76], const uint8_t alvo_le[32], uint32_t inicio, uint32_t quantos, uint32_t *achado) {
  uint8_t msg[128];
  memset(msg, 0, sizeof msg);
  msg[0]='P'; msg[1]='T'; msg[2]='G'; msg[3]=1;
  memcpy(msg + 4, cab76, 76);
  msg[84] = 0x80; msg[126] = (84*8) >> 8; msg[127] = (84*8) & 0xff;
  uint32_t blk[16], meio[8];
  for (int i = 0; i < 16; i++) blk[i] = be(msg + 4*i);
  memcpy(meio, H0, sizeof meio);
  comprimir(meio, blk);
  uint32_t seg[16];
  for (int i = 0; i < 16; i++) seg[i] = be(msg + 64 + 4*i);
  uint32_t ext[16] = {0};
  ext[8] = 0x80000000u; ext[15] = 256;
  /* palavra mais significativa do hash (lido em LE) = último 4 bytes do digest, invertidos */
  uint32_t alvo_topo = ((uint32_t)alvo_le[31]<<24)|((uint32_t)alvo_le[30]<<16)|((uint32_t)alvo_le[29]<<8)|alvo_le[28];
  for (uint64_t k = 0; k < quantos; k++) {
    uint32_t nonce = inicio + (uint32_t)k;
    /* o nonce ocupa os bytes 80..83 da mensagem = palavra 4 do segundo bloco, em little-endian */
    seg[4] = ((nonce & 0xff) << 24) | (((nonce >> 8) & 0xff) << 16) | (((nonce >> 16) & 0xff) << 8) | (nonce >> 24);
    uint32_t st[8];
    memcpy(st, meio, sizeof st);
    comprimir(st, seg);
    for (int i = 0; i < 8; i++) ext[i] = st[i];
    uint32_t h[8];
    memcpy(h, H0, sizeof h);
    comprimir(h, ext);
    uint32_t topo = ((h[7] & 0xff) << 24) | (((h[7] >> 8) & 0xff) << 16) | (((h[7] >> 16) & 0xff) << 8) | (h[7] >> 24);
    if (topo > alvo_topo) continue;
    /* comparação completa: hash como inteiro LE contra o alvo LE, do byte mais significativo para baixo */
    uint8_t dig[32];
    for (int i = 0; i < 8; i++) { dig[4*i]=h[i]>>24; dig[4*i+1]=(h[i]>>16)&0xff; dig[4*i+2]=(h[i]>>8)&0xff; dig[4*i+3]=h[i]&0xff; }
    int ok = 1;
    for (int i = 31; i >= 0; i--) { if (dig[i] != alvo_le[i]) { ok = dig[i] < alvo_le[i]; break; } }
    if (ok) { *achado = nonce; return 1; }
  }
  return 0;
}
