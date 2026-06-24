#ifndef DIGIBYTE_CHAINPARAMSSEEDS_H
#define DIGIBYTE_CHAINPARAMSSEEDS_H
/**
 * List of fixed seed nodes for the Argentum network.
 *
 * Regenerate from live nodes with contrib/seeds/generate-seeds.py as the
 * network grows after the upgrade.
 *
 * Each line contains a BIP155 serialized (networkID, addr, port) tuple.
 */
static const uint8_t chainparams_seed_main[] = {
    0x01,0x04,0x55,0x0f,0xb3,0xab,0x35,0x0c, // 85.15.179.171:13580
    0x01,0x04,0x5b,0xce,0x10,0xd6,0x35,0x0c, // 91.206.16.214:13580
    0x01,0x04,0x33,0x53,0x0b,0x71,0x35,0x0c, // 51.83.11.113:13580
    0x01,0x04,0x62,0x64,0xd4,0xa8,0x35,0x0c, // 98.100.212.168:13580
};

static const uint8_t chainparams_seed_test[] = {
};
#endif // DIGIBYTE_CHAINPARAMSSEEDS_H
