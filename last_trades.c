/* Reads an IEX TOPS or DEEP capture (pcap or pcapng) from stdin and prints the last regular-session trade per symbol. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SLOTS 65536
typedef struct { char sym[9]; int64_t t[2], px[2]; } Row; /* 0 = round lots, 1 = odd lots */
static Row rows[SLOTS];
static uint8_t buf[1 << 24];
static uint64_t trades;

static uint16_t u16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static int64_t i64(const uint8_t *p) { int64_t v; memcpy(&v, p, 8); return v; }

static void trade(const uint8_t *m) {
    uint8_t flags = m[1];
    if (flags & 0x40) return; /* outside regular hours */
    char s[9] = {0};
    memcpy(s, m + 10, 8);
    for (int i = 7; i >= 0 && s[i] == ' '; i--) s[i] = 0;
    uint32_t h = 2166136261u;
    for (char *c = s; *c; c++) h = (h ^ (uint8_t)*c) * 16777619u;
    for (h %= SLOTS; rows[h].sym[0] && strcmp(rows[h].sym, s); h = (h + 1) % SLOTS) {}
    memcpy(rows[h].sym, s, 9);
    int k = (flags & 0x20) ? 1 : 0;
    int64_t t = i64(m + 2), px = i64(m + 22);
    if (px > 0 && t >= rows[h].t[k]) { rows[h].t[k] = t; rows[h].px[k] = px; }
    trades++;
}

static void packet(const uint8_t *p, uint32_t n) {
    uint32_t o = 12;
    while (o + 4 <= n && p[o] == 0x81 && p[o + 1] == 0x00) o += 4; /* VLAN tags */
    if (o + 2 > n || p[o] != 0x08 || p[o + 1] != 0x00) return;
    o += 2;
    if (o + 20 > n || p[o + 9] != 17) return;
    o += (p[o] & 15) * 4 + 8;
    if (o + 40 > n) return;
    uint32_t end = o + 40 + u16(p + o + 12), left = u16(p + o + 14);
    if (end > n) end = n;
    for (o += 40; left-- && o + 2 <= end;) {
        uint32_t len = u16(p + o);
        o += 2;
        if (o + len > end) return;
        if (len >= 38 && p[o] == 'T') trade(p + o);
        o += len;
    }
}

static int rd(void *b, size_t n) { return fread(b, 1, n, stdin) == n; }

int main(void) {
    uint8_t h[24];
    setvbuf(stdin, NULL, _IOFBF, 1 << 20);
    if (!rd(h, 8)) return 1;
    uint32_t magic = u32(h);
    if (magic == 0x0A0D0D0A) { /* pcapng */
        uint32_t type = magic, len = u32(h + 4);
        for (;;) {
            if (len < 12 || len > sizeof buf || !rd(buf, len - 8)) return 2;
            if (type == 6 && len >= 32) { uint32_t cap = u32(buf + 12); if (cap <= len - 32) packet(buf + 20, cap); }
            size_t got = fread(h, 1, 8, stdin);
            if (!got) break;
            if (got != 8) return 2;
            type = u32(h); len = u32(h + 4);
        }
    } else if (magic == 0xA1B2C3D4 || magic == 0xA1B23C4D) { /* pcap */
        if (!rd(h, 16)) return 1;
        for (;;) {
            size_t got = fread(h, 1, 16, stdin);
            if (!got) break;
            uint32_t cap = u32(h + 8);
            if (got != 16 || cap > sizeof buf || !rd(buf, cap)) return 2;
            packet(buf, cap);
        }
    } else return 3;
    for (int i = 0; i < SLOTS; i++)
        if (rows[i].sym[0]) {
            int k = rows[i].px[0] ? 0 : 1;
            if (rows[i].px[k]) printf("%s %.4f\n", rows[i].sym, rows[i].px[k] / 1e4);
        }
    fprintf(stderr, "trades %llu\n", (unsigned long long)trades);
    return 0;
}
